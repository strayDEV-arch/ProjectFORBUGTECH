"""Чтение эталонной сметы: локальный сметный расчёт или простая таблица.

В локальном расчёте материалы и оборудование идут позициями без разбивки на
ресурсы. Позиции с разбивкой (ОТ, ЭМ, труд в чел.-ч) — это работы: они не
сверяются, а материалы внутри них запоминаются и сверяются, только если
спецификация называет их по марке (см. engine.prepare).

Правило без тихих пропусков: строка с наименованием, единицей и количеством
либо становится позицией, либо запоминается как ресурс работы.
"""
from __future__ import annotations

import re
from pathlib import Path

from openpyxl.utils import get_column_letter

from .eom import pack_size
from .model import Document, Item, ReadError
from .normalize import dec, fmt, parse_formula, parse_unit, quantity_column, read_meta, soft

POSITION = re.compile(r"^\s*(\d+)\s*[.)]?\s*([ОоOo])?\s*$")
SUBPOSITION = re.compile(r"^\s*\d+(\.\d+)+\.?\s*$")
WORK_MARKERS = ("итого прямые затраты", "фот", "от(зт)", "эм", "отм(зтм)")
WORK_CODE = re.compile(r"^\s*(гэсн|фер|тер)(м|мр|п|р)?(?![а-яa-z])")
TOTALS = ("итог", "всего", "в том числе", "справочно")


def load_grid(path: str, hidden: set | None = None) -> list[tuple[str, list[list]]]:
    """Листы книги как списки строк. Поддерживаются .xlsx/.xlsm и старый .xls.

    В hidden складываются названия скрытых листов."""
    hidden = set() if hidden is None else hidden
    suffix = Path(path).suffix.lower()
    try:
        if suffix == ".xls":
            import xlrd

            book = xlrd.open_workbook(path)
            hidden.update(s.name for s in book.sheets() if s.visibility)
            return [(s.name, [[v if v != "" else None for v in s.row_values(r)] for r in range(s.nrows)])
                    for s in book.sheets()]
        if suffix not in (".xlsx", ".xlsm"):
            raise ReadError("Смета должна быть файлом Excel: .xlsx, .xlsm или .xls.")
        import openpyxl

        book = openpyxl.load_workbook(path, data_only=True, read_only=True)
        try:
            hidden.update(s.title for s in book.worksheets if s.sheet_state != "visible")
            out = []
            for s in book.worksheets:
                rows_list: list[list] = []
                empty_streak = 0
                for row in s.iter_rows(values_only=True):
                    vals = list(row)
                    if any(v is not None and str(v).strip() != "" for v in vals):
                        rows_list.append(vals)
                        empty_streak = 0
                    else:
                        rows_list.append(vals)
                        empty_streak += 1
                        if empty_streak >= 500:
                            # Отсекаем хвост из сотен тысяч пустых отформатированных строк
                            del rows_list[-empty_streak:]
                            break
                if empty_streak:
                    del rows_list[-empty_streak:]
                out.append((s.title, rows_list))
            return out
        finally:
            book.close()
    except ReadError:
        raise
    except FileNotFoundError:
        raise ReadError(f"Файл сметы не найден: {path}")
    except PermissionError:
        raise ReadError("Нет доступа к файлу сметы. Закройте его в Excel и повторите.")
    except Exception as error:  # повреждённый или зашифрованный файл
        raise ReadError(f"Не удалось открыть смету. Файл повреждён или защищён паролем. ({type(error).__name__})")


def _text(value) -> str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)                      # старый .xls отдаёт номера позиций как 5.0
    return "" if value is None else str(value).strip()


def find_columns(rows: list[list]) -> dict | None:
    """Ищет строку заголовков и номера нужных столбцов."""
    for index, row in enumerate(rows[:150]):
        cells = [soft(_text(v)) for v in row]
        columns: dict = {}
        quantities: dict = {}
        for number, cell in enumerate(cells):
            if not cell:
                continue
            if "наименование" in cell and "name" not in columns:
                columns["name"] = number
            elif ("п/п" in cell or cell in ("поз", "поз.", "№")) and "pos" not in columns:
                columns["pos"] = number
            elif cell.startswith("обоснование") or cell.startswith("шифр"):
                columns["code"] = number
            elif cell.startswith(("единица", "ед.", "ед ")) or cell == "ед":
                columns.setdefault("unit", number)
            elif cell.startswith(("количество", "кол-во", "кол.")) or cell == "кол" \
                    or cell.startswith(("всего кол", "общее кол", "итого кол")):
                quantities[number] = cell
        if quantities:
            columns["qty"], doubtful = quantity_column(quantities)
            if doubtful:
                columns["qty_unclear"] = doubtful
        if {"name", "unit", "qty"} <= set(columns):
            columns["header"] = index
            # В локальном расчёте «Количество» разделено на подстолбцы: нужен «всего с учётом коэффициентов»
            for below in rows[index + 1:index + 5]:
                for number, value in enumerate(below):
                    if columns["qty"] <= number <= columns["qty"] + 6 and "всего с" in soft(_text(value)):
                        before = [soft(_text(v)) for v in below[:number]]
                        if number - 2 >= columns["qty"] and "коэф" in before[number - 1]:
                            columns["coef"], columns["per_unit"] = number - 1, number - 2
                        columns["qty"] = number
                        columns.pop("qty_unclear", None)
                        return columns
            _under_header(rows[index + 1:index + 3], columns)
            return columns
    return None


def _under_header(below: list, columns: dict) -> None:
    """«Количество» с подстолбцами «на этаж», «всего»: объём берётся из подстолбца «всего»."""
    start = columns["qty"]
    for row in below:
        if any(soft(_text(v)).startswith("раздел") for v in row) or _text(_cell(row, columns, "unit")):
            return
        subs = {}
        for number in range(start, min(start + 6, len(row))):
            if number != start and number in columns.values():
                break
            text = soft(_text(row[number]))
            if text and dec(row[number]) is None:
                subs[number] = text
        if len(subs) > 1:
            columns["qty"], doubtful = quantity_column(subs)
            if doubtful:
                columns["qty_unclear"] = doubtful
            return


def _cell(row: list, columns: dict, key: str):
    number = columns.get(key)
    return None if number is None or number >= len(row) else row[number]


def _label(row: list, columns: dict) -> str:
    return soft(_text(_cell(row, columns, "name")))


def _unit_kind(unit_raw: str) -> str:
    """"physical" — материал можно посчитать; "service" — труд, машины, деньги, проценты; "" — нет единицы."""
    text = soft(unit_raw).replace(" ", "")
    if not text:
        return ""
    if re.search(r"чел|маш|руб|%|квт-?ч|смен|^ч$|^час", text):
        return "service"
    if parse_unit(unit_raw)[2]:
        return "physical"
    return "unknown"


def _is_formula(row: list, columns: dict) -> bool:
    return _label(row, columns).startswith(("объем=", "объем ="))


def _is_material_row(row: list, columns: dict) -> bool:
    """Строка без номера, которая сама по себе похожа на материал: название, единица и количество."""
    label = _label(row, columns)
    if not label or _is_formula(row, columns) or label.startswith(TOTALS) or label.replace(" ", "") in WORK_MARKERS:
        return False
    kind = _unit_kind(_text(_cell(row, columns, "unit")))
    quantity, code = dec(_cell(row, columns, "qty")), _text(_cell(row, columns, "code"))
    if kind == "physical":
        return quantity is not None or bool(code)
    return kind == "unknown" and quantity is not None and bool(code)


def _blocks(rows: list[list], columns: dict):
    """Делит лист на позиции. Отдаёт (раздел, [(номер строки Excel, строка), ...], есть ли номер)."""
    section, block = "", None
    for index in range(columns["header"] + 1, len(rows)):
        row = rows[index]
        pos, name = _text(_cell(row, columns, "pos")), _text(_cell(row, columns, "name"))
        first = _text(row[0]) if row else ""
        if soft(first).startswith("раздел") or soft(name).startswith("раздел "):
            if block:
                yield block
            section, block = first if soft(first).startswith("раздел") else name, None
        elif POSITION.match(pos):
            if pos == "1" and name == "3":  # строка с номерами граф
                continue
            if block:
                yield block
            block = (section, [(index + 1, row)], True)
        elif soft(first).startswith(("итоги", "итого по", "материалы, не учтенные")) \
                or soft(name).startswith(("итоги", "итого", "всего по смете", "всего по разделу")):
            if block:
                yield block
            block = None
        elif soft(name).startswith("всего по позиции"):
            if block:
                yield block
            block = None
        elif block:
            block[1].append((index + 1, row))
        elif _is_material_row(row, columns):
            block = (section, [(index + 1, row)], False)    # позиция без номера не должна пропасть
    if block:
        yield block


def _is_work(block_rows, columns) -> bool:
    code = soft(_text(_cell(block_rows[0][1], columns, "code")))
    if WORK_CODE.match(code):
        return True
    for _, row in block_rows[1:]:
        if _label(row, columns).replace(" ", "") in [m.replace(" ", "") for m in WORK_MARKERS]:
            return True
        if re.search(r"чел|маш", soft(_text(_cell(row, columns, "unit")))):     # труд и машины — это работа
            return True
    return False


def _is_submaterial(row: list, columns: dict) -> bool:
    """Подпункт с физической единицей и количеством. Начисления в процентах — не материал."""
    return bool(SUBPOSITION.match(_text(_cell(row, columns, "pos")))
                and _unit_kind(_text(_cell(row, columns, "unit"))) == "physical"
                and dec(_cell(row, columns, "qty")) is not None)


def _split_materials(block_rows: list, columns: dict) -> list:
    """Позиция материала и всё, что под ней: строки без номера с количеством — отдельные позиции."""
    parts = [[block_rows[0]]]
    for number, row in block_rows[1:]:
        if _is_submaterial(row, columns) or _is_material_row(row, columns):
            parts.append([(number, row)])
        else:
            parts[-1].append((number, row))
    return parts


READ_LABELS = (("pos", "Номер позиции"), ("code", "Обоснование"), ("name", "Наименование"),
               ("unit", "Единица измерения"), ("qty", "Количество"))


def _head_text(rows: list, columns: dict, key: str) -> str:
    """Подпись столбца в шапке таблицы: ищется в строке заголовков и в нескольких строках под ней."""
    for row in rows[columns["header"]:columns["header"] + 5]:
        if columns[key] < len(row) and _text(row[columns[key]]):
            return " ".join(_text(row[columns[key]]).split())[:60]
    return ""


def _reading(sheet: str, rows: list, columns: dict) -> dict:
    return {"sheet": sheet, "row": columns["header"] + 1,
            "columns": [[label, _head_text(rows, columns, key), get_column_letter(columns[key] + 1)]
                        for key, label in READ_LABELS if key in columns],
            "unclear": list(columns.get("qty_unclear") or [])}


def read_estimate(path: str) -> Document:
    document = Document(kind="est", path=str(path))
    found = False
    works = numbered = 0
    readings: list = []
    header_lines, skipped = [], []
    hidden: set = set()
    sheets = load_grid(path, hidden)
    shown = any(find_columns(rows) for sheet, rows in sheets if sheet not in hidden)
    for sheet, rows in sheets:
        columns = find_columns(rows)
        if columns and sheet in hidden and shown:
            # старый вариант на скрытом листе удвоил бы объёмы, а молча пропустить его тоже нельзя
            document.problems.append({"sheet": sheet, "text": f"Скрытый лист сметы «{sheet}» тоже содержит таблицу "
                                      "позиций. Он не сверялся: проверьте, не нужны ли его строки."})
            continue
        if not columns:
            if any(_text(v) for row in rows for v in row):
                skipped.append(sheet)
            continue
        found = True
        readings.append(_reading(sheet, rows, columns))
        for row in rows[:columns["header"]]:
            texts = [_text(v) for v in row if _text(v)]
            header_lines.append(" ".join(texts))
            if texts and soft(texts[0]) == "основание" and len(texts) > 1:
                document.title = document.title or texts[1]
        before_items, before_resources = len(document.items), len(document.resources)
        work_header_rows: set[int] = set()
        for section, block_rows, has_number in _blocks(rows, columns):
            numbered += has_number
            if _is_work(block_rows, columns):
                works += 1
                if block_rows:
                    work_header_rows.add(block_rows[0][0])
                for i, (number, sub) in enumerate(block_rows[1:], 1):
                    if _is_submaterial(sub, columns):     # материал, записанный подпунктом («5.1»)
                        document.items.append(_material(sheet, section, _with_formula(block_rows, i, columns), columns))
                    elif _is_material_row(sub, columns):
                        document.resources.append(_resource(sheet, section, _with_formula(block_rows, i, columns), columns))
            else:
                for part in _split_materials(block_rows, columns):
                    document.items.append(_material(sheet, section, part, columns))
        positions = {item.ref["row"] for item in document.items[before_items:]}
        positions.update(resource["row"] for resource in document.resources[before_resources:])
        positions.update(work_header_rows)
        readings[-1]["unchecked_rows"] = [
            number for number, row in enumerate(rows, 1)
            if number > columns["header"] + 1
            and number not in positions
            and _is_material_row(row, columns)
            and not all(str(v).strip().isdigit() for v in row if v is not None and str(v).strip())
        ]
    if not found:
        raise ReadError("В смете не найдена таблица со столбцами «Наименование», «Единица измерения» и «Количество».")
    if not document.items and not any(r.get("item") for r in document.resources):
        raise ReadError("В смете не найдено ни одной позиции материалов или оборудования.")
    document.stats = {"numbered": numbered, "works": works, "materials": len(document.items),
                      "skipped_sheets": skipped, "reading": readings}
    document.meta = read_meta(header_lines)
    return document


def _with_formula(block_rows: list, index: int, columns: dict) -> list:
    own = [block_rows[index]]
    for number, row in block_rows[index + 1:index + 3]:
        if _is_formula(row, columns):
            own.append((number, row))
            break
        if _text(_cell(row, columns, "pos")) or _is_material_row(row, columns):
            break
    return own


def _resource(sheet, section, block_rows, columns) -> dict:
    """Материал внутри расценки: хранится целиком, чтобы при совпадении марки стать позицией сверки."""
    item = _material(sheet, section, block_rows, columns)
    item.uid = f"R{sheet}!{block_rows[0][0]}"
    item.pos = item.pos or "ресурс"
    item.flags = [f for f in item.flags if f["code"] != "unnumbered"]
    item.flags.append({"level": "info", "code": "resource_item",
                       "text": f"Материал взят из ресурсов внутри расценки на работу: смета, строка {block_rows[0][0]}."})
    return {"sheet": sheet, "row": block_rows[0][0], "name": item.name, "item": item.to_json()}


# Под шифром расценки пишут, откуда взята цена: это не марка изделия
_PRICE_SOURCE = re.compile(r"(?:сплит-форма|прайс-лист|прайс лист|коммерческое предложение).*$|\S*\.(?:xlsx?|pdf|docx?)\b"
                           r"|(?<![а-яa-z])ка\s*п\.?\s*\d+(?:\.\d+)*", re.I)


def _material(sheet, section, block_rows, columns) -> Item:
    excel_row, row = block_rows[0]
    pos_text = _text(_cell(row, columns, "pos"))
    match = POSITION.match(pos_text)
    code_lines = [line.strip() for line in _text(_cell(row, columns, "code")).splitlines() if line.strip()]
    name = " ".join(_text(_cell(row, columns, "name")).split())
    unit_raw = _text(_cell(row, columns, "unit"))
    unit, factor, known = parse_unit(unit_raw)
    quantity = dec(_cell(row, columns, "qty"))
    item = Item(
        uid=f"E{sheet}!{excel_row}", doc="est", pos=match.group(1) if match else pos_text, name=name,
        mark=" ".join(_PRICE_SOURCE.sub(" ", " ".join(code_lines[1:])).split()),
        article=code_lines[0] if code_lines else "",
        unit_raw=unit_raw, unit=unit, factor=factor, qty_raw=quantity, section=section,
        ref={"sheet": sheet, "row": excel_row, "equipment": bool(match and match.group(2))},
    )
    if not pos_text:
        item.flags.append({"level": "info", "code": "unnumbered",
                           "text": f"В смете у строки {excel_row} нет номера позиции."})
    if columns.get("qty_unclear"):
        item.qty_raw = None
        item.issues.append("В смете несколько столбцов количества (" + ", ".join(f"«{t}»" for t in columns["qty_unclear"])
                           + "): какой из них считать объёмом, программа не знает.")
    elif quantity is None:
        item.issues.append("Не прочитано количество в смете.")
    if not known:
        item.issues.append(f"Незнакомая единица измерения в смете: «{unit_raw or 'пусто'}».")
    notes, formula = [], None
    for _, sub in block_rows[1:]:
        label = " ".join(_text(_cell(sub, columns, "name")).split())
        if _is_formula(sub, columns):
            formula = formula or label
        elif label and not _text(_cell(sub, columns, "unit")) and not label.startswith("(") \
                and not soft(label).startswith(TOTALS) and soft(label).replace(" ", "") not in WORK_MARKERS:
            notes.append(label)
    item.note = " ".join(notes)
    per_unit, coefficient = dec(_cell(row, columns, "per_unit")), dec(_cell(row, columns, "coef"))
    if formula:
        _apply_formula(item, formula, quantity, per_unit, coefficient)
    if item.reserve_base is None and per_unit is not None and coefficient not in (None, dec(1)):
        item.plain_raw = per_unit
    sizes = pack_size(f"{name}. {item.note}")
    if len(sizes) == 1:
        item.pack = dec(sizes.pop())
    elif sizes:
        item.flags.append({"level": "check", "code": "pack",
                           "text": "В смете названо несколько разных количеств штук в упаковке."})
    said = soft(f"{name}. {item.note}")
    if item.reserve_base is None and item.plain_raw is None and re.search(r"(?<!без )(?<![а-я])запас(?!н)", said):
        item.reserve_unknown = item.note or name
    return item


def _apply_formula(item: Item, formula: str, quantity, per_unit, coefficient) -> None:
    item.formula = formula
    factor = item.factor
    parsed = parse_formula(formula, factor)
    if parsed is None:
        item.flags.append({"level": "info", "code": "formula",
                           "text": f"Формулу объёма «{formula}» программа не разобрала, взято количество из графы."})
        return
    if quantity is None:
        return

    def same(a, b):
        return b is not None and abs(a - b) <= dec("0.000001")

    result, scale = parsed["result"], None
    if same(result, quantity):                       # формула записана в тех же единицах, что и графа
        scale = dec(1) if parsed["divided"] or factor == 1 else factor
    elif factor != 1 and not parsed["divided"] and same(result, quantity * factor):
        scale = dec(1)                               # единица «100 м», а формула — в метрах
    elif coefficient not in (None, dec(1)) and parsed["k"] is None and per_unit is not None \
            and (same(result, per_unit) or same(result, per_unit * factor)):
        item.plain_raw = per_unit                    # формула описывает объём до коэффициента из графы
        return
    if scale is None:
        item.issues.append(f"В смете формула «{formula}» даёт {fmt(result)}, а в графе количества {fmt(quantity)}.")
        return
    item.parts = [dec(part * scale) for part in parsed["parts"]]
    if parsed["base"] is not None:
        item.reserve_base, item.reserve_k = dec(parsed["base"] * scale), parsed["k"]
