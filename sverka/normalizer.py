"""Детерминированный нормализатор документов v3 (100% строк и страниц в Python, 0 токенов).

Разбирает любые загруженные файлы (.xlsx, .xls, .pdf, .docx) от первой до последней строки,
классифицирует каждую строку и таблицу (рабочие позиции, работы, ресурсы, разделы, итоги,
штампы ГОСТ, экспликации помещений, схемы и сканы) и формирует честный Паспорт чтения.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from .docstore import DocRecord, DocStore, TableData, norm_ws
from .excel_reader import read_estimate
from .pdf_reader import read_spec

_STAMP_MARKERS = (
    "изм.", "кол.уч", "кол. уч", "№ док", "№док", "подп.", "инв. №", "инв.№",
    "взам. инв", "стадия", "масштаб", "гип", "разраб.", "пров.", "н.контр", "утв.",
)

_ROOM_MARKERS = (
    "площадь, м", "площ", "м²", "кат. помещ", "категория помещ", "наименование помещ",
    "экспликация помещ",
)

_META_ROW_PREFIXES = (
    "итого", "всего", "в том числе", "справочно", "накладные расходы", "сметная прибыль",
    "фот", "всего фот", "от(зт)", "отм(этм)", "эм", "мр", "затраты труда",
    "средний разряд", "ндс", "сметная стоимость", "строительные работы", "монтажные работы",
    "оборудование", "прочие затраты", "материалы, не учтенные", "материальные ресурсы",
    "утверждаю", "согласовано", "локальный сметный", "объектный сметный", "основание:",
    "составлен", "в текущих ценах", "директор", "заказчик", "подрядчик",
)

_WORK_CODE_RE = re.compile(
    r"^(?:гэсн|фер|тер|тсн|фснб)(?:м|р|п|мр)?\s*[-0-9]", re.IGNORECASE
)
_MAT_CODE_RE = re.compile(
    r"^(?:фсбц|фссц|тссц|тц_|пр/|прайс|кп\b)", re.IGNORECASE
)
_UNIT_CLEAN_RE = re.compile(r"\s+")


@dataclass
class NormItem:
    uid: str
    file_id: str
    file_name: str
    location: str
    row_num: int | None
    page_num: int | None
    role: str  # "position" | "work_row" | "subresource"
    section: str
    pos: str
    code: str
    name: str
    mark: str
    unit: str
    base_unit: str
    qty: Decimal | None
    base_qty: Decimal | None
    price: Decimal | None = None
    total: Decimal | None = None
    extra_qtys: dict[str, Decimal] = field(default_factory=dict)
    quote: str = ""


@dataclass
class ReadingPassport:
    file_id: str
    name: str
    kind: str
    total_rows: int = 0
    accounted_rows: int = 0
    positions_count: int = 0
    works_count: int = 0
    resources_count: int = 0
    sections_count: int = 0
    meta_or_totals_count: int = 0
    aux_tables_count: int = 0
    unparsed_tables: list[str] = field(default_factory=list)
    pages_total: int = 0
    text_pages: list[int] = field(default_factory=list)
    graphic_only_pages: list[int] = field(default_factory=list)
    illustrated_pages: list[int] = field(default_factory=list)
    scan_unreadable_pages: list[int] = field(default_factory=list)
    is_lsr_estimate: bool = False
    is_gost_spec: bool = False
    human_note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "file_id": self.file_id,
            "name": self.name,
            "kind": self.kind,
            "total_rows": self.total_rows,
            "accounted_rows": self.accounted_rows,
            "positions_count": self.positions_count,
            "works_count": self.works_count,
            "resources_count": self.resources_count,
            "sections_count": self.sections_count,
            "meta_or_totals_count": self.meta_or_totals_count,
            "aux_tables_count": self.aux_tables_count,
            "unparsed_tables": list(self.unparsed_tables),
            "pages_total": self.pages_total,
            "text_pages": list(self.text_pages),
            "graphic_only_pages": list(self.graphic_only_pages),
            "illustrated_pages": list(self.illustrated_pages),
            "scan_unreadable_pages": list(self.scan_unreadable_pages),
            "is_lsr_estimate": self.is_lsr_estimate,
            "is_gost_spec": self.is_gost_spec,
            "human_note": self.human_note,
        }


@dataclass
class NormalizedDoc:
    file_id: str
    name: str
    kind: str
    path: str
    items: list[NormItem] = field(default_factory=list)
    text_chunks: list[dict[str, Any]] = field(default_factory=list)
    passport: ReadingPassport = field(default_factory=lambda: ReadingPassport("", "", ""))


def parse_decimal(val: Any) -> Decimal | None:
    """Точное извлечение числа или формулы вида 'Объем=500*1,02' в Decimal."""
    if val is None:
        return None
    if isinstance(val, Decimal):
        return val
    if isinstance(val, (int, float)):
        try:
            return Decimal(str(val))
        except InvalidOperation:
            return None
    s = str(val).strip().replace("\u00a0", " ").replace(",", ".")
    if not s:
        return None
    m_mul = re.search(r"(\d+(?:\.\d+)?)\s*[*×xх]\s*(\d+(?:\.\d+)?)", s)
    if "=" in s and m_mul:
        try:
            return (Decimal(m_mul.group(1)) * Decimal(m_mul.group(2))).normalize()
        except InvalidOperation:
            pass
    cleaned = re.sub(r"(?<=\d)\s+(?=\d)", "", s)
    m = re.search(r"[+-]?\d+(?:\.\d+)?", cleaned)
    if not m:
        return None
    try:
        return Decimal(m.group(0))
    except InvalidOperation:
        return None


def normalize_unit_qty(qty: Decimal | None, unit: str) -> tuple[Decimal | None, str]:
    """Приводит количество и единицу измерения к базовой единице без потери точности."""
    u = _UNIT_CLEAN_RE.sub(" ", (unit or "")).strip().lower().replace("ё", "е")
    if not u:
        return qty, ""
    mult = Decimal("1")
    base = u
    if re.search(r"1000\s*м\b|\bкм\b", u):
        mult, base = Decimal("1000"), "м"
    elif re.search(r"100\s*м\b", u):
        mult, base = Decimal("100"), "м"
    elif re.search(r"10\s*м\b", u):
        mult, base = Decimal("10"), "м"
    elif re.search(r"1000\s*шт", u):
        mult, base = Decimal("1000"), "шт"
    elif re.search(r"100\s*шт", u):
        mult, base = Decimal("100"), "шт"
    elif re.search(r"10\s*шт", u):
        mult, base = Decimal("10"), "шт"
    elif re.search(r"1000\s*м2|1000\s*м²", u):
        mult, base = Decimal("1000"), "м2"
    elif re.search(r"100\s*м2|100\s*м²", u):
        mult, base = Decimal("100"), "м2"
    elif re.search(r"10\s*м2|10\s*м²", u):
        mult, base = Decimal("10"), "м2"
    elif re.search(r"100\s*м3|100\s*м³", u):
        mult, base = Decimal("100"), "м3"
    elif re.fullmatch(r"т|т\.|тонн\w*", u):
        mult, base = Decimal("1000"), "кг"
    elif re.search(r"\bм2\b|м²|кв\.?\s*м", u):
        base = "м2"
    elif re.search(r"\bм3\b|м³|куб\.?\s*м", u):
        base = "м3"
    elif re.search(r"\bшт", u):
        base = "шт"
    elif re.search(r"компл|к-т", u):
        base = "компл"
    elif re.fullmatch(r"м|м\.|п\.?м\.?|пог\.?\s*м\.?", u):
        base = "м"
    elif re.search(r"\bкг\b", u):
        base = "кг"
    elif re.search(r"маш\.?-?ч|чел\.?-?ч", u):
        base = "маш-ч" if "маш" in u else "чел-ч"
    if qty is None:
        return None, base
    return (qty * mult), base


def classify_pdf_or_docx_table(tbl: TableData) -> str:
    """Отличает рабочие таблицы с позициями от штампов ГОСТ и экспликаций помещений."""
    source_text = " ".join(" ".join(r["cells"]) for r in tbl.rows[:8]).lower().replace("ё", "е")
    sample_text = " ".join(tbl.headers).lower().replace("ё", "е") + " " + source_text
    stamp_hits = sum(1 for m in _STAMP_MARKERS if m in sample_text)
    if stamp_hits >= 2:
        return "gost_stamp"
    # Склеенные переносами заголовки экспликации помещений ("Площ адь, м²", "К пом ат.")
    compact = re.sub(r"\s+", "", source_text)
    if ("м²" in source_text or "площ" in source_text) and (
        "помещ" in source_text or "пом" in source_text or "кат." in source_text or "экспликац" in compact
    ):
        # Проверим, что это не строительная таблица работ в м2 с колонкой количества/единицы
        has_work_cols = any(k in source_text for k in ("обоснован", "шифр", "кол-во", "количеств", "ед. изм", "единица"))
        if not has_work_cols:
            return "room_explication"
    if len(tbl.rows) <= 2 and not any(
        k in sample_text for k in ("наименован", "позиц", "кол", "ед", "цена", "марка")
    ):
        return "auxiliary"
    return "data_table"


def is_column_numbers_row(cells: list[str]) -> bool:
    """Распознаёт служебную строку нумерации граф под шапкой: 1 | 2 | 3 | 4 | 5..."""
    non_empty = [c.strip() for c in cells if c.strip()]
    if len(non_empty) < 3:
        return False
    if not all(re.fullmatch(r"\d{1,2}", c) for c in non_empty):
        return False
    nums = [int(c) for c in non_empty]
    return nums == list(range(1, len(nums) + 1)) or nums[:3] == [1, 2, 3]


def _map_columns(headers: list[str]) -> dict[str, Any]:
    """Определяет индексы смысловых колонок в произвольной строительной таблице."""
    col_map: dict[str, Any] = {
        "pos": None,
        "code": None,
        "name": None,
        "mark": None,
        "unit": None,
        "qty": None,
        "fact_qty": None,
        "multi_qtys": [],  # [(col_idx, header_name)] для 'Закрытие 1', 'Закрытие 2'...
        "price": None,
        "total": None,
        "note": None,
    }
    for idx, raw_h in enumerate(headers):
        h = norm_ws(raw_h).lower().replace("ё", "е")
        if not h:
            continue
        if col_map["pos"] is None and (
            h in ("№", "№ п/п", "n", "n п/п", "п/п", "поз", "поз.", "позиция")
            or h.startswith(("№ п", "поз.", "номер по поряд", "№ по поряд"))
        ):
            col_map["pos"] = idx
        elif col_map["code"] is None and any(
            k in h for k in ("обоснован", "шифр", "код ресурс", "код оборуд", "артикул")
        ):
            col_map["code"] = idx
        elif col_map["mark"] is None and (
            any(k in h for k in ("тип, марка", "марка, тип", "обозначен"))
            or ("наименован" not in h and any(k in h for k in ("марка", "характеристик")))
        ):
            col_map["mark"] = idx
        elif col_map["name"] is None and any(
            k in h for k in ("наименован", "виды работ", "описание", "товар", "материал")
        ):
            col_map["name"] = idx
        elif col_map["unit"] is None and any(
            k in h for k in ("ед. изм", "ед.изм", "единиц", "ед.")
        ):
            col_map["unit"] = idx
        elif any(k in h for k in ("по факту", "факт")):
            col_map["fact_qty"] = idx
        elif "разниц" in h or "отклонен" in h:
            continue
        elif re.search(r"закрыти\w*\s*\d+|этап\s*\d+", h):
            col_map["multi_qtys"].append((idx, norm_ws(raw_h)))
        elif col_map["qty"] is None and any(
            k in h for k in ("количеств", "кол-во", "кол.", "объем", "объём", "всего по смет")
        ):
            col_map["qty"] = idx
        elif col_map["price"] is None and ("цена" in h or "стоимость ед" in h or "расценк" in h):
            col_map["price"] = idx
        elif col_map["total"] is None and any(
            k in h for k in ("стоимость всего", "сумма", "всего, руб", "всего стоим", "итого стоим")
        ):
            col_map["total"] = idx
        elif col_map["note"] is None and "примеч" in h:
            col_map["note"] = idx

    # Fallback для простых таблиц без распознанной колонки 'name'
    if col_map["name"] is None and len(headers) >= 2:
        for idx in range(len(headers)):
            if idx not in (col_map["pos"], col_map["code"], col_map["unit"], col_map["qty"]):
                col_map["name"] = idx
                break
    return col_map


def _get_cell(cells: list[str], idx: int | None) -> str:
    if idx is None or idx < 0 or idx >= len(cells):
        return ""
    return cells[idx].strip()


def _best_quote_from_cells(name: str, mark: str, code: str, cells: list[str]) -> str:
    for candidate in (mark, name, code):
        c = candidate.strip()
        if len(c) >= 4:
            return c[:120]
    non_empty = [c.strip() for c in cells if len(c.strip()) >= 3]
    return (non_empty[0] if non_empty else " ".join(cells).strip())[:120]


def _parse_generic_table(
    doc: DocRecord,
    tbl: TableData,
    passport: ReadingPassport,
    items_out: list[NormItem],
    seq_start: int,
) -> int:
    """Построчно разбирает 100% строк таблицы, классифицируя каждую строку без пропусков."""
    t_kind = classify_pdf_or_docx_table(tbl)
    if t_kind != "data_table":
        passport.aux_tables_count += 1
        passport.meta_or_totals_count += len(tbl.rows)
        passport.accounted_rows += len(tbl.rows)
        return seq_start

    headers = tbl.headers
    header_row = tbl.header_row
    if not headers and tbl.rows:
        headers = tbl.rows[0]["cells"]
        header_row = tbl.rows[0]["row"]
    cmap = _map_columns(headers)
    current_section = ""
    seq = seq_start

    page_m = re.match(r"^page:(\d+)", tbl.location)
    tbl_page = int(page_m.group(1)) if page_m else None

    for r in tbl.rows:
        passport.accounted_rows += 1
        rnum = r["row"]
        cells = r["cells"]
        if header_row is not None and rnum <= header_row:
            passport.meta_or_totals_count += 1
            continue
        if is_column_numbers_row(cells):
            passport.meta_or_totals_count += 1
            continue

        non_empty = [c for c in cells if c.strip()]
        if not non_empty:
            passport.meta_or_totals_count += 1
            continue

        joined_low = " ".join(non_empty).lower().replace("ё", "е").strip()
        name_val = _get_cell(cells, cmap["name"])
        code_val = _get_cell(cells, cmap["code"])
        mark_val = _get_cell(cells, cmap["mark"])
        pos_val = _get_cell(cells, cmap["pos"])
        unit_val = _get_cell(cells, cmap["unit"])

        # Строки разделов (1-2 заполненных ячейки без ед. изм. и количества, либо 'Раздел N')
        if (
            len(non_empty) == 1
            or re.match(r"^(?:раздел|подраздел|этап|щит\b|система\b)\s*", joined_low)
        ) and not unit_val:
            if any(joined_low.startswith(p) for p in _META_ROW_PREFIXES):
                passport.meta_or_totals_count += 1
            else:
                current_section = non_empty[0][:120]
                passport.sections_count += 1
            continue

        name_low = (name_val or joined_low).lower().replace("ё", "е").strip()
        if any(name_low.startswith(p) or joined_low.startswith(p) for p in _META_ROW_PREFIXES):
            passport.meta_or_totals_count += 1
            continue

        # Извлечение количества (обычное, по факту или многоколоночное 'Закрытие 1..N')
        extra_qtys: dict[str, Decimal] = {}
        qty_dec = parse_decimal(_get_cell(cells, cmap["qty"]))
        fact_dec = parse_decimal(_get_cell(cells, cmap["fact_qty"]))
        if fact_dec is not None:
            extra_qtys["Кол. по факту"] = fact_dec
        if qty_dec is not None and cmap["fact_qty"] is not None:
            extra_qtys["Кол. по смете"] = qty_dec

        if cmap["multi_qtys"]:
            total_multi = Decimal("0")
            any_multi = False
            for m_idx, m_label in cmap["multi_qtys"]:
                mv = parse_decimal(_get_cell(cells, m_idx))
                if mv is not None:
                    extra_qtys[m_label] = mv
                    total_multi += mv
                    any_multi = True
            if qty_dec is None and any_multi:
                qty_dec = total_multi

        if qty_dec is None and fact_dec is not None:
            qty_dec = fact_dec

        price_dec = parse_decimal(_get_cell(cells, cmap["price"]))
        total_dec = parse_decimal(_get_cell(cells, cmap["total"]))

        # Если нет ни названия, ни числа/единицы — это служебная/продолжающаяся строка
        effective_name = name_val or (" ".join(non_empty[:3]) if len(non_empty) >= 2 else "")
        if not effective_name or (qty_dec is None and not unit_val and price_dec is None and not mark_val):
            passport.meta_or_totals_count += 1
            continue

        # Классификация роли строки: работа (ГЭСН/ФЕР), подресурс (без номера п/п под работой) или позиция
        role = "position"
        if code_val and _WORK_CODE_RE.match(code_val.strip()):
            role = "work_row"
            passport.works_count += 1
        elif not pos_val and code_val and not _MAT_CODE_RE.match(code_val.strip()) and re.match(r"^\d+-\d+", code_val.strip()):
            role = "subresource"
            passport.resources_count += 1
        else:
            passport.positions_count += 1

        base_qty, base_unit = normalize_unit_qty(qty_dec, unit_val)
        loc = f"{tbl.location}:row:{rnum}" if doc.kind == "excel" else (
            f"page:{tbl_page}" if tbl_page is not None else f"{tbl.location}:row:{rnum}"
        )
        seq += 1
        items_out.append(
            NormItem(
                uid=f"{doc.file_id}:{seq}",
                file_id=doc.file_id,
                file_name=doc.name,
                location=loc,
                row_num=rnum,
                page_num=tbl_page,
                role=role,
                section=current_section,
                pos=pos_val,
                code=code_val,
                name=effective_name,
                mark=mark_val,
                unit=unit_val,
                base_unit=base_unit,
                qty=qty_dec,
                base_qty=base_qty,
                price=price_dec,
                total=total_dec,
                extra_qtys=extra_qtys,
                quote=_best_quote_from_cells(effective_name, mark_val, code_val, cells),
            )
        )
    return seq


def normalize_doc(doc: DocRecord) -> NormalizedDoc:
    """Строит полную детерминированную карту одного документа (100% строк и страниц)."""
    total_table_rows = sum(len(t.rows) for t in doc.tables)
    passport = ReadingPassport(
        file_id=doc.file_id,
        name=doc.name,
        kind=doc.kind,
        total_rows=total_table_rows,
        pages_total=len(doc.pages) if doc.kind == "pdf" else 0,
    )
    ndoc = NormalizedDoc(
        file_id=doc.file_id,
        name=doc.name,
        kind=doc.kind,
        path=doc.path,
        passport=passport,
    )

    # Классификация страниц PDF (различаем: текст/таблицы, текст+иллюстрации, чистая схема, пустой скан)
    if doc.kind == "pdf":
        block_locs = {b.location for b in doc.blocks if b.text.strip()}
        table_pages = set()
        for t in doc.tables:
            m = re.match(r"^page:(\d+)", t.location)
            if m:
                table_pages.add(int(m.group(1)))
        for pnum, pkind in sorted(doc.pages.items()):
            has_text_or_tbl = (f"page:{pnum}" in block_locs) or (pnum in table_pages)
            if pkind == "unreadable" and not has_text_or_tbl:
                passport.scan_unreadable_pages.append(pnum)
            elif pkind == "graphic" and not has_text_or_tbl:
                passport.graphic_only_pages.append(pnum)
            elif pkind == "graphic" and has_text_or_tbl:
                passport.text_pages.append(pnum)
                passport.illustrated_pages.append(pnum)
            else:
                passport.text_pages.append(pnum)

    # Текстовые блоки (для PDF и DOCX)
    for b in doc.blocks:
        if b.text.strip():
            pm = re.match(r"^page:(\d+)$", b.location)
            ndoc.text_chunks.append({
                "file_id": doc.file_id,
                "file_name": doc.name,
                "location": b.location,
                "page": int(pm.group(1)) if pm else None,
                "text": b.text,
            })

    # Проверяем специализированные ридеры ЛСР-сметы (Excel) и ГОСТ-спецификации (PDF)
    if doc.kind == "excel":
        try:
            est = read_estimate(doc.path)
            if est.items and (est.stats or {}).get("works", 0) > 0:
                passport.is_lsr_estimate = True
        except Exception:
            passport.is_lsr_estimate = False
    spec = None
    if doc.kind == "pdf":
        try:
            spec = read_spec(doc.path)
            passport.is_gost_spec = len(spec.items) >= 3
        except Exception:
            passport.is_gost_spec = False

    # Если это ГОСТ-спецификация PDF, используем точный парсер read_spec для позиций + отмечаем aux таблицы
    if spec is not None and passport.is_gost_spec:
        for idx, it in enumerate(spec.items, start=1):
            pnum = int((it.ref or {}).get("page", 1))
            q_dec = parse_decimal(it.qty)
            bq, bu = normalize_unit_qty(q_dec, it.unit or "")
            ndoc.items.append(
                NormItem(
                    uid=f"{doc.file_id}:{idx}",
                    file_id=doc.file_id,
                    file_name=doc.name,
                    location=f"page:{pnum}",
                    row_num=None,
                    page_num=pnum,
                    role="position",
                    section=getattr(it, "section", "") or "",
                    pos=getattr(it, "pos", "") or "",
                    code=getattr(it, "article", "") or getattr(it, "code", "") or "",
                    name=it.name or "",
                    mark=it.mark or "",
                    unit=it.unit or "",
                    base_unit=bu,
                    qty=q_dec,
                    base_qty=bq,
                    quote=(it.mark or it.name or "")[:120],
                )
            )
        passport.positions_count = len(ndoc.items)
        checked = {f"page:{page}:table:{index}" for page, index in
                   spec.stats.get("reading", {}).get("tables_checked", [])}
        for table in doc.tables:
            if classify_pdf_or_docx_table(table) != "data_table":
                passport.aux_tables_count += 1
                passport.meta_or_totals_count += len(table.rows)
            elif table.location not in checked:
                passport.unparsed_tables.append(table.location)
                continue
            passport.accounted_rows += len(table.rows)

    # Универсальный построчный разбор всех таблиц (для всех Excel, DOCX и не-ГОСТ PDF)
    if not ndoc.items:
        seq = 0
        for tbl in doc.tables:
            seq = _parse_generic_table(doc, tbl, passport, ndoc.items, seq)

    # Для ЛСР-сметы обогащаем паспорт точными данными read_estimate
    if doc.kind == "excel" and passport.is_lsr_estimate:
        try:
            est = read_estimate(doc.path)
            st = est.stats or {}
            passport.positions_count = len(est.items)
            passport.works_count = int(st.get("works", passport.works_count))
            passport.resources_count = len(est.resources or [])
            passport.meta_or_totals_count = max(
                0,
                total_table_rows - passport.positions_count - passport.works_count - passport.resources_count - passport.sections_count,
            )
        except Exception:
            pass

    passport.human_note = _format_human_passport(passport, len(ndoc.text_chunks))
    return ndoc


def _format_human_passport(p: ReadingPassport, text_blocks_count: int) -> str:
    if p.kind == "excel":
        parts = [f"разобрано строк: {p.accounted_rows} из {p.total_rows}"]
        details = []
        if p.positions_count:
            details.append(f"позиций: {p.positions_count}")
        if p.works_count:
            details.append(f"работ: {p.works_count}")
        if p.resources_count:
            details.append(f"ресурсов: {p.resources_count}")
        if p.sections_count:
            details.append(f"разделов: {p.sections_count}")
        if p.meta_or_totals_count:
            details.append(f"шапка/итоги: {p.meta_or_totals_count}")
        if details:
            parts.append(", ".join(details))
        return f"{p.name}: " + " — ".join(parts) + "."

    if p.kind == "pdf":
        parts = [f"страниц в файле: {p.pages_total}; текстовых: {len(p.text_pages)}"]
        details = []
        if p.positions_count:
            details.append(f"позиций: {p.positions_count}")
        elif text_blocks_count:
            details.append(f"текстовых стр.: {len(p.text_pages)}")
        if p.aux_tables_count:
            details.append(f"справочных таблиц/штампов ГОСТ: {p.aux_tables_count}")
        if p.illustrated_pages:
            details.append(f"текст извлечён, графика не проверена на стр. {_compact_pages(p.illustrated_pages)}")
        if p.graphic_only_pages:
            details.append(f"графика без текстового слоя не проверена на стр. {_compact_pages(p.graphic_only_pages)}")
        if p.scan_unreadable_pages:
            details.append(f"сканы без текстового слоя на стр. {_compact_pages(p.scan_unreadable_pages)}")
        if p.unparsed_tables:
            details.append("таблицы вне разбора: " + ", ".join(p.unparsed_tables))
        if details:
            parts.append(", ".join(details))
        return f"{p.name}: " + " — ".join(parts) + "."

    return (
        f"{p.name}: извлечено содержимое "
        f"(абзацев: {text_blocks_count}, строк таблиц: {p.total_rows}, позиций: {p.positions_count})."
    )


def _compact_pages(pages: list[int]) -> str:
    if not pages:
        return ""
    nums = sorted(set(pages))
    ranges = []
    s = e = nums[0]
    for n in nums[1:]:
        if n == e + 1:
            e = n
        else:
            ranges.append(f"{s}–{e}" if s != e else str(s))
            s = e = n
    ranges.append(f"{s}–{e}" if s != e else str(s))
    return ", ".join(ranges)


def normalize_workspace(store: DocStore) -> dict[str, NormalizedDoc]:
    """Нормализует все загруженные документы сессии в Python за один проход."""
    return {fid: normalize_doc(doc) for fid, doc in store.docs.items()}
