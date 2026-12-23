"""Чтение спецификации из текстового PDF (таблица по форме ГОСТ 21.110 и похожие).

Всё, что не удалось прочитать, попадает в problems: такие случаи уходят на
ручную проверку и никогда не пропускаются молча.
"""
from __future__ import annotations

import re
from pathlib import Path

from .eom import pack_size
from .model import Document, Item, ReadError
from .normalize import dec, parse_unit, quantity_column, read_meta, soft

MIN_PAGE_TEXT = 25  # меньше символов — на странице нет текстового слоя
SUBTOTAL = ("итого", "всего", "промежуточный", "подытог", "итог ")
_LOOSE_ROW = re.compile(r"[а-яё]{3,}.*(?<![а-яё])(шт|м|компл|кг|упак)\.?\s+\d+(?:[.,]\d+)?(?:\s|$)", re.I)


def _clean(value) -> str:
    return " ".join(str(value or "").split())


READ_LABELS = (("pos", "Номер позиции"), ("name", "Наименование"), ("mark", "Тип, марка"), ("article", "Код, артикул"),
               ("maker", "Изготовитель"), ("unit", "Единица измерения"), ("qty", "Количество"),
               ("note", "Примечание"))


def _reading(row: list, columns: dict) -> list:
    return [[label, _clean(row[columns[key]])[:60] if columns[key] < len(row) else "", columns[key] + 1]
            for key, label in READ_LABELS if key in columns]


# Столбцы, которые для сверки не нужны: их можно не узнавать
_SPARE = ("масса", "вес", "цена", "стоимость", "сумма", "ндс")


def _unknown_titles(row: list, columns: dict) -> list:
    """Подписи столбцов, назначение которых программа не поняла: данные из них нигде не учитываются."""
    used = {v for k, v in columns.items() if isinstance(v, int)}
    titles = [_clean(v) for n, v in enumerate(row) if n not in used]
    return [t for t in titles if len(t) > 1 and not soft(t).startswith(_SPARE + ("кол", "всего", "общее", "итого"))
            and not t.replace(" ", "").isdigit()]


def _split_at_borders(word: dict, borders: list) -> list:
    """Тексты соседних ячеек могли слиться в одно слово: режем там, где между буквами проходит линия."""
    parts, current = [], [word["chars"][0]]
    for before, after in zip(word["chars"], word["chars"][1:]):
        if after["x0"] - before["x1"] > 0.8 and any(before["x1"] - 0.5 <= x <= after["x0"] + 0.5 for x in borders):
            parts.append(current)
            current = []
        current.append(after)
    parts.append(current)
    return [{"text": "".join(c["text"] for c in part), "x0": part[0]["x0"], "x1": part[-1]["x1"],
             "top": min(c["top"] for c in part), "bottom": max(c["bottom"] for c in part)} for part in parts]


def _cells(page, table) -> tuple:
    """Текст ячеек по словам, а не по отдельным буквам.

    В некоторых PDF текстовый слой сдвинут относительно линий на несколько пунктов. Если раскладывать
    по буквам, первая буква марки уезжает в соседний столбец. Слово целиком идёт туда, где лежит его середина.

    Возвращает (строки, для каждой ячейки список (верх, низ, текст) её строк, текст сдвинут).
    """
    borders = sorted({c[0] for c in table.cells} | {c[2] for c in table.cells})
    left, top, right, bottom = table.bbox
    words, shifted = [], 0
    for word in page.extract_words(return_chars=True):
        middle = (word["top"] + word["bottom"]) / 2
        if not (top <= middle < bottom and left - 8 <= word["x0"] and word["x1"] <= right + 8):
            continue
        for part in _split_at_borders(word, borders):
            if any(part["x0"] + 0.8 < x < part["x1"] - 0.8 for x in borders):
                shifted += 1
            words.append(part)
    rows, lines = [], []
    for row in table.rows:
        texts, layout = [], []
        for cell in row.cells:
            if cell is None:
                texts.append(None)
                layout.append([])
                continue
            inside = [w for w in words if cell[0] <= (w["x0"] + w["x1"]) / 2 < cell[2]
                      and cell[1] <= (w["top"] + w["bottom"]) / 2 < cell[3]]
            grouped: list = []
            for word in sorted(inside, key=lambda w: (w["top"], w["x0"])):
                if grouped and abs(grouped[-1][0]["top"] - word["top"]) <= 3:
                    grouped[-1].append(word)
                else:
                    grouped.append([word])
            found = [(min(w["top"] for w in g), max(w["bottom"] for w in g),
                      " ".join(w["text"] for w in sorted(g, key=lambda w: w["x0"]))) for g in grouped]
            texts.append("\n".join(text for _, _, text in found))
            layout.append(found)
        rows.append(texts)
        lines.append(layout)
    return rows, lines, shifted >= 3


def _return_lines(table, rows: list, lines: list, columns: dict) -> set:
    """Первая строка двухстрочного названия оказалась в ячейке выше (лежит на самой линии): возвращаем.

    Возвращает номера строк таблицы, которые так исправлены: их надо показать человеку.
    """
    moved: set = set()
    name = columns["name"]
    for index in range(len(rows) - 1):
        cell = table.rows[index].cells[name] if name < len(table.rows[index].cells) else None
        found = lines[index][name] if name < len(lines[index]) else []
        following = _clean(rows[index + 1][name]) if name < len(rows[index + 1]) else ""
        if not cell or len(found) < 2 or not following or not (following[0] == "(" or following[0].islower()):
            continue
        (above_top, above_bottom, _), (top, bottom, text) = found[-2], found[-1]
        if bottom >= cell[3] - 1 and top - above_top > 1.5 * (above_bottom - above_top):
            rows[index][name] = "\n".join(t for _, _, t in found[:-1])
            rows[index + 1][name] = f"{text}\n{rows[index + 1][name]}"
            moved |= {index, index + 1}
    return moved


def _header(row: list) -> dict | None:
    columns: dict = {}
    quantities: dict = {}
    for number, value in enumerate(row):
        cell = soft(_clean(value))
        if not cell:
            continue
        if cell.startswith(("поз", "№")):
            columns.setdefault("pos", number)
        elif "наименование" in cell:
            columns.setdefault("name", number)
        elif cell.startswith(("тип", "марка", "обозначение")):
            columns.setdefault("mark", number)
        elif cell.startswith(("код", "артикул")):
            columns.setdefault("article", number)
        elif cell.startswith(("изготовитель", "завод", "поставщик", "производитель")):
            columns.setdefault("maker", number)
        elif cell.startswith("ед"):
            columns.setdefault("unit", number)
        elif cell.startswith(("кол", "всего кол", "общее кол", "итого кол")):
            quantities[number] = cell
        elif cell.startswith("примеч"):
            columns.setdefault("note", number)
    if quantities:
        columns["qty"], doubtful = quantity_column(quantities)
        if doubtful:
            columns["qty_unclear"] = doubtful
    return columns if {"name", "unit", "qty"} <= set(columns) else None


def _under_header(rows: list, start: int, columns: dict) -> int:
    """Второй этаж шапки под «Количество»: «на этаж», «всего». Возвращает номер первой строки данных."""
    if start >= len(rows):
        return start
    cells = [_clean(v) for v in rows[start]]
    if any(cells[n] for n in (columns["name"], columns["unit"]) if n < len(cells)):
        return start
    subs = {}
    for number in range(columns["qty"], len(cells)):
        if number != columns["qty"] and number in columns.values():
            break
        if cells[number] and dec(cells[number]) is None:
            subs[number] = soft(cells[number])
    if len(subs) < 2:
        return start
    columns["qty"], doubtful = quantity_column(subs)
    columns.pop("qty_unclear", None)
    if doubtful:
        columns["qty_unclear"] = doubtful
    return start + 1


def _problem(document: Document, page: int, text: str) -> None:
    """Одна запись на страницу: она же станет отдельной строкой отчёта."""
    known = next((p for p in document.problems if p["page"] == page and "column" not in p), None)
    if known is None:
        document.problems.append({"page": page, "text": text})
    elif text not in known["text"]:
        known["text"] += " " + text


def _holds_positions(rows: list) -> bool:
    for row in rows:
        cells = [_clean(v) for v in row]
        if (any(c and parse_unit(c)[2] and not c[0].isdigit() for c in cells)
                and any(dec(c) is not None for c in cells)):
            return True
    return False


def read_spec(path: str) -> Document:
    import pdfplumber

    if Path(path).suffix.lower() != ".pdf":
        raise ReadError("Спецификация должна быть файлом PDF.")
    document = Document(kind="spec", path=str(path))
    try:
        with pdfplumber.open(path) as pdf:
            columns, width = None, 0
            tables_read: list = []          # какие столбцы нашлись и на каких страницах
            pages_read: list = []
            tables_checked: list[tuple[int, int]] = []
            shifted_pages: list = []
            header_lines: list = []
            heading = {"text": ""}          # последний подзаголовок таблицы: «Щит ЩР-1», «Этаж 2»
            for number, page in enumerate(pdf.pages, 1):
                if len(page.chars) < MIN_PAGE_TEXT:
                    _problem(document, number, f"Страница {number} спецификации без текстового слоя (скан или "
                             "картинка): прочитать её нельзя, проверьте вручную.")
                    continue
                before = len(document.items)
                recognised = False
                tables = page.find_tables()
                if len(header_lines) < 40:
                    header_lines += _text_above(page, tables)
                for table_index, table in enumerate(tables):
                    rows, lines, shifted = _cells(page, table)
                    start = 0
                    for index, row in enumerate(rows[:6]):
                        header = _header(row)
                        if header:
                            columns, width, start, recognised = header, len(row), index + 1, True
                            found = _reading(row, columns)
                            if tables_read and tables_read[-1]["columns"] == found:
                                if number not in tables_read[-1]["pages"]:
                                    tables_read[-1]["pages"].append(number)
                            else:
                                tables_read.append({"pages": [number], "columns": found,
                                                    "unclear": list(columns.get("qty_unclear") or [])})
                            for title in _unknown_titles(row, columns):
                                document.problems.append({
                                    "page": number, "column": title[:60],
                                    "text": f"На странице {number} не распознан столбец «{title[:60]}»: данные из него "
                                            "не сверялись. Проверьте, не марка ли это или другая важная графа."})
                            start = _under_header(rows, start, columns)
                            break
                    else:
                        first_txt = " ".join(str(c or "") for r in rows[:2] for c in r).lower().replace("ё", "е")
                        is_aux_tbl = (
                            (("площ" in first_txt or "м²" in first_txt) and ("помещ" in first_txt or "кат." in first_txt))
                            or ("изм." in first_txt and "подп." in first_txt)
                        )
                        if is_aux_tbl or not columns or not rows or len(rows[0]) != width:
                            if not is_aux_tbl and _holds_positions(rows):
                                _problem(document, number, f"На странице {number} есть таблица с единицами и "
                                         "количествами, не похожая на спецификацию: проверьте её вручную.")
                            continue
                        recognised = True  # продолжение таблицы без повторного заголовка
                    if shifted:                     # только для таблиц спецификации, не для экспликаций
                        shifted_pages.append(number)
                    moved = _return_lines(table, rows, lines, columns)
                    table_before = len(document.items)
                    for index in range(start, len(rows)):
                        count = len(document.items)
                        _row(document, number, page, table.rows[index].bbox, index, rows[index], columns, heading)
                        if index in moved and len(document.items) > count:
                            document.items[-1].flags.append({
                                "level": "check", "code": "layout",
                                "text": f"На странице {number} название этой строки перемешалось с соседней: "
                                        "сверьте его с PDF."})
                    if len(document.items) > table_before:
                        tables_checked.append((number, table_index))
                if recognised and _rows_outside(page, tables):
                    _problem(document, number, f"На странице {number} есть строки с единицей и количеством вне "
                             "таблицы спецификации: проверьте их вручную.")
                if len(document.items) > before:
                    pages_read.append(number)
                if not recognised or len(document.items) == before:
                    _problem(document, number, f"На странице {number} не найдена таблица спецификации: "
                             "проверьте страницу вручную.")
            document.stats = {"pages": len(pdf.pages), "positions": len(document.items),
                              "reading": {"tables": tables_read, "pages_read": pages_read,
                                          "shifted": sorted(set(shifted_pages)), "tables_checked": tables_checked}}
            document.meta = read_meta(header_lines)
    except FileNotFoundError:
        raise ReadError(f"Файл спецификации не найден: {path}")
    except PermissionError:
        raise ReadError("Нет доступа к файлу спецификации.")
    except ReadError:
        raise
    except Exception as error:
        raise ReadError(f"Не удалось открыть PDF. Файл повреждён или защищён паролем. ({type(error).__name__})")
    if not document.items:
        if document.problems and all("без текстового слоя" in p["text"] for p in document.problems):
            return document  # скан: сверять нечего, всё уйдёт на ручную проверку
        raise ReadError("В PDF не найдена таблица спецификации. Проверьте, что выбран нужный файл, "
                        "а не листы с чертежами.")
    return document


def _text_above(page, tables) -> list:
    """Строки страницы над таблицей: там пишут объект и редакцию."""
    top = min((t.bbox[1] for t in tables), default=page.height)
    if top < 2:
        return []
    return (page.crop((0, 0, page.width, top)).extract_text() or "").splitlines()


def _rows_outside(page, tables) -> bool:
    """Позиции, нарисованные вне линий таблицы, не должны пропасть молча."""
    boxes = [t.bbox for t in tables]

    def outside(obj):
        if obj.get("object_type") != "char":
            return False
        x, y = (obj["x0"] + obj["x1"]) / 2, (obj["top"] + obj["bottom"]) / 2
        return not any(b[0] - 1 <= x <= b[2] + 1 and b[1] - 1 <= y <= b[3] + 1 for b in boxes)

    return any(_LOOSE_ROW.search(line) for line in (page.filter(outside).extract_text() or "").splitlines())


def _row(document, page_number, page, bbox, index, row, columns, heading=None) -> None:
    heading = heading if heading is not None else {"text": ""}
    def get(key):
        number = columns.get(key)
        return _clean(row[number]) if number is not None and number < len(row) else ""

    pos, name, unit_raw, qty_text = get("pos"), get("name"), get("unit"), get("qty")
    if not any(_clean(v) for v in row) or _header(row):
        return
    numbers = " ".join(_clean(v) for v in row).split()
    if name.isdigit() and unit_raw.isdigit() or (len(numbers) >= 5 and all(n.isdigit() for n in numbers)
                                                 and [int(n) for n in numbers] == list(range(1, len(numbers) + 1))):
        return  # строка с номерами граф
    if (soft(name).startswith(SUBTOTAL) or soft(pos).startswith(SUBTOTAL)) and not get("mark") and not get("article"):
        return  # справочный итог, а не позиция
    if not unit_raw and not qty_text:
        previous = document.items[-1] if document.items and document.items[-1].ref["page"] == page_number else None
        if previous and not pos and name and (name[0].islower() or name[0].isdigit() or name[0] in "(,"):
            # перенос длинного наименования на следующую строку таблицы
            previous.name = f"{previous.name} {name}"
            previous.mark = " ".join(filter(None, [previous.mark, get("mark")]))
            return
        numbered = re.fullmatch(r"\d+(\.\d+)*\.?", pos) and any(c.isdigit() for c in name)
        if name and not get("mark") and not get("article") and not numbered:
            heading["text"] = name
            return  # подзаголовок раздела
        if not name:
            if previous:
                previous.mark = " ".join(filter(None, [previous.mark, get("mark")]))
            return
    unit, factor, known = parse_unit(unit_raw)
    quantity = dec(qty_text) if qty_text else None
    item = Item(
        uid=f"S{page_number}-{index}-{len(document.items)}", doc="spec", pos=pos, name=name, mark=get("mark"),
        article=get("article"), maker=get("maker"), unit_raw=unit_raw, unit=unit, factor=factor,
        qty_raw=quantity, note=get("note"), section=heading["text"],
        ref={"page": page_number, "bbox": [round(v, 1) for v in bbox],
             "size": [round(page.width, 1), round(page.height, 1)]},
    )
    if columns.get("qty_unclear"):
        item.qty_raw = None
        item.issues.append(f"На странице {page_number} несколько столбцов количества ("
                           + ", ".join(f"«{t}»" for t in columns["qty_unclear"])
                           + "): какой из них считать объёмом, программа не знает.")
    if not name:
        item.issues.append(f"Не прочитано наименование на странице {page_number}.")
    if quantity is None and not columns.get("qty_unclear"):
        item.issues.append(f"Не прочитано количество на странице {page_number}"
                           + (f": в ячейке «{qty_text}»." if qty_text else ": ячейка пустая или в ней картинка."))
    if not known:
        item.issues.append(f"Незнакомая единица измерения в спецификации: «{unit_raw or 'пусто'}».")
    if re.fullmatch(r"[1-9]\d{0,2}\.\d{3}", qty_text):
        item.qty_raw = None
        item.issues.append(f"Количество «{qty_text}» на странице {page_number} читается двояко: точка может "
                           "отделять и дробную часть, и тысячи.")
    sizes = pack_size(f"{name}. {item.note}")
    if len(sizes) == 1:
        item.pack = dec(sizes.pop())
    document.items.append(item)
