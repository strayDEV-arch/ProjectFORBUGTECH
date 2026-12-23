"""Отчёт о сверке в Excel."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

from .engine import counts
from .normalize import fmt, signed, dec

SHEETS = (("diff", "Расхождения", "F8D7DA"), ("manual", "Проверить вручную", "FFF0C2"), ("match", "Совпадает", "D5F0E0"))
COLUMNS = (("№", 6), ("Позиция", 48), ("По смете", 16), ("По спецификации", 18), ("Разница", 20),
           ("В чём отличие и почему", 70), ("Где в смете", 36), ("Где в спецификации", 32),
           ("Решение сотрудника", 36), ("Заключение агента", 48))
THIN = Side(style="thin", color="B7C4BD")


def _put(sheet, row: int, column: int, value, bold=False, fill=None):
    cell = sheet.cell(row=row, column=column, value=value)
    if isinstance(value, str):
        cell.data_type = "s"        # текст из документов никогда не становится формулой
    cell.alignment = Alignment(wrap_text=True, vertical="top")
    cell.border = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
    if bold:
        cell.font = Font(bold=True)
    if fill:
        cell.fill = PatternFill("solid", fgColor=fill)
    return cell


def _table(sheet, headers, rows, fill):
    for number, (title, width) in enumerate(headers, 1):
        _put(sheet, 1, number, title, bold=True, fill=fill)
        sheet.column_dimensions[sheet.cell(1, number).column_letter].width = width
    for index, row in enumerate(rows, 2):
        for number, value in enumerate(row, 1):
            _put(sheet, index, number, value)
    sheet.freeze_panes = "C2"
    sheet.auto_filter.ref = sheet.dimensions
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.fitToWidth, sheet.page_setup.fitToHeight = 1, 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True


def _row(number: int, group: dict, items: dict) -> list:
    service = group["category"] in ("page", "doc", "sheet")          # строка не о позиции
    places = {side: "\n".join(items[u].place.split(", ", 1)[1] for u in group[side]) or ("—" if service else "позиции нет")
              for side in ("spec", "est")}
    delta = f"{signed(dec(group['delta']))} {group['unit']}" if group["delta"] is not None else group.get("short", "")
    details = [f["text"] for f in group["findings"] if f["level"] != "info"]
    details += [f["text"] for f in group["findings"] if f["level"] == "info"]
    decision = next((f["text"] for f in group["findings"] if f["code"] in ("confirmed", "rejected", "linked", "by_hand")), "")
    quantity = group["qty_est"] + (f"\n({group['qty_note']})" if group["qty_note"] else "")
    agent = group["agent"]["explanation"] if group["agent"] else ""
    absent = "—" if service else "нет"
    return [number, group["title"], quantity or absent, group["qty_spec"] or absent, delta, "\n".join(details),
            places["est"], places["spec"], decision, agent]


def build(path: str, record: dict, items: dict, groups: list, reading: dict | None = None) -> None:
    book = Workbook()
    summary = book.active
    summary.title = "Сводка"
    total = counts(groups)
    agent = record.get("agent_status", {})
    agreed = total["diff"] == 0 and total["manual"] == 0
    lines = [
        ("Объект", record["object"]), ("Дата отчёта", datetime.now().strftime("%d.%m.%Y %H:%M")),
        ("Эталонная смета", Path(record["files"]["est"]["path"]).name),
        ("Спецификация проекта", Path(record["files"]["spec"]["path"]).name),
        ("Итог", "Расхождений нет" if agreed else "Есть замечания: смета не согласована"),
        ("Расхождения", total["diff"]), ("Проверить вручную", total["manual"]), ("Совпадает", total["match"]),
        ("Проверка агентом", agent.get("message", "не выполнялась")),
        ("Как считали", "Единицы приведены к общим (например, 3 × 100 м = 300 м). Коэффициент запаса учитывается, "
                        "только если он записан в формуле объёма самой сметы. Цены не проверялись."),
    ]
    if reading:
        for side in ("est", "spec"):
            part = reading[side]
            lines.append((f"Чтение: {part['title'].lower()}", "\n".join(f"{k}: {v}" for k, v in part["rows"])))
            if part["notes"]:
                lines.append((f"Не прочитано: {part['title'].lower()}", "\n".join(part["notes"])))
    for index, (label, value) in enumerate(lines, 1):
        _put(summary, index, 1, label, bold=True, fill="E3EFE9")
        _put(summary, index, 2, value)
    summary.column_dimensions["A"].width, summary.column_dimensions["B"].width = 26, 90

    for status, title, fill in SHEETS:
        rows = [_row(n, g, items) for n, g in enumerate([g for g in groups if g["status"] == status], 1)]
        _table(book.create_sheet(title), COLUMNS, rows, fill)

    labels = dict((s, t) for s, t, _ in SHEETS)
    status_of = {u: labels[g["status"]] for g in groups for u in g["spec"] + g["est"]}
    source = [[i.place, i.name, i.mark, f"{fmt(i.qty_raw)} × {fmt(i.factor)} {i.unit}" if i.factor != 1
               else f"{fmt(i.qty_raw)} {i.unit}", i.formula, i.note, status_of.get(i.uid, "")] for i in items.values()]
    _table(book.create_sheet("Исходные строки"),
           (("Где", 44), ("Наименование", 60), ("Марка", 30), ("Количество", 18), ("Формула", 26),
            ("Примечание", 26), ("Результат", 20)), source, "E3EFE9")
    book.save(path)


def build_universal(path: str, record: dict) -> None:
    """Экспорт универсального ИИ-отчёта v2 в Excel."""
    book = Workbook()
    summary = book.active
    summary.title = "Сводка"
    rep = record.get("universal_report") or {}
    findings = rep.get("findings") or []
    vstats = rep.get("verification_stats") or {}
    ufiles = record.get("universal_files") or []
    counts_u = {
        "diff": sum(1 for f in findings if f.get("status") == "diff"),
        "manual": sum(1 for f in findings if f.get("status") == "manual"),
        "match": sum(1 for f in findings if f.get("status") == "match"),
        "info": sum(1 for f in findings if f.get("status") == "info"),
    }
    lines = [
        ("Название", record.get("object", "")),
        ("Режим", "Универсальный ИИ-анализ (v2)"),
        ("Дата отчёта", datetime.now().strftime("%d.%m.%Y %H:%M")),
        ("Задача пользователя", record.get("task", "")),
        ("Модель", record.get("agent_status", {}).get("provider", "")),
        ("Файлы", "\n".join(f"{f['id']}: {f['name']}" for f in ufiles)),
        ("Итог", rep.get("summary", "")),
        ("Расхождения / проблемы", counts_u["diff"]),
        ("Проверить вручную", counts_u["manual"]),
        ("Совпадает / выполнено", counts_u["match"]),
        ("Справочно", counts_u["info"]),
        ("Проверка ссылок кодом", f"Подтверждено {vstats.get('verified', 0)} из {vstats.get('total', len(findings))}"),
    ]
    passports = rep.get("reading_passport") or (rep.get("coverage") or {}).get("passports") or []
    if passports:
        lines.append(("Паспорт чтения документов", "\n".join(str(p.get("human_note") or "") for p in passports if isinstance(p, dict))))
    for index, (label, value) in enumerate(lines, 1):
        _put(summary, index, 1, label, bold=True, fill="E3EFE9")
        _put(summary, index, 2, value)
    summary.column_dimensions["A"].width, summary.column_dimensions["B"].width = 28, 95

    missed = (rep.get("coverage") or {}).get("uncovered") or []
    if missed:
        gaps = book.create_sheet("Непроверенные части")
        columns = ("Документ", "Участок", "Непроверенные данные", "Начало", "Конец")
        for col, value in enumerate(columns, 1):
            _put(gaps, 1, col, value, bold=True, fill="E3EFE9")
        labels = {"table": "Строки таблицы", "text": "Символы текста",
                  "graphic": "Схема или изображение", "unreadable": "Нет извлекаемого содержимого",
                  "llm_batch": "Пакетная проверка ИИ"}
        for index, part in enumerate(missed, 2):
            lbl = part.get("reason") or labels.get(part.get("kind", ""), str(part.get("kind", "")))
            values = (part.get("name", ""), part.get("location", ""), lbl, part.get("start"), part.get("end"))
            for col, value in enumerate(values, 1):
                _put(gaps, index, col, value)
        for col, width in zip("ABCDE", (38, 32, 30, 11, 11)):
            gaps.column_dimensions[col].width = width

    status_ru = {"diff": "Расхождение", "manual": "Проверить вручную", "match": "Совпадает", "info": "Справочно"}
    file_names = {f["id"]: f["name"] for f in ufiles}
    rows = []
    ev_rows = []
    for idx, f in enumerate(findings, 1):
        evs = f.get("evidence") or []
        ev_text = "\n".join(
            f"{file_names.get(e.get('file_id', ''), e.get('file_id', ''))} ({e.get('location', '')}): {e.get('quote', '')}"
            for e in evs
        )
        rows.append([
            idx,
            status_ru.get(f.get("status", "manual"), "Проверить вручную"),
            f.get("title", ""),
            f.get("details", ""),
            ev_text or "—",
            "Подтверждено" if f.get("verified") else f"Требует проверки ({f.get('verify_note', '')})",
            f.get("user_note", ""),
        ])
        for e in evs:
            ev_rows.append([
                idx,
                f.get("title", ""),
                file_names.get(e.get("file_id", ""), e.get("file_id", "")),
                e.get("location", ""),
                e.get("quote", ""),
                "Да" if e.get("verified") else "Нет",
            ])

    _table(
        book.create_sheet("Находки"),
        (("№", 6), ("Статус", 20), ("Заголовок", 42), ("Подробности", 70),
         ("Источники и цитаты", 55), ("Проверка ссылок", 28), ("Пометка сотрудника", 32)),
        rows,
        "D5F0E0",
    )
    _table(
        book.create_sheet("Источники"),
        (("№ находки", 12), ("Заголовок", 38), ("Файл", 32), ("Место", 24), ("Цитата", 64), ("Подтверждено", 16)),
        ev_rows,
        "E3EFE9",
    )
    trace_rows = [
        [t.get("step", ""), t.get("action", ""), t.get("sec", ""), "OK" if t.get("ok") else "Ошибка",
         t.get("error") or t.get("detail") or t.get("stdout", "")]
        for t in record.get("universal_trace", [])
    ]
    _table(
        book.create_sheet("Шаги проверки"),
        (("Шаг", 8), ("Инструмент", 26), ("Сек.", 10), ("Статус", 12), ("Подробности", 80)),
        trace_rows,
        "E3EFE9",
    )
    book.save(path)
