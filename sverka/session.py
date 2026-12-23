"""Одна проверка: документы, решения, заключение агента и всё, что видит пользователь."""
from __future__ import annotations

import os
import re
import shutil
import threading
from pathlib import Path

from . import agent, editor, engine, preview, report, system, universal_agent
from .docstore import DocStore
from .excel_reader import read_estimate
from .model import Document, ReadError
from .normalize import dec, fmt
from .pdf_reader import read_spec
from .storage import Storage, file_hash, new_id, now

KINDS = {"est": (".xlsx", ".xlsm", ".xls"), "spec": (".pdf",)}
DECISIONS = ("confirm", "reject", "link", "split", "qty", "ack")


def _ranges(numbers: list) -> str:
    """[1, 2, 3, 5] -> «1–3, 5»."""
    out, start = [], None
    values = sorted(set(numbers))
    for i, n in enumerate(values):
        start = n if start is None else start
        if i + 1 == len(values) or values[i + 1] != n + 1:
            out.append(str(start) if start == n else f"{start}–{n}")
            start = None
    return ", ".join(out)


class Session:
    """Состояние открытой проверки. Все изменения идут под одной блокировкой."""

    def __init__(self, storage: Storage, record: dict):
        self.storage, self.record = storage, record
        self.spec = Document.from_json(record["spec"])
        self.est = Document.from_json(record["est"])
        self.items = {i.uid: i for i in self.spec.items + self.est.items}
        self.lock = threading.RLock()

    @classmethod
    def create(cls, storage: Storage, spec_path: str, est_path: str, object_name: str, progress) -> "Session":
        progress("Читаю смету", 5)
        est = read_estimate(est_path)
        progress("Читаю спецификацию", 20)
        spec = read_spec(spec_path)
        progress("Сопоставляю позиции и считаю разницу", 35)
        engine.prepare(spec, est)
        if not est.items:
            raise ReadError("В смете не найдено ни одной позиции материалов или оборудования.")
        record = {
            "id": new_id(), "created": now(),
            "object": object_name.strip() or est.title or Path(est_path).stem,
            "spec": spec.to_json(), "est": est.to_json(),
            "files": {"spec": {"path": spec_path, "sha": file_hash(spec_path)},
                      "est": {"path": est_path, "sha": file_hash(est_path)}},
            "decisions": [], "agent": None, "chat": [],
            "agent_status": {"state": "skipped", "message": "Агент ещё не проверял."},
        }
        session = cls(storage, record)
        session.save()
        return session

    def groups(self) -> list:
        with self.lock:
            return engine.run(self.spec, self.est, self.record["decisions"], self.record["agent"],
                              self.storage.replacements(), self.record["object"])

    def save(self) -> None:
        with self.lock:
            self.record["counts"] = engine.counts(self.groups())
            self.storage.save(self.record)

    def audit(self, provider, progress=lambda *a: None) -> None:
        """Проверка агентом. Пока агент не дал заключения, пара не считается совпавшей."""
        base = engine.run(self.spec, self.est, self.record["decisions"])

        def step(done, total):
            progress(f"Агент перепроверяет пары: готово {done} из {total} частей", 40 + int(55 * done / max(total, 1)))

        result = agent.audit(provider, self.items, base, step)
        checked, expected = len(result["groups"]), len(result["expected"])
        if checked == expected and not result["errors"]:
            status = ("ok", f"Агент ({provider.name}) проверил все пары: {checked}.")
        else:
            reason = result["errors"][0] if result["errors"] else "Модель пропустила часть пар."
            status = ("partial" if checked else "failed",
                      f"Агент ({provider.name}) проверил пар: {checked} из {expected}. {reason}")
        with self.lock:
            self.record["agent"] = result
            self.record["agent_status"] = {"state": status[0], "message": status[1], "provider": provider.name}
            self.save()

    def agent_failed(self, message: str) -> None:
        with self.lock:
            expected = [g["id"] for g in engine.run(self.spec, self.est) if g["spec"] and g["est"]]
            self.record["agent"] = {"groups": {}, "suggestions": [], "expected": expected, "errors": [message]}
            self.record["agent_status"] = {"state": "failed", "message": message}
            self.save()

    # ---------- решения пользователя ----------
    def decide(self, data: dict, save: bool = True, groups: list | None = None) -> None:
        with self.lock:
            kind = data.get("type")
            if kind not in DECISIONS:
                raise ReadError("Неизвестное действие.")
            reason = str(data.get("reason") or "").strip()[:500]
            decision = {"id": new_id(), "type": kind, "time": now(), "reason": reason}
            if kind == "ack":                       # согласие с тем, что объект или редакция различаются
                group = self._group(data.get("group"), groups)
                if group["category"] not in ("doc", "sheet", "page", "column") or not reason:
                    raise ReadError("Напишите причину решения: она сохранится в отчёте.")
                decision.update(doc=group["doc"], fp={})
                self.record["decisions"].append(decision)
                if save:
                    self.save()
                return
            if kind == "qty":
                item = self.items.get(data.get("uid"))
                value = dec(data.get("value"))
                if item is None or item.doc != "spec" or value is None or value < 0 or value > 10 ** 9:
                    raise ReadError("Введите количество числом, не меньше нуля.")
                decision.update(uid=item.uid, value=str(value))
                uids = [item.uid]
            else:
                if kind == "link":
                    spec, est = list(data.get("spec") or []), list(data.get("est") or [])
                else:
                    group = self._group(data.get("group"), groups)
                    spec, est = group["spec"], group["est"]
                    if kind == "confirm" and not (spec and est):
                        raise ReadError("Подтвердить совпадение можно только для позиции из обоих документов.")
                if (any(self.items.get(u) is None or self.items[u].doc != "spec" for u in spec)
                        or any(self.items.get(u) is None or self.items[u].doc != "est" for u in est)):
                    raise ReadError("Выбранные строки не найдены в документах.")
                if kind == "link" and not (spec and est):
                    raise ReadError("Выберите хотя бы по одной строке в спецификации и в смете.")
                if kind in ("confirm", "link") and not reason:
                    raise ReadError("Напишите причину решения: она сохранится в отчёте.")
                decision.update(spec=spec, est=est)
                uids = spec + est
            decision["fp"] = {u: self.items[u].fingerprint for u in uids}
            self.record["decisions"].append(decision)
            if kind in ("confirm", "link"):
                self.storage.remember({
                    "decision": decision["id"], "project": self.record["object"], "reason": reason,
                    "spec_key": engine._item_key(self.items[decision["spec"][0]]),
                    "est_key": engine._item_key(self.items[decision["est"][0]]),
                })
            if save:
                self.save()

    def decide_many(self, group_ids: list, reason: str) -> int:
        """Подтверждение сразу нескольких позиций. Допускаются только позиции, где не хватает данных
        в одном из документов; причина записывается в решение по каждой позиции."""
        with self.lock:
            reason = str(reason or "").strip()[:500]
            if not reason:
                raise ReadError("Напишите причину решения: она сохранится в отчёте.")
            ids = list(dict.fromkeys(str(g) for g in (group_ids or [])))
            if not ids or len(ids) > 500:
                raise ReadError("Отметьте позиции, которые нужно подтвердить.")
            groups = self.groups()
            by_id = {g["id"]: g for g in groups}
            for group_id in ids:
                group = by_id.get(group_id)
                if group is None:
                    raise ReadError("Одна из позиций уже изменилась. Обновите список и отметьте позиции снова.")
                if group["status"] != "manual" or group.get("reason") != "nodata" or not (group["spec"] and group["est"]):
                    raise ReadError("Сразу можно подтвердить только позиции с причиной «Нет данных в одном из "
                                    "документов». Остальные решайте по одной.")
            for group_id in ids:
                self.decide({"type": "confirm", "group": group_id, "reason": reason}, save=False, groups=groups)
            self.save()
            return len(ids)

    def undo(self, decision_id: str) -> None:
        with self.lock:
            self.record["decisions"] = [d for d in self.record["decisions"] if d["id"] != decision_id]
            self.storage.forget(decision_id)
            self.save()

    def _group(self, group_id: str, groups: list | None = None) -> dict:
        group = next((g for g in (groups if groups is not None else self.groups()) if g["id"] == group_id), None)
        if group is None:
            raise ReadError("Эта позиция уже изменилась. Выберите её в таблице ещё раз.")
        return group

    # ---------- представление ----------
    def item_view(self, uid: str) -> dict:
        item = self.items[uid]
        raw = f"{fmt(item.qty_raw)} {item.unit_raw}" if item.factor == 1 else f"{fmt(item.qty_raw)} × {item.unit_raw}"
        if item.by_hand:
            raw = "вписано вручную"
        return {"uid": uid, "doc": item.doc, "pos": item.pos, "name": item.name, "mark": item.mark,
                "maker": item.maker, "article": item.article, "qty": f"{fmt(item.qty)} {item.unit}", "raw": raw,
                "formula": item.formula, "note": item.note, "unit": item.unit, "unreadable": item.qty_raw is None,
                "row": item.ref.get("row"), "page": item.ref.get("page"), "place": item.place}

    def view(self) -> dict:
        with self.lock:
            groups = self.groups()
            total = engine.counts(groups)
            files = {k: {"name": Path(v["path"]).name, "path": v["path"], "exists": os.path.isfile(v["path"])}
                     for k, v in self.record["files"].items()}
            return {
                "kind": "eom",
                "id": self.record["id"], "object": self.record["object"], "created": self.record["created"],
                "files": files, "counts": total, "groups": groups,
                "items": {uid: self.item_view(uid) for uid in self.items},
                "agent": self.record["agent_status"], "chat": self.record["chat"],
                "agreed": total["diff"] == 0 and total["manual"] == 0, "stats": self.est.stats,
                "reading": self.reading_view(),
                "edits": list(self.record.get("edits") or []),
                "editable_files": self.editable_files(),
            }

    def editable_files(self) -> list[dict]:
        out = []
        for k in ("est", "spec"):
            info = self.record["files"].get(k) or {}
            p = info.get("path", "")
            ext = Path(p).suffix.lower()
            out.append({
                "id": k,
                "name": Path(p).name if p else k,
                "path": p,
                "ext": ext.lstrip("."),
                "editable": ext in (".xlsx", ".xlsm", ".xls", ".docx", ".pdf"),
                "default_role": "ref" if ext == ".pdf" else "edit",
                "exists": os.path.isfile(p),
            })
        return out

    def edit_doc(
        self,
        file_id: str,
        sheet: str = "",
        focus_row: int = 1,
        focus_loc: str = "",
        page: int = 1,
        pdf_mode: str = "table",
        quote: str = "",
    ) -> dict:
        info = next((f for f in self.editable_files() if f["id"] == file_id), None)
        if not info:
            raise ReadError(f"Файл {file_id} не найден в этой проверке.")
        return editor.load_editable_document(
            info["path"],
            file_id=file_id,
            sheet=sheet,
            focus_row=focus_row,
            focus_loc=focus_loc,
            page=page,
            edits=self.record.get("edits") or [],
            pdf_mode=pdf_mode,
            quote=quote,
        )

    def apply_edit(self, payload: dict) -> dict:
        with self.lock:
            edits = self.record.setdefault("edits", [])
            file_id = str(payload.get("file_id", ""))
            info = next((f for f in self.editable_files() if f["id"] == file_id), None)
            if not info or not info["editable"]:
                raise ReadError("Этот файл нельзя редактировать.")
            kind = str(payload.get("kind", "excel"))
            old_val = str(payload.get("old_value", ""))
            new_val = str(payload.get("new_value", ""))
            sheet = str(payload.get("sheet", ""))
            row = int(payload.get("row", 0) or 0)
            col = int(payload.get("col", 0) or 0)
            para = int(payload.get("para", 0) or 0)
            page = int(payload.get("page", 1) or 1)
            issue_id = str(payload.get("issue_id", ""))
            issue_title = str(payload.get("issue_title", ""))

            def _same_slot(e: dict) -> bool:
                if e.get("file_id") != file_id or e.get("kind") != kind:
                    return False
                if kind == "docx":
                    return int(e.get("para", 0)) == para
                if kind == "pdf_para":
                    return int(e.get("page", 1) or 1) == page and int(e.get("para", 0)) == para
                if kind == "pdf_cell":
                    return int(e.get("page", 1) or 1) == page and int(e.get("row", 0)) == row and int(e.get("col", 0)) == col
                return (e.get("sheet") or "") == sheet and int(e.get("row", 0)) == row and int(e.get("col", 0)) == col

            existing = next((e for e in edits if _same_slot(e)), None)
            if existing:
                old_val = existing["old_value"]
                edits[:] = [e for e in edits if not _same_slot(e)]
            if new_val.strip() != old_val.strip():
                edits.append({
                    "id": new_id(),
                    "time": now(),
                    "file_id": file_id,
                    "file_name": info["name"],
                    "kind": kind,
                    "sheet": sheet,
                    "page": page,
                    "row": row,
                    "col": col,
                    "para": para,
                    "old_value": old_val,
                    "new_value": new_val.strip(),
                    "issue_id": issue_id,
                    "issue_title": issue_title,
                })
            self.save()
            return self.view()

    def undo_edit(self, edit_id: str) -> dict:
        with self.lock:
            edits = self.record.setdefault("edits", [])
            self.record["edits"] = [e for e in edits if e.get("id") != edit_id]
            self.save()
            return self.view()

    def clear_edits(self) -> dict:
        with self.lock:
            self.record["edits"] = []
            self.save()
            return self.view()

    # ---------- как программа прочитала документы ----------
    def reading_view(self) -> dict:
        est, spec = self.est, self.spec
        notes_est, notes_spec = [], []
        est_stats, spec_stats = est.stats or {}, spec.stats or {}
        est_rows = [["Материалов и оборудования", str(est_stats.get("materials", len(est.items)))]]
        if "numbered" in est_stats:
            est_rows.append(["Пронумерованных позиций в таблице", f"{est_stats['numbered']}, из них работ: {est_stats.get('works', 0)}"])
        if est.resources:
            est_rows.append(["Ресурсов внутри расценок", str(len(est.resources))])
        for entry in est_stats.get("reading") or []:
            columns = "; ".join(f"{label}: «{text or 'без подписи'}», столбец {letter}"
                                for label, text, letter in entry["columns"])
            est_rows.append([f"Лист «{entry['sheet']}»", f"шапка таблицы в строке {entry['row']}. {columns}"])
            if entry.get("unclear"):
                notes_est.append(f"Лист «{entry['sheet']}»: несколько столбцов количества ("
                                 + ", ".join(f"«{t}»" for t in entry["unclear"]) + "), нужный выбрать нельзя.")
        if est_stats.get("skipped_sheets"):
            est_rows.append(["Листы без таблицы позиций", ", ".join(f"«{s}»" for s in est_stats["skipped_sheets"])])
        notes_est += [p["text"] for p in est.problems]
        reading = spec_stats.get("reading") or {}
        pages = reading.get("pages_read") or []
        spec_rows = [["Страниц в файле", str(spec_stats.get("pages", "—"))],
                     ["Страниц, где прочитаны позиции", f"{len(pages)}" + (f" ({_ranges(pages)})" if pages else "")],
                     ["Позиций", str(spec_stats.get("positions", len(spec.items)))]]
        for entry in reading.get("tables") or []:
            columns = "; ".join(f"{label}: «{text or 'без подписи'}», столбец {number}"
                                for label, text, number in entry["columns"])
            spec_rows.append([f"Таблица на стр. {_ranges(entry['pages'])}", columns])
            if entry.get("unclear"):
                notes_spec.append(f"Стр. {_ranges(entry['pages'])}: несколько столбцов количества ("
                                  + ", ".join(f"«{t}»" for t in entry["unclear"]) + "), нужный выбрать нельзя.")
        notes_spec += [p["text"] for p in spec.problems]
        if reading.get("shifted"):
            notes_spec.append(f"Стр. {_ranges(reading['shifted'])}: текст в PDF сдвинут относительно линий таблицы. "
                              "Программа это учла, но выборочно сверьте марки и количества с самим файлом.")
        for name, document, rows in (("Смета", est, est_rows), ("Спецификация", spec, spec_rows)):
            shown = [f"{label} «{document.meta[key]}»" for key, label in (("object", "объект"), ("revision", "редакция"))
                     if document.meta.get(key)]
            rows.append(["Объект и редакция в шапке", ", ".join(shown) if shown else "в шапке не указаны"])
        attention = bool(notes_est or notes_spec)
        summary = (f"Смета: {est_stats.get('materials', len(est.items))} позиций. "
                   f"Спецификация: {spec_stats.get('positions', len(spec.items))} позиций"
                   + (f" на {len(pages)} из {spec_stats['pages']} страниц" if "pages" in spec_stats else "") + ".")
        return {"summary": summary, "attention": attention, "est": {"title": "Эталонная смета", "rows": est_rows,
                                                                    "notes": notes_est},
                "spec": {"title": "Проектная спецификация", "rows": spec_rows, "notes": notes_spec}}

    # ---------- файлы ----------
    def path(self, kind: str) -> str:
        return self.record["files"][kind]["path"]

    def check_file(self, kind: str) -> str | None:
        """None — файл на месте и не менялся, иначе объяснение."""
        info = self.record["files"][kind]
        if not os.path.isfile(info["path"]):
            return "missing"
        return None if file_hash(info["path"]) == info["sha"] else "changed"

    def relocate(self, kind: str, path: str) -> None:
        with self.lock:
            if file_hash(path) != self.record["files"][kind]["sha"]:
                raise ReadError("Это другой файл или его изменили после проверки. Для него запустите новую проверку.")
            self.record["files"][kind]["path"] = path
            self.save()

    def export_report(self, path: str) -> None:
        with self.lock:
            report.build(path, self.record, self.items, self.groups(), self.reading_view())

    def export_estimate(self, path: str) -> None:
        total = engine.counts(self.groups())
        if total["diff"] or total["manual"]:
            raise ReadError("Смету можно скачать, только когда нет расхождений и неразобранных позиций.")
        if self.check_file("est"):
            raise ReadError("Файл сметы переместили или изменили после проверки. Запустите проверку заново.")
        if system.same_file(path, self.path("est")):
            raise ReadError("Выберите другое имя: исходный файл не перезаписывается.")
        shutil.copyfile(self.path("est"), path)

    # ---------- чат ----------
    def ask(self, provider, group_id: str | None, question: str) -> dict:
        groups = self.groups()
        history = list(self.record["chat"])
        answer = agent.chat(provider, self.items, groups, group_id, history, question)
        return self.add_chat(group_id, question, answer["text"], answer["proposal"])

    def add_chat(self, group_id, question: str, text: str, proposal=None) -> dict:
        with self.lock:
            title = next((g["title"] for g in self.groups() if g["id"] == group_id), "")
            self.record["chat"].append({"role": "user", "text": question[:2000], "about": title})
            reply = {"role": "ai", "text": text, "proposal": proposal, "about": title}
            self.record["chat"].append(reply)
            self.record["chat"] = self.record["chat"][-200:]
            self.storage.save(self.record)
            return reply

    def letter(self) -> str:
        """Черновик письма. Составляется программой, чтобы числа не исказились."""
        lines = []
        for number, group in enumerate([g for g in self.groups() if g["status"] == "diff"], 1):
            places = "; ".join(self.items[u].place for u in group["spec"] + group["est"])
            facts = " ".join(f["text"] for f in group["findings"] if f["level"] == "diff")
            lines.append(f"{number}. {group['title']}. {facts}\n   ({places})")
        if not lines:
            return "Расхождений в отчёте нет, письмо проектировщику не требуется."
        return (f"Добрый день!\n\nПри сверке спецификации раздела ЭОМ с эталонной сметой по объекту "
                f"«{self.record['object']}» обнаружены расхождения:\n\n" + "\n".join(lines)
                + "\n\nПросим проверить и сообщить, какие данные верны.\n\nС уважением,")


class UniversalSession:
    """Сессия универсального ИИ-анализа (1..N файлов + произвольная задача)."""

    kind = "universal"

    def __init__(self, storage: Storage, record: dict):
        self.storage = storage
        self.record = record
        self.lock = threading.RLock()

    @staticmethod
    def _counts(findings: list) -> dict:
        return {
            "diff": sum(1 for f in findings if f.get("status") == "diff"),
            "manual": sum(1 for f in findings if f.get("status") == "manual"),
            "match": sum(1 for f in findings if f.get("status") == "match"),
            "info": sum(1 for f in findings if f.get("status") == "info"),
            "all": len(findings),
        }

    @classmethod
    def create(
        cls,
        storage: Storage,
        paths: list[str],
        task: str,
        object_name: str,
        settings: dict,
        progress=lambda *_: None,
        backend=None,
        output_format: str = "auto",
        *,
        persist: bool = True,
    ) -> "UniversalSession":
        task = (task or "").strip()
        if not paths:
            raise ReadError("Добавьте хотя бы один файл (Excel, PDF или Word).")
        if not task:
            raise ReadError("Напишите, что нужно проверить или посчитать.")
        progress("Читаю и индексирую загруженные файлы…", 5)
        store = DocStore(paths)
        result = universal_agent.run_universal_analysis(
            store, task, settings, progress=progress, backend=backend, output_format=output_format
        )
        rep = result["report"]
        findings = rep.get("findings") or []
        complete = rep["coverage"]["complete"]
        ufiles = [
            {
                "id": doc.file_id,
                "name": doc.name,
                "kind": doc.kind,
                "path": doc.path,
                "sha": file_hash(doc.path),
            }
            for doc in store.docs.values()
        ]
        default_title = task[:60] + ("…" if len(task) > 60 else "")
        record = {
            "id": new_id(),
            "kind": "universal",
            "created": now(),
            "object": (object_name or "").strip() or default_title,
            "task": task,
            "universal_files": ufiles,
            "universal_report": rep,
            "universal_trace": result["trace"],
            "universal_meta": {
                "provider": result["provider"],
                "elapsed_sec": result["elapsed_sec"],
                "total_tokens": result["total_tokens"],
                "steps": result["steps"],
            },
            "agent_status": {
                "state": "ok" if complete else "partial",
                "provider": result["provider"],
                "message": (
                    f"Свободный ИИ-анализ ({result['provider']}): {result['steps']} шагов, "
                    f"{result['elapsed_sec']} с. Проверьте ключевые выводы по ссылкам."
                ),
            },
            "counts": cls._counts(findings),
            "decisions": [],
            "chat": [],
        }
        session = cls(storage, record)
        if persist:
            session.save()
        return session

    def save(self) -> None:
        with self.lock:
            findings = (self.record.get("universal_report") or {}).get("findings") or []
            self.record["counts"] = self._counts(findings)
            self.storage.save(self.record)

    def decide_finding(self, finding_id: str, new_status: str, note: str = "") -> None:
        if new_status not in ("diff", "manual", "match", "info"):
            raise ReadError("Неверный статус находки.")
        with self.lock:
            findings = (self.record.get("universal_report") or {}).get("findings") or []
            target = next((f for f in findings if f.get("id") == finding_id), None)
            if target is None:
                raise ReadError("Находка не найдена.")
            target["status"] = new_status
            if note is not None:
                target["user_note"] = str(note).strip()[:500]
            self.record["decisions"].append({
                "id": new_id(), "time": now(), "finding": finding_id,
                "status": new_status, "reason": target.get("user_note", ""),
            })
            self.save()

    def source_view(self, file_id: str, location: str) -> dict:
        info = next((f for f in self.record.get("universal_files", []) if f["id"] == file_id), None)
        if not info:
            raise ReadError(f"Файл {file_id} не найден в этой проверке.")
        path = info["path"]
        if not os.path.isfile(path):
            return {"type": "missing", "kind": info["kind"], "path": path}
        kind = info["kind"]
        loc = (location or "").strip()
        if kind == "excel":
            sheet = ""
            row = 1
            m_sheet = re.search(r"sheet:([^:]+)", loc, re.I)
            if m_sheet:
                sheet = m_sheet.group(1)
            m_row = re.search(r"row[:\s]*(\d+)", loc, re.I)
            if m_row:
                row = int(m_row.group(1))
            view = preview.generic_excel_view(path, sheet, row)
        elif kind == "pdf":
            m_page = re.search(r"page[:\s]*(\d+)", loc, re.I)
            page_num = int(m_page.group(1)) if m_page else 1
            view = preview.pdf_view(path, page_num, [])
        elif kind == "docx":
            view = preview.docx_view(path, loc)
        else:
            raise ReadError(f"Предпросмотр не поддерживается для {info['name']}.")
        view["place"] = f"{info['name']} ({loc or 'документ'})"
        view["changed"] = file_hash(path) != info.get("sha", "")
        return view

    def export_report(self, path: str) -> None:
        with self.lock:
            report.build_universal(path, self.record)

    def ask_chat(self, question: str, settings: dict) -> dict:
        answer = universal_agent.ask_universal_chat(self.record, question, settings)
        with self.lock:
            self.record["chat"].append({"role": "user", "text": question[:2000], "about": ""})
            reply = {"role": "ai", "text": answer, "proposal": None, "about": ""}
            self.record["chat"].append(reply)
            self.record["chat"] = self.record["chat"][-200:]
            self.storage.save(self.record)
            return reply

    def view(self) -> dict:
        with self.lock:
            rep = self.record.get("universal_report") or {}
            findings = rep.get("findings") or []
            ufiles = [
                {**f, "exists": os.path.isfile(f["path"])}
                for f in self.record.get("universal_files", [])
            ]
            return {
                "kind": "universal",
                "id": self.record["id"],
                "object": self.record["object"],
                "created": self.record["created"],
                "task": self.record.get("task", ""),
                "universal_files": ufiles,
                "summary": rep.get("summary", ""),
                "answer_text": rep.get("answer_text") or rep.get("summary", ""),
                "recommended_view": rep.get("recommended_view", "table"),
                "kpi": rep.get("kpi") or [],
                "findings": findings,
                "coverage": rep.get("coverage"),
                "reading_passport": rep.get("reading_passport") or (rep.get("coverage") or {}).get("passports") or [],
                "verification_stats": rep.get("verification_stats") or {},
                "trace": self.record.get("universal_trace") or [],
                "meta": self.record.get("universal_meta") or {},
                "counts": self._counts(findings),
                "agent": self.record.get("agent_status") or {},
                "chat": self.record.get("chat") or [],
                "edits": list(self.record.get("edits") or []),
                "editable_files": self.editable_files(),
                "agreed": False,
            }

    def editable_files(self) -> list[dict]:
        out = []
        for f in self.record.get("universal_files", []):
            p = f.get("path", "")
            ext = Path(p).suffix.lower()
            out.append({
                "id": f["id"],
                "name": f.get("name") or Path(p).name,
                "path": p,
                "ext": ext.lstrip("."),
                "editable": ext in (".xlsx", ".xlsm", ".xls", ".docx", ".pdf"),
                "default_role": "ref" if ext == ".pdf" else "edit",
                "exists": os.path.isfile(p),
            })
        return out

    def edit_doc(
        self,
        file_id: str,
        sheet: str = "",
        focus_row: int = 1,
        focus_loc: str = "",
        page: int = 1,
        pdf_mode: str = "table",
        quote: str = "",
    ) -> dict:
        info = next((f for f in self.editable_files() if f["id"] == file_id), None)
        if not info:
            raise ReadError(f"Файл {file_id} не найден в этой проверке.")
        return editor.load_editable_document(
            info["path"],
            file_id=file_id,
            sheet=sheet,
            focus_row=focus_row,
            focus_loc=focus_loc,
            page=page,
            edits=self.record.get("edits") or [],
            pdf_mode=pdf_mode,
            quote=quote,
        )

    def _sync_finding_from_edits(self, issue_id: str) -> None:
        if not issue_id:
            return
        findings = (self.record.get("universal_report") or {}).get("findings") or []
        target = next((f for f in findings if f.get("id") == issue_id), None)
        if not target:
            return
        rel = [e for e in (self.record.get("edits") or []) if e.get("issue_id") == issue_id]
        if rel:
            if "orig_status" not in target:
                target["orig_status"] = target.get("status", "manual")
            target["status"] = "match"
            last = rel[-1]
            target["user_note"] = f"Исправлено вами: {last['old_value']} → {last['new_value']}"
        elif "orig_status" in target:
            target["status"] = target.pop("orig_status")
            target["user_note"] = ""

    def apply_edit(self, payload: dict) -> dict:
        with self.lock:
            edits = self.record.setdefault("edits", [])
            file_id = str(payload.get("file_id", ""))
            info = next((f for f in self.editable_files() if f["id"] == file_id), None)
            if not info or not info["editable"]:
                raise ReadError("Этот файл нельзя редактировать.")
            kind = str(payload.get("kind", "excel"))
            old_val = str(payload.get("old_value", ""))
            new_val = str(payload.get("new_value", ""))
            sheet = str(payload.get("sheet", ""))
            row = int(payload.get("row", 0) or 0)
            col = int(payload.get("col", 0) or 0)
            para = int(payload.get("para", 0) or 0)
            page = int(payload.get("page", 1) or 1)
            issue_id = str(payload.get("issue_id", ""))
            issue_title = str(payload.get("issue_title", ""))

            def _same_slot(e: dict) -> bool:
                if e.get("file_id") != file_id or e.get("kind") != kind:
                    return False
                if kind == "docx":
                    return int(e.get("para", 0)) == para
                if kind == "pdf_para":
                    return int(e.get("page", 1) or 1) == page and int(e.get("para", 0)) == para
                if kind == "pdf_cell":
                    return int(e.get("page", 1) or 1) == page and int(e.get("row", 0)) == row and int(e.get("col", 0)) == col
                return (e.get("sheet") or "") == sheet and int(e.get("row", 0)) == row and int(e.get("col", 0)) == col

            existing = next((e for e in edits if _same_slot(e)), None)
            if existing:
                old_val = existing["old_value"]
                edits[:] = [e for e in edits if not _same_slot(e)]
            if new_val.strip() != old_val.strip():
                edits.append({
                    "id": new_id(),
                    "time": now(),
                    "file_id": file_id,
                    "file_name": info["name"],
                    "kind": kind,
                    "sheet": sheet,
                    "page": page,
                    "row": row,
                    "col": col,
                    "para": para,
                    "old_value": old_val,
                    "new_value": new_val.strip(),
                    "issue_id": issue_id,
                    "issue_title": issue_title,
                })
            self._sync_finding_from_edits(issue_id)
            self.save()
            return self.view()

    def undo_edit(self, edit_id: str) -> dict:
        with self.lock:
            edits = self.record.setdefault("edits", [])
            removed = next((e for e in edits if e.get("id") == edit_id), None)
            self.record["edits"] = [e for e in edits if e.get("id") != edit_id]
            if removed and removed.get("issue_id"):
                self._sync_finding_from_edits(removed["issue_id"])
            self.save()
            return self.view()

    def clear_edits(self) -> dict:
        with self.lock:
            issue_ids = {e.get("issue_id", "") for e in (self.record.get("edits") or []) if e.get("issue_id")}
            self.record["edits"] = []
            for iid in issue_ids:
                self._sync_finding_from_edits(iid)
            self.save()
            return self.view()


def open_session(storage: Storage, record: dict) -> Session | UniversalSession:
    if record.get("kind") == "universal":
        return UniversalSession(storage, record)
    return Session(storage, record)
