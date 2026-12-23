"""То, что может вызвать интерфейс. Любой ответ: {"ok": true, "data": ...} или {"ok": false, "error": ...}."""
from __future__ import annotations

import ctypes
import functools
import os
import shutil
import sys
import threading
import traceback
from pathlib import Path

from . import agent, editor, gigachat, preview, system
from .docstore import SUPPORTED_EXTS
from .model import ReadError
from .session import KINDS, Session, UniversalSession, open_session
from .storage import Storage, now

TITLE = "Сверка и ИИ-анализ строительных документов"
FILE_TYPES = {
    "est": ("Смета Excel (*.xlsx;*.xlsm;*.xls)",),
    "spec": ("Спецификация PDF (*.pdf)",),
    "universal": ("Документы (*.xlsx;*.xlsm;*.xls;*.pdf;*.docx)",),
}
if not system.WINDOWS:          # в Linux фильтр различает регистр букв в расширении
    FILE_TYPES = {
        "est": ("Смета Excel (*.xlsx;*.xlsm;*.xls;*.XLSX;*.XLSM;*.XLS)",),
        "spec": ("Спецификация PDF (*.pdf;*.PDF)",),
        "universal": ("Документы (*.xlsx;*.xlsm;*.xls;*.pdf;*.docx;*.XLSX;*.XLSM;*.XLS;*.PDF;*.DOCX)",),
    }


def exposed(method):
    @functools.wraps(method)
    def wrapper(self, *args):
        try:
            return {"ok": True, "data": method(self, *args)}
        except (ReadError, agent.AgentError) as error:
            return {"ok": False, "error": str(error)}
        except PermissionError:
            return {"ok": False, "error": "Нет доступа к файлу. Закройте его в других программах и повторите."}
        except Exception as error:  # неожиданная ошибка: пишем в журнал, пользователю — коротко
            self._log(traceback.format_exc())
            return {"ok": False, "error": f"Не получилось выполнить действие ({type(error).__name__}). Подробности в журнале программы."}
    return wrapper


class _AnalysisCancelled(Exception):
    """Остановить отменённый анализ на следующем этапе."""


class Api:
    # Все атрибуты начинаются с подчёркивания: pywebview отдаёт в интерфейс только открытые методы.
    def __init__(self, storage: Storage | None = None):
        self._storage = storage or Storage()
        self._gigachat_key = self._storage.load_gigachat_key()
        self._window = None
        self._session: Session | UniversalSession | None = None
        self._files = {"est": "", "spec": ""}
        self._universal_files: list[str] = []
        self._progress = {"running": False, "stage": "", "percent": 0, "error": ""}
        self._lock = threading.Lock()
        self._run_id = 0
        self._dropped = 0
        self._drop_note = {"seq": 0, "added": 0, "rejected": [], "duplicates": []}

    def _log(self, text: str) -> None:
        try:
            with open(self._storage.root / "log.txt", "a", encoding="utf-8") as log:
                log.write(f"{now()}\n{text}\n")
        except OSError:
            pass

    def _need(self) -> Session:
        if self._session is None:
            raise ReadError("Сначала запустите проверку или откройте её из истории.")
        return self._session

    def _idle(self) -> None:
        if self._progress["running"]:
            raise ReadError("Идёт проверка. Дождитесь её окончания.")

    def _file_info(self) -> dict:
        return {k: {"path": v, "name": Path(v).name if v else ""} for k, v in self._files.items()}

    def _universal_file_info(self) -> list[dict]:
        return [{"path": p, "name": Path(p).name, "ext": Path(p).suffix.lower()} for p in self._universal_files]

    def _provider_settings(self, values: dict | None = None) -> dict:
        settings = {**self._storage.settings(), **(values or {})}
        raw_key = (settings.get("gigachat_key") or "").strip() or self._gigachat_key
        settings["gigachat_key"] = "" if settings.get("provider") == "local" else gigachat.clean_key(raw_key)
        if settings.get("provider", "gigachat") == "gigachat":
            settings["gigachat_model"] = gigachat.DEFAULT_MODEL
        return settings

    def _dialog(self, save: bool, **options) -> str | None:
        import webview

        if self._window is None:
            raise ReadError("Окно программы недоступно.")
        chosen = self._window.create_file_dialog(webview.FileDialog.SAVE if save else webview.FileDialog.OPEN, **options)
        if not chosen:
            return None
        return chosen if isinstance(chosen, str) else chosen[0]

    # ---------- запуск и выбор файлов ----------
    @exposed
    def bootstrap(self):
        return {"system": system.NAME, "settings": self._public_settings(), "files": self._file_info(),
                "universal_files": self._universal_file_info(),
                "history": self._storage.list(),
                "progress": dict(self._progress), "report": self._session.view() if self._session else None}

    @exposed
    def agent_state(self):
        """Для мастера подключения: настроен ли выбранный провайдер."""
        settings = self._storage.settings()
        if settings.get("provider") == "gigachat":
            return {"provider": "gigachat", "found": self._has_gigachat_key(),
                    "path": settings.get("gigachat_model") or gigachat.DEFAULT_MODEL}
        if settings.get("provider") == "local":
            return {"provider": "local", "found": bool(settings.get("local_url") and settings.get("local_model")),
                    "path": settings.get("local_url", "")}
        path = os.path.expanduser(settings.get("codex_path") or "") or system.find_codex() or ""
        return {"provider": "codex", "found": bool(path) and os.path.isfile(path), "path": path,
                "system": system.NAME}

    @exposed
    def load_example(self):
        """Кладёт вымышленные смету и спецификацию в папку программы и выбирает их для проверки."""
        self._idle()
        base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent)) / "example"
        target = self._storage.root / "example"
        target.mkdir(parents=True, exist_ok=True)
        for name, kind, title in (("example_estimate.xlsx", "est", "Пример — смета.xlsx"),
                                  ("example_specification.pdf", "spec", "Пример — спецификация.pdf")):
            if not (base / name).is_file():
                raise ReadError("Файлы примера не найдены в папке программы.")
            shutil.copyfile(base / name, target / title)
            self._accept(kind, str(target / title))
        return self._file_info()

    @exposed
    def pick_file(self, kind):
        if kind not in KINDS:
            raise ReadError("Неизвестный вид файла.")
        path = self._dialog(False, file_types=FILE_TYPES[kind])
        if path:
            self._accept(kind, path)
        return self._file_info()

    @exposed
    def set_file(self, kind, path):
        self._accept(kind, path)
        return self._file_info()

    @exposed
    def files(self):
        return {
            "files": self._file_info(),
            "universal_files": self._universal_file_info(),
            "dropped": self._dropped,
            "drop_note": dict(self._drop_note),
        }

    @exposed
    def pick_universal_files(self):
        import webview

        if self._window is None:
            raise ReadError("Окно программы недоступно.")
        chosen = self._window.create_file_dialog(
            webview.FileDialog.OPEN,
            allow_multiple=True,
            file_types=FILE_TYPES["universal"],
        )
        if chosen:
            paths = [chosen] if isinstance(chosen, str) else list(chosen)
            for p in paths:
                self._accept_universal(p)
        return self._universal_file_info()

    @exposed
    def add_universal_file(self, path):
        self._accept_universal(str(path))
        return self._universal_file_info()

    @exposed
    def remove_universal_file(self, path):
        target = str(path)
        self._universal_files = [p for p in self._universal_files if p != target]
        return self._universal_file_info()

    @exposed
    def clear_universal_files(self):
        self._universal_files = []
        return self._universal_file_info()

    def _accept_universal(self, path: str) -> None:
        if not str(path).lower().endswith(SUPPORTED_EXTS):
            raise ReadError("Поддерживаются файлы Excel (.xlsx, .xlsm, .xls), PDF (.pdf) и Word (.docx).")
        if not os.path.isfile(path):
            raise ReadError("Файл не найден.")
        if str(path) not in self._universal_files:
            self._universal_files.append(str(path))

    def _accept(self, kind: str, path: str) -> None:
        if kind == "any":
            kind = next((k for k, ext in KINDS.items() if str(path).lower().endswith(ext)), "")
        if kind not in KINDS or not str(path).lower().endswith(KINDS[kind]):
            raise ReadError("Подойдут файл Excel (смета) и файл PDF (спецификация).")
        if not os.path.isfile(path):
            raise ReadError("Файл не найден.")
        self._files[kind] = str(path)

    def _on_drop(self, event) -> None:
        raw_files = event.get("dataTransfer", {}).get("files", []) or []
        added_count = 0
        rejected: list[str] = []
        duplicates: list[str] = []
        for file in raw_files:
            path = file.get("pywebviewFullPath")
            name = file.get("name") or (Path(path).name if path else "файл")
            if not path:
                rejected.append(name)
                continue
            was_in_uni = str(path) in self._universal_files
            added_this = False
            try:
                self._accept_universal(path)
                if was_in_uni:
                    duplicates.append(Path(path).name)
                else:
                    added_this = True
            except ReadError:
                pass
            try:
                self._accept("any", path)
                added_this = True
            except ReadError:
                pass
            if added_this:
                added_count += 1
            elif not was_in_uni:
                rejected.append(Path(path).name)
        self._dropped += 1
        self._drop_note = {
            "seq": self._dropped,
            "added": added_count,
            "rejected": rejected[:5],
            "duplicates": duplicates[:5],
        }
        if self._window is not None:
            try:
                self._window.evaluate_js("window.__onNativeDrop && window.__onNativeDrop()")
            except Exception:
                pass

    # ---------- проверка ----------
    @exposed
    def start_universal(self, task, object_name="", output_format="auto"):
        with self._lock:
            self._idle()
            if not self._universal_files:
                raise ReadError("Добавьте хотя бы один файл (Excel, PDF или Word).")
            if not str(task or "").strip():
                raise ReadError("Напишите, что нужно проверить или посчитать.")
            self._run_id += 1
            run_id = self._run_id
            self._progress = {"running": True, "stage": "Запускаю ИИ-анализ…", "percent": 2, "error": ""}
            paths = list(self._universal_files)
        fmt = str(output_format or "auto")
        if fmt not in ("auto", "table", "chat", "memo"):
            fmt = "auto"
        threading.Thread(
            target=self._run_universal,
            args=(run_id, paths, str(task), str(object_name or ""), fmt),
            daemon=True,
        ).start()
        return dict(self._progress)

    @exposed
    def cancel_check(self):
        with self._lock:
            if not self._progress["running"]:
                return dict(self._progress)
            self._run_id += 1
            self._progress = {"running": False, "stage": "", "percent": 0, "error": "Проверка отменена."}
            return dict(self._progress)

    def _run_universal(self, run_id: int, paths: list[str], task: str, object_name: str, output_format: str = "auto") -> None:
        error, stage = "", "Готово"
        try:
            def _step_guard(stage: str, percent: int) -> None:
                with self._lock:
                    if self._run_id != run_id:
                        raise _AnalysisCancelled()
                    self._step(stage, percent)

            session = UniversalSession.create(
                self._storage,
                paths,
                task,
                object_name,
                self._provider_settings(),
                progress=_step_guard,
                output_format=output_format,
                persist=False,
            )
            with self._lock:
                if self._run_id != run_id:
                    return
                session.save()
                self._session = session
                if session.record["agent_status"]["state"] == "partial":
                    stage = "Проверка частичная"
                self._progress = {"running": False, "stage": stage, "percent": 100, "error": ""}
        except _AnalysisCancelled:
            return
        except (ReadError, agent.AgentError) as failure:
            error = str(failure)
        except PermissionError:
            self._log(traceback.format_exc())
            error = "Нет доступа к одному из файлов. Закройте его в других программах и повторите."
        except Exception as failure:
            self._log(traceback.format_exc())
            error = f"Анализ остановился из-за ошибки ({type(failure).__name__}). Подробности в журнале программы."
        if error:
            with self._lock:
                if self._run_id != run_id:
                    return
                self._progress = {"running": False, "stage": "", "percent": 100, "error": error}
        self._notify()

    @exposed
    def decide_universal(self, finding_id, status, note=""):
        self._idle()
        session = self._need()
        if not isinstance(session, UniversalSession):
            raise ReadError("Это действие доступно только для универсального отчёта.")
        session.decide_finding(str(finding_id), str(status), str(note or ""))
        return session.view()

    @exposed
    def universal_source(self, file_id, location):
        session = self._need()
        if not isinstance(session, UniversalSession):
            raise ReadError("Просмотр доступен только для универсального отчёта.")
        return session.source_view(str(file_id), str(location or ""))

    # ---------- режим редактирования ----------
    @exposed
    def edit_doc(self, file_id, sheet="", focus_row=1, focus_loc="", page=1, pdf_mode="table", quote=""):
        session = self._need()
        return session.edit_doc(
            str(file_id),
            str(sheet or ""),
            int(focus_row or 1),
            str(focus_loc or ""),
            int(page or 1),
            str(pdf_mode or "table"),
            str(quote or ""),
        )

    @exposed
    def edit_apply(self, payload):
        self._idle()
        session = self._need()
        return session.apply_edit(dict(payload or {}))

    @exposed
    def edit_undo(self, edit_id):
        self._idle()
        session = self._need()
        return session.undo_edit(str(edit_id))

    @exposed
    def edit_clear(self):
        self._idle()
        session = self._need()
        return session.clear_edits()

    @exposed
    def edit_save(self, target=None):
        self._idle()
        session = self._need()
        edits = list(session.record.get("edits") or [])
        if not edits:
            raise ReadError("Нет внесённых правок для сохранения.")
        by_file: dict[str, list[dict]] = {}
        for ed in edits:
            by_file.setdefault(ed["file_id"], []).append(ed)
        files_map = {f["id"]: f for f in session.editable_files()}
        saved: list[str] = []

        def _out_ext(src_path: Path, file_edits: list[dict]) -> str:
            low = src_path.suffix.lower()
            if low == ".xls":
                return ".xlsx"
            if low == ".pdf":
                has_cells = any(e.get("kind") == "pdf_cell" for e in file_edits)
                return ".xlsx" if has_cells else ".docx"
            return src_path.suffix

        if len(by_file) == 1:
            fid, f_edits = next(iter(by_file.items()))
            info = files_map.get(fid)
            if not info:
                raise ReadError("Исходный файл не найден в проверке.")
            src = Path(info["path"])
            out_ext = _out_ext(src, f_edits)
            suggested = f"{src.stem}_исправлено{out_ext}"
            dst = target
            if not dst:
                ft = ("Документ Word (*.docx)",) if out_ext.lower() == ".docx" else ("Таблица Excel (*.xlsx;*.xlsm)",)
                dst = self._dialog(True, save_filename=suggested, file_types=ft)
            if not dst:
                return []
            if not dst.lower().endswith(out_ext.lower()):
                dst += out_ext
            saved.append(editor.save_edited_copy(str(src), dst, f_edits))
            return saved

        # Несколько отредактированных файлов: выбираем папку и сохраняем туда копии
        folder = target
        if not folder:
            import webview

            if self._window is None:
                raise ReadError("Окно программы недоступно.")
            chosen = self._window.create_file_dialog(webview.FileDialog.FOLDER)
            if not chosen:
                return []
            folder = chosen if isinstance(chosen, str) else chosen[0]
        out_dir = Path(folder)
        out_dir.mkdir(parents=True, exist_ok=True)
        for fid, f_edits in by_file.items():
            info = files_map.get(fid)
            if not info:
                continue
            src = Path(info["path"])
            out_ext = _out_ext(src, f_edits)
            dst = str(out_dir / f"{src.stem}_исправлено{out_ext}")
            saved.append(editor.save_edited_copy(str(src), dst, f_edits))
        return saved

    @exposed
    def start_check(self, object_name=""):
        with self._lock:
            self._idle()
            if not all(self._files.values()):
                raise ReadError("Выберите оба файла: смету и спецификацию.")
            self._run_id += 1
            run_id = self._run_id
            self._progress = {"running": True, "stage": "Начинаю проверку", "percent": 1, "error": ""}
        threading.Thread(target=self._check, args=(run_id, dict(self._files), str(object_name or "")), daemon=True).start()
        return dict(self._progress)

    @exposed
    def retry_agent(self):
        with self._lock:
            self._idle()
            session = self._need()
            self._run_id += 1
            run_id = self._run_id
            self._progress = {"running": True, "stage": "Отправляю пары агенту", "percent": 40, "error": ""}
        threading.Thread(target=self._check, args=(run_id, None, "", session), daemon=True).start()
        return dict(self._progress)

    def _step(self, stage: str, percent: int) -> None:
        self._progress.update(stage=stage, percent=percent)

    def _check(self, run_id: int, files, object_name, session=None) -> None:
        error = ""
        try:
            def _step_guard(stage: str, percent: int) -> None:
                if self._run_id == run_id:
                    self._step(stage, percent)

            if session is None:
                session = Session.create(self._storage, files["spec"], files["est"], object_name, _step_guard)
                if self._run_id != run_id:
                    return
                self._session = session
            _step_guard("Отправляю пары агенту", 40)
            try:
                session.audit(agent.make_provider(self._provider_settings()), _step_guard)
            except Exception as failure:
                self._log(traceback.format_exc())
                session.agent_failed(f"Агент не смог проверить: {failure}")
        except ReadError as failure:
            error = str(failure)
        except PermissionError:
            self._log(traceback.format_exc())
            error = "Нет доступа к одному из файлов. Закройте его в других программах и повторите."
        except Exception as failure:
            self._log(traceback.format_exc())
            error = f"Проверка остановилась из-за ошибки ({type(failure).__name__}). Подробности в журнале программы."
        if self._run_id != run_id:
            return
        self._progress = {"running": False, "stage": "Готово" if not error else "", "percent": 100, "error": error}
        self._notify()

    def _notify(self) -> None:
        """Проверка закончилась, пока сотрудник занят другим: мигает значок или приходит уведомление."""
        if self._window is None:
            return
        if not system.WINDOWS:
            system.notify(TITLE, self._progress["error"] or "Проверка закончена.")
            return
        try:
            user32 = ctypes.windll.user32
            user32.FindWindowW.restype = ctypes.c_void_p
            handle = user32.FindWindowW(None, TITLE)
            if handle:
                user32.FlashWindow(ctypes.c_void_p(handle), True)
        except OSError:
            pass

    @exposed
    def progress(self):
        return dict(self._progress)

    @exposed
    def report(self):
        return self._need().view()

    @exposed
    def decide(self, data):
        self._idle()
        session = self._need()
        session.decide(dict(data))
        return session.view()

    @exposed
    def decide_many(self, group_ids, reason):
        self._idle()
        session = self._need()
        session.decide_many(list(group_ids or []), reason)
        return session.view()

    @exposed
    def undo(self, decision_id):
        self._idle()
        session = self._need()
        session.undo(str(decision_id))
        return session.view()

    @exposed
    def rename(self, name):
        session = self._need()
        name = str(name or "").strip()[:200]
        if not name:
            raise ReadError("Название объекта не может быть пустым.")
        session.record["object"] = name
        session.save()
        return session.view()

    @exposed
    def new_check(self):
        self._idle()
        self._session = None
        self._files = {"est": "", "spec": ""}
        self._universal_files = []
        return {"history": self._storage.list(), "files": self._file_info(),
                "universal_files": self._universal_file_info()}

    # ---------- источники и выгрузка ----------
    @exposed
    def source(self, uid):
        session = self._need()
        item = session.items.get(uid)
        if item is None:
            raise ReadError("Строка не найдена.")
        state = session.check_file(item.doc)
        if state == "missing":
            return {"type": "missing", "kind": item.doc, "path": session.path(item.doc)}
        if item.doc == "est":
            view = preview.excel_view(session.path("est"), item.ref["sheet"], item.ref["row"])
        else:
            view = preview.pdf_view(session.path("spec"), item.ref["page"], [item.ref["bbox"]])
        view.update(kind=item.doc, changed=state == "changed", place=item.place)
        return view

    @exposed
    def page(self, number):
        session = self._need()
        state = session.check_file("spec")
        if state == "missing":
            return {"type": "missing", "kind": "spec", "path": session.path("spec")}
        view = preview.pdf_view(session.path("spec"), int(number), [])
        view.update(kind="spec", changed=state == "changed", place=f"Спецификация, стр. {int(number)}")
        return view

    @exposed
    def relocate(self, kind):
        session = self._need()
        if kind not in KINDS:
            raise ReadError("Неизвестный вид файла.")
        path = self._dialog(False, file_types=FILE_TYPES[kind])
        if path:
            session.relocate(kind, path)
        return session.view()

    @exposed
    def open_file(self, kind):
        session = self._need()
        path = session.path(kind) if kind in KINDS else ""
        if not os.path.isfile(path) or not path.lower().endswith(KINDS[kind]):
            raise ReadError("Файл не найден на прежнем месте.")
        system.open_path(path)
        return True

    def _save_as(self, suggested: str, kind: str, path) -> str | None:
        if not path:
            safe = "".join(c if c not in '<>:"/\\|?*' else "_" for c in suggested)[:150]
            path = self._dialog(True, save_filename=safe, file_types=FILE_TYPES["est"] if kind == "estimate"
                                else ("Excel (*.xlsx)",))
        return path

    @exposed
    def export_report(self, path=None):
        session = self._need()
        path = self._save_as(f"Отчёт — {session.record['object']}.xlsx", "report", path)
        if not path:
            return None
        if not path.lower().endswith(".xlsx"):
            path += ".xlsx"
        if isinstance(session, UniversalSession):
            if any(system.same_file(path, f["path"]) for f in session.record.get("universal_files", [])):
                raise ReadError("Выберите другое имя: исходный файл не перезаписывается.")
        elif system.same_file(path, session.path("est")):
            raise ReadError("Выберите другое имя: смета не перезаписывается.")
        session.export_report(path)
        return path

    @exposed
    def export_estimate(self, path=None):
        session = self._need()
        source = Path(session.path("est"))
        path = self._save_as(f"{source.stem} — согласована{source.suffix}", "estimate", path)
        if not path:
            return None
        if not path.lower().endswith(source.suffix.lower()):
            path += source.suffix
        session.export_estimate(path)
        return path

    # ---------- помощник ----------
    @exposed
    def ask(self, group_id, question):
        session = self._need()
        question = str(question or "").strip()
        if not question:
            raise ReadError("Напишите вопрос.")
        if isinstance(session, UniversalSession):
            session.ask_chat(question, self._provider_settings())
            return session.view()
        session.ask(agent.make_provider(self._provider_settings()), group_id or None, question)
        return session.view()

    @exposed
    def local_answer(self, group_id, topic):
        """Ответы, которые программа составляет сама, без модели: так числа точны и это мгновенно."""
        session = self._need()
        if topic == "letter":
            session.add_chat(None, "Письмо проектировщику", session.letter(), {"type": "copy"})
        else:
            group = session._group(group_id)
            lines = [f"{session.items[u].place}: {session.items[u].name} {session.items[u].mark} — "
                     f"{session.item_view(u)['qty']} (в документе: {session.item_view(u)['raw']})"
                     + (f", {session.items[u].formula}" if session.items[u].formula else "")
                     for u in group["est"] + group["spec"]]
            service = group["category"] in ("page", "doc", "sheet")
            if not group["est"] and not service:
                lines.append("В смете этой позиции нет.")
            if not group["spec"] and not service:
                lines.append("В спецификации этой позиции нет.")
            session.add_chat(group_id, "Покажи исходные значения", "\n\n".join(lines) or group["summary"])
        return session.view()

    # ---------- история и настройки ----------
    @exposed
    def history(self):
        return self._storage.list()

    @exposed
    def history_open(self, record_id):
        self._idle()
        record = self._storage.load(str(record_id))
        if not record:
            raise ReadError("Эта проверка не найдена.")
        self._session = open_session(self._storage, record)
        return self._session.view()

    @exposed
    def history_delete(self, record_id):
        self._idle()
        self._storage.delete(str(record_id))
        if self._session and self._session.record["id"] == record_id:
            self._session = None
        return self._storage.list()

    def _has_gigachat_key(self) -> bool:
        return bool(self._gigachat_key or (os.getenv("GIGACHAT_CREDENTIALS") or "").strip())

    def _public_settings(self) -> dict:
        settings = self._storage.settings()
        settings.pop("gigachat_key", None)
        return {**settings, "gigachat_key_configured": self._has_gigachat_key()}

    @exposed
    def save_settings(self, values):
        values = dict(values)
        key = gigachat.clean_key(values.pop("gigachat_key", "") or "")
        if values.get("provider", self._storage.settings().get("provider")) == "gigachat":
            values["gigachat_model"] = gigachat.DEFAULT_MODEL
        self._storage.save_settings(values)
        if key:
            self._gigachat_key = key
            self._storage.save_gigachat_key(key)
        return self._public_settings()

    @exposed
    def open_url(self, url):
        target = str(url or "").strip()
        allowed = (
            "https://developers.sber.ru/",
            "https://www.gosuslugi.ru/",
        )
        if not target.startswith(allowed):
            raise ReadError("Открытие этой ссылки не разрешено.")
        system.open_url(target)
        return True

    @exposed
    def gigachat_models(self, values):
        try:
            return gigachat.client_for(self._provider_settings(dict(values))).models()
        except gigachat.GigaChatError as error:
            raise agent.AgentError(str(error)) from error

    @exposed
    def test_agent(self, values):
        provider = agent.make_provider(self._provider_settings({**dict(values), "timeout": 120}))
        schema = {"type": "object", "additionalProperties": False, "required": ["ok"],
                  "properties": {"ok": {"type": "boolean"}}}
        if provider.ask("Проверка связи.", "Ответь JSON-объектом с полем ok, равным true.", schema).get("ok") is not True:
            raise agent.AgentError("Модель ответила, но не вернула ожидаемый результат проверки связи.")
        self._storage.save_settings({"setup_done": True})
        return f"{provider.name} отвечает."
