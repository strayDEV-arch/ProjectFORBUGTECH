"""Универсальный слой чтения и индексации документов (Excel, PDF, DOCX) для v2.0."""
from __future__ import annotations

import re
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pdfplumber

from .excel_reader import load_grid
from .model import ReadError

W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
SUPPORTED_EXTS = (".xlsx", ".xlsm", ".xls", ".pdf", ".docx")


def norm_ws(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()


def _cell_str(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, float) and val.is_integer():
        return str(int(val))
    return norm_ws(str(val))


@dataclass
class TableData:
    table_id: str
    title: str
    location: str  # "sheet:Лист1" | "page:1:table:0" | "table:0"
    headers: list[str]
    rows: list[dict[str, Any]]  # [{"row": int, "cells": list[str]}]
    header_row: int | None = None


_HEADER_HINTS = (
    "наименован", "обоснован", "шифр", "позиц", "п/п", "марка", "тип", "код",
    "ед.", "единиц", "изм", "количеств", "кол-во", "кол.", "цена", "стоимост",
    "всего", "итого", "масса", "примеч", "завод", "объем", "объём", "трудозатр",
)


def _detect_header_row(
    rows: list[dict[str, Any]],
    scan_limit: int = 80,
    *,
    allow_fallback: bool = True,
) -> tuple[list[str], int | None]:
    """Находит реальную строку заголовков таблицы (а не титульную шапку сметы)."""
    best_cells: list[str] = []
    best_row: int | None = None
    best_score = 0
    for r in rows[:scan_limit]:
        cells = r["cells"]
        non_empty = [c for c in cells if c]
        if len(non_empty) < 2:
            continue
        score = 0
        for c in non_empty:
            low = c.lower()
            if len(low) <= 90 and any(h in low for h in _HEADER_HINTS):
                score += 2
        if score > best_score:
            best_score = score
            best_cells = cells
            best_row = r["row"]
    if best_score >= 4:
        return best_cells, best_row
    if allow_fallback:
        for r in rows[:scan_limit]:
            if sum(1 for c in r["cells"] if c) >= 2:
                return r["cells"], r["row"]
    return [], None


@dataclass
class TextBlock:
    location: str  # "page:1" | "para:1"
    text: str


@dataclass
class DocRecord:
    file_id: str
    name: str
    kind: str  # excel | pdf | docx
    path: str
    tables: list[TableData] = field(default_factory=list)
    blocks: list[TextBlock] = field(default_factory=list)
    order: list[tuple[str, str]] = field(default_factory=list)  # [("block"|"table", location)]
    parsed_items: list[dict[str, Any]] | None = None
    pages: dict[int, str] = field(default_factory=dict)


def _extract_structured_items(doc: DocRecord) -> list[dict[str, Any]]:
    """Для смет ЛСР/ГРАНД-Смета (Excel) и ГОСТ-спецификаций (PDF) возвращает готовый список позиций."""
    if doc.parsed_items is not None:
        return doc.parsed_items
    items_out: list[dict[str, Any]] = []
    try:
        if doc.kind == "excel":
            from .excel_reader import read_estimate

            est = read_estimate(doc.path)
            raw_pairs = [("item", it) for it in (est.items or [])]
            res_attr = getattr(est, "resources", None)
            if isinstance(res_attr, list):
                raw_pairs.extend(("resource", it) for it in res_attr if hasattr(it, "name"))
            elif isinstance(res_attr, dict):
                for v in res_attr.values():
                    if isinstance(v, list):
                        raw_pairs.extend(("resource", it) for it in v if hasattr(it, "name"))
            for kind_tag, it in raw_pairs:
                ref = getattr(it, "ref", None) or {}
                sheet = ref.get("sheet", "")
                row = ref.get("row", 1)
                items_out.append({
                    "location": f"sheet:{sheet}:row:{row}" if sheet else f"row:{row}",
                    "row": row,
                    "pos": getattr(it, "pos", "") or "",
                    "code": getattr(it, "code", "") or "",
                    "name": getattr(it, "name", "") or "",
                    "mark": getattr(it, "mark", "") or "",
                    "unit": getattr(it, "unit", "") or "",
                    "qty": str(it.qty) if getattr(it, "qty", None) is not None else "",
                    "formula": getattr(it, "formula", "") or "",
                    "kind": kind_tag,
                })
        elif doc.kind == "pdf":
            from .pdf_reader import read_spec

            spec = read_spec(doc.path)
            for it in spec.items:
                ref = it.ref or {}
                page = ref.get("page", 1)
                items_out.append({
                    "location": f"page:{page}",
                    "page": page,
                    "pos": getattr(it, "pos", "") or "",
                    "code": getattr(it, "code", "") or "",
                    "name": it.name or "",
                    "mark": it.mark or "",
                    "unit": it.unit or "",
                    "qty": str(it.qty) if it.qty is not None else "",
                    "kind": "spec_item",
                })
    except Exception:
        items_out = []
    doc.parsed_items = items_out
    return items_out


def _read_excel(path: Path, file_id: str) -> DocRecord:
    doc = DocRecord(file_id=file_id, name=path.name, kind="excel", path=str(path))
    hidden: set[str] = set()
    sheets = load_grid(str(path), hidden=hidden)
    for sheet_name, grid in sheets:
        rows_out: list[dict[str, Any]] = []
        for idx, raw_row in enumerate(grid, start=1):
            cells = [_cell_str(v) for v in raw_row]
            while cells and cells[-1] == "":
                cells.pop()
            if not any(cells):
                continue
            rows_out.append({"row": idx, "cells": cells})
        headers, header_row = _detect_header_row(rows_out)
        loc = f"sheet:{sheet_name}"
        title = f"{sheet_name} (скрытый)" if sheet_name in hidden else sheet_name
        doc.tables.append(
            TableData(
                table_id=f"{file_id}:{sheet_name}",
                title=title,
                location=loc,
                headers=headers,
                rows=rows_out,
                header_row=header_row,
            )
        )
        doc.order.append(("table", loc))
    return doc


def _read_pdf(path: Path, file_id: str) -> DocRecord:
    doc = DocRecord(file_id=file_id, name=path.name, kind="pdf", path=str(path))
    try:
        with pdfplumber.open(str(path)) as pdf:
            prev_pdf_headers: list[str] = []
            for p_idx, page in enumerate(pdf.pages, start=1):
                text = norm_ws(page.extract_text() or "")
                p_loc = f"page:{p_idx}"
                if text:
                    doc.blocks.append(TextBlock(location=p_loc, text=text))
                    doc.order.append(("block", p_loc))
                tables = page.find_tables()
                boxes = [table.bbox for table in tables]

                def outside_table(obj):
                    x = (obj["x0"] + obj["x1"]) / 2
                    y = (obj["top"] + obj["bottom"]) / 2
                    return not any(x0 <= x <= x1 and top <= y <= bottom for x0, top, x1, bottom in boxes)

                has_full_page_scan = any(
                    outside_table(obj)
                    and obj.get("width", 0) >= page.width * 0.72
                    and obj.get("height", 0) >= page.height * 0.72
                    for obj in page.images
                )
                has_large_image = any(
                    outside_table(obj)
                    and (obj.get("width", 0) >= 80 and obj.get("height", 0) >= 80)
                    for obj in page.images
                )
                has_drawing_only = (not tables and len(text) < 40) and (
                    bool(page.images) or sum(outside_table(obj) for obj in page.edges) >= 8
                )
                if not tables and len(text) < 25 and has_full_page_scan:
                    doc.pages[p_idx] = "unreadable"
                elif has_large_image or has_drawing_only:
                    doc.pages[p_idx] = "graphic"
                elif text or tables:
                    doc.pages[p_idx] = "text"
                else:
                    doc.pages[p_idx] = "unreadable"
                for t_idx, table in enumerate(tables):
                    tbl = table.extract()
                    rows_out = []
                    for r_idx, raw_row in enumerate(tbl, start=1):
                        cells = [_cell_str(v) for v in raw_row]
                        if not any(cells):
                            continue
                        rows_out.append({"row": r_idx, "cells": cells})
                    if rows_out:
                        headers, header_row = _detect_header_row(rows_out, allow_fallback=False)
                        if header_row is not None:
                            prev_pdf_headers = headers
                        elif prev_pdf_headers and len(rows_out[0]["cells"]) == len(prev_pdf_headers):
                            # Продолжение таблицы со следующей страницы PDF без повторной шапки: не съедаем 1-ю строку данных!
                            headers = prev_pdf_headers
                            header_row = None
                        else:
                            headers, header_row = _detect_header_row(rows_out, allow_fallback=True)
                        t_loc = f"page:{p_idx}:table:{t_idx}"
                        doc.tables.append(
                            TableData(
                                table_id=f"{file_id}:p{p_idx}t{t_idx}",
                                title=f"Стр. {p_idx}, таблица {t_idx + 1}",
                                location=t_loc,
                                headers=headers,
                                rows=rows_out,
                                header_row=header_row,
                            )
                        )
                        doc.order.append(("table", t_loc))
                try:
                    page.flush_cache()
                except Exception:
                    pass
    except Exception as error:
        raise ReadError(f"Не удалось прочитать PDF «{path.name}»: {error}") from error
    return doc


def read_docx_structure(path: Path, file_id: str = "F1") -> DocRecord:
    """Чтение .docx без внешних зависимостей (стандартный zipfile + XML)."""
    doc = DocRecord(file_id=file_id, name=path.name, kind="docx", path=str(path))
    try:
        with zipfile.ZipFile(path, "r") as zf:
            xml_bytes = zf.read("word/document.xml")
    except Exception as error:
        raise ReadError(f"Не удалось открыть Word-файл «{path.name}»: {error}") from error
    root = ET.fromstring(xml_bytes)
    body = root.find(f"{W_NS}body")
    if body is None:
        return doc

    p_idx = 0
    t_idx = 0
    for child in body:
        if child.tag == f"{W_NS}p":
            texts = [t.text for t in child.iter(f"{W_NS}t") if t.text]
            joined = norm_ws("".join(texts))
            if joined:
                p_idx += 1
                loc = f"para:{p_idx}"
                doc.blocks.append(TextBlock(location=loc, text=joined))
                doc.order.append(("block", loc))
        elif child.tag == f"{W_NS}tbl":
            rows_out = []
            for r_idx, tr in enumerate(child.findall(f"{W_NS}tr"), start=1):
                cells = []
                for tc in tr.findall(f"{W_NS}tc"):
                    cell_text = norm_ws(" ".join(t.text for t in tc.iter(f"{W_NS}t") if t.text))
                    cells.append(cell_text)
                if not any(cells):
                    continue
                rows_out.append({"row": r_idx, "cells": cells})
            if rows_out:
                headers, header_row = _detect_header_row(rows_out)
                loc = f"table:{t_idx}"
                doc.tables.append(
                    TableData(
                        table_id=f"{file_id}:t{t_idx}",
                        title=f"Таблица {t_idx + 1}",
                        location=loc,
                        headers=headers,
                        rows=rows_out,
                        header_row=header_row,
                    )
                )
                doc.order.append(("table", loc))
                t_idx += 1
    return doc


class DocStore:
    """Индекс всех загруженных файлов сессии + учёт покрытия чтения агентом."""

    def __init__(self, paths: list[str | Path]):
        self.docs: dict[str, DocRecord] = {}
        self._read_rows: dict[tuple[str, str], set[int]] = {}
        self._read_text: dict[tuple[str, str], list[tuple[int, int]]] = {}
        self._processed_parts: set[tuple[str, str]] = set()
        self._processed_rows: dict[tuple[str, str], set[int]] = {}
        self._processed_graphics: set[tuple[str, int]] = set()
        for idx, raw in enumerate(paths, start=1):
            path = Path(raw)
            if not path.is_file():
                raise ReadError(f"Файл не найден: {path.name}")
            file_id = f"F{idx}"
            ext = path.suffix.lower()
            if ext in (".xlsx", ".xlsm", ".xls"):
                rec = _read_excel(path, file_id)
            elif ext == ".pdf":
                rec = _read_pdf(path, file_id)
            elif ext == ".docx":
                rec = read_docx_structure(path, file_id)
            else:
                raise ReadError(
                    f"Неподдерживаемый формат файла «{path.name}». "
                    f"Поддерживаются: {', '.join(SUPPORTED_EXTS)}."
                )
            self.docs[file_id] = rec

    def inspect_workspace(self) -> dict[str, Any]:
        """Возвращает компактные метаданные: реальную шапку с индексами колонок и 3 примера строк."""
        files = []
        for doc in self.docs.values():
            shown_tables = doc.tables[:15]
            tables_meta = []
            for t in shown_tables:
                idx_headers = [
                    f"{ci}:{h[:42]}"
                    for ci, h in enumerate(t.headers[:24])
                    if h
                ][:14]
                start_after = (t.header_row or 0)
                samples = []
                for r in t.rows:
                    if r["row"] <= start_after:
                        continue
                    ne = [f"{ci}:{c[:48]}" for ci, c in enumerate(r["cells"][:24]) if c]
                    if len(ne) >= 2:
                        samples.append({"row": r["row"], "cells": ne[:8]})
                    if len(samples) >= 3:
                        break
                t_entry: dict[str, Any] = {
                    "location": t.location,
                    "title": t.title,
                    "rows_count": len(t.rows),
                    "header_row": t.header_row,
                    "indexed_headers": idx_headers,
                    "headers": [h[:50] for h in t.headers[:10]],
                }
                if samples:
                    t_entry["sample_rows"] = samples
                tables_meta.append(t_entry)
            parsed = _extract_structured_items(doc)
            entry: dict[str, Any] = {
                "file_id": doc.file_id,
                "name": doc.name,
                "kind": doc.kind,
                "tables_total": len(doc.tables),
                "total_rows": sum(len(t.rows) for t in doc.tables),
                "parsed_items_count": len(parsed),
                "tables": tables_meta,
                "text_blocks_count": len(doc.blocks),
                "has_both_text_and_tables": bool(doc.blocks and doc.tables),
            }
            if doc.pages:
                entry["pages_total"] = len(doc.pages)
            if parsed:
                entry["parsed_items_hint"] = (
                    f"В DATA['{doc.file_id}']['parsed_items'] уже готовы {len(parsed)} очищенных позиций "
                    "(location, name, mark, unit, qty, formula, kind) — используй их напрямую в run_analysis_code!"
                )
            if len(doc.tables) > len(shown_tables):
                entry["tables_note"] = (
                    f"Показаны первые {len(shown_tables)} из {len(doc.tables)} таблиц. "
                    "Для анализа всех таблиц используй search_documents или run_analysis_code."
                )
            files.append(entry)
        return {"files": files}

    def search_documents(self, query: str, limit: int = 25) -> dict[str, Any]:
        tokens = [t.lower() for t in re.split(r"\s+", query.strip()) if len(t) >= 2]
        if not tokens:
            return {"matches": [], "truncated": False}
        limit = max(1, min(int(limit or 25), 50))
        hits = []
        for doc in self.docs.values():
            for tbl in doc.tables:
                for r in tbl.rows:
                    joined = " | ".join(r["cells"])
                    low = joined.lower()
                    if all(tok in low for tok in tokens):
                        hits.append({
                            "file_id": doc.file_id,
                            "file_name": doc.name,
                            "location": f"{tbl.location}:row:{r['row']}",
                            "snippet": joined[:260],
                        })
                        if len(hits) >= limit:
                            return {"matches": hits, "truncated": True}
            for blk in doc.blocks:
                low = blk.text.lower()
                if all(tok in low for tok in tokens):
                    hits.append({
                        "file_id": doc.file_id,
                        "file_name": doc.name,
                        "location": blk.location,
                        "snippet": blk.text[:260],
                    })
                    if len(hits) >= limit:
                        return {"matches": hits, "truncated": True}
        return {"matches": hits, "truncated": False}

    def read_fragment(
        self, file_id: str, location: str = "all", start: int = 1, limit: int = 50,
        *, track: bool = True,
    ) -> dict[str, Any]:
        doc = self.docs.get(file_id)
        if not doc:
            return {"error": f"Файл {file_id} не найден."}
        limit = max(1, min(int(limit or 50), 120))
        offset = max(0, int(start or 1) - 1)
        loc = (location or "all").strip()
        result: dict[str, Any] = {"file_id": file_id, "name": doc.name}

        def table_slice(table, first, count):
            rows = table.rows[first:first + count]
            payload = {"location": table.location, "title": table.title,
                       "total_rows": len(table.rows), "returned_from": first + 1, "rows": rows}
            if first + len(rows) < len(table.rows):
                payload["next_start"] = first + len(rows) + 1
                payload["truncated"] = True
            return payload

        def text_slice(block, first):
            return {"location": block.location, "start": first + 1,
                    "text": block.text[first:first + 1200], "total_chars": len(block.text)}

        table = next((t for t in doc.tables if loc in (t.location, t.title)
                      or loc.startswith(t.location + ":")), None)
        block = next((b for b in doc.blocks if b.location == loc), None)
        if table is not None:
            result.update(table_slice(table, offset, limit))
        elif loc in ("all", "text", "") and doc.kind != "excel":
            blocks = doc.blocks[offset:offset + min(limit, 8)]
            result.update(total_blocks=len(doc.blocks), total_tables=len(doc.tables), returned_from=offset + 1,
                          blocks=[text_slice(b, 0) for b in blocks],
                          tables=[table_slice(t, 0, 20) for t in doc.tables[:3]])
            if offset + len(blocks) < len(doc.blocks):
                result["next_start"] = offset + len(blocks) + 1
            if ("next_start" in result or len(doc.tables) > 3
                    or any(len(b.text) > 1200 for b in blocks)
                    or any(t.get("truncated") for t in result["tables"])):
                result["truncated"] = True
        elif loc in ("all", "") and doc.tables:
            result.update(table_slice(doc.tables[0], offset, limit))
        elif block is not None or (
            loc.startswith("page:") and loc[5:].isdigit() and int(loc[5:]) in doc.pages
        ):
            result["blocks"] = [text_slice(block, offset)] if block else []
            result["tables"] = [table_slice(t, 0, 40) for t in doc.tables
                                if t.location.startswith(loc + ":")]
            if block and offset + 1200 < len(block.text):
                result["next_start"] = offset + 1201
            if loc.startswith("page:"):
                result["page_kind"] = doc.pages.get(int(loc[5:]), "text")
        else:
            return {"error": f"Фрагмент «{location}» не найден в {file_id}."}

        if track:
            self.record_fragment(result)
        return result

    def record_fragment(self, fragment: dict[str, Any]) -> None:
        """Учитывает только строки и текст, фактически доставленные агенту."""
        file_id = fragment.get("file_id")
        for table in [fragment, *fragment.get("tables", [])]:
            if table.get("rows"):
                key = file_id, table["location"]
                self._read_rows.setdefault(key, set()).update(row["row"] for row in table["rows"])
        for block in fragment.get("blocks", []):
            start = block["start"] - 1
            key = file_id, block["location"]
            self._read_text.setdefault(key, []).append((start, start + len(block["text"])))

    def record_reconciliation(self, file_id: str, locations: list[str]) -> None:
        self._processed_parts.update((file_id, loc) for loc in locations)

    def record_sheet_check(self, file_id: str, sheet: str, unchecked_rows: list[int]) -> None:
        location = f"sheet:{sheet}"
        table = next((t for t in self.docs[file_id].tables if t.location == location), None)
        if table is not None:
            unchecked = set(unchecked_rows)
            self._processed_rows[(file_id, location)] = {r["row"] for r in table.rows} - unchecked

    def record_graphic_check(self, file_id: str, pages: list[int]) -> None:
        """Отмечает страницы со схемами/графикой как проверенные после графической обработки."""
        for p in pages:
            self._processed_graphics.add((file_id, int(p)))

    def record_sandbox_coverage(self, coverage: dict[str, Any] | None) -> None:
        """Учитывает только фактически прочитанные в песочнице строки таблиц и текстовые блоки."""
        if not isinstance(coverage, dict):
            return
        for fid, loc_map in (coverage.get("rows") or {}).items():
            if fid not in self.docs or not isinstance(loc_map, dict):
                continue
            for loc, row_nums in loc_map.items():
                if not isinstance(row_nums, list):
                    continue
                nums = {int(r) for r in row_nums if isinstance(r, int) or str(r).isdigit()}
                if nums:
                    self._read_rows.setdefault((fid, str(loc)), set()).update(nums)
        for fid, locs in (coverage.get("blocks") or {}).items():
            doc = self.docs.get(fid)
            if not doc or not isinstance(locs, list):
                continue
            loc_set = set(str(x) for x in locs)
            for blk in doc.blocks:
                if blk.location in loc_set:
                    self._read_text.setdefault((fid, blk.location), []).append((0, len(blk.text)))
            # Если код в песочнице читал parsed_items со страницы PDF, отмечаем и таблицы этой страницы
            for tbl in doc.tables:
                if any(tbl.location == loc or tbl.location.startswith(loc + ":") for loc in loc_set):
                    self._read_rows.setdefault((fid, tbl.location), set()).update(r["row"] for r in tbl.rows)

    def uncovered_parts(self, checked_files: set[str] | None = None) -> list[dict[str, Any]]:
        """Возвращает диапазоны строк и участки страниц, отсутствующие в проверке."""
        missed = []
        for fid, doc in self.docs.items():
            def add(loc, kind, **extra):
                missed.append({"file_id": fid, "name": doc.name, "location": loc,
                               "kind": kind, **extra})

            for table in doc.tables:
                key = fid, table.location
                if key in self._processed_parts:
                    continue
                seen = (self._processed_rows if checked_files and fid in checked_files
                        else self._read_rows).get(key, set())
                start = end = None
                for row in table.rows:
                    number = row["row"]
                    if number in seen:
                        if start is not None:
                            add(table.location, "table", start=start, end=end)
                            start = None
                    else:
                        if start is None:
                            start = number
                        end = number
                if start is not None:
                    add(table.location, "table", start=start, end=end)

            for block in doc.blocks:
                key = fid, block.location
                if key in self._processed_parts:
                    continue
                covered = 0
                for start, end in sorted(self._read_text.get(key, [])):
                    if start > covered:
                        break
                    covered = max(covered, end)
                if covered < len(block.text):
                    add(block.location, "text", start=covered + 1, end=len(block.text))

            for page, kind in doc.pages.items():
                if kind == "graphic":
                    if (fid, page) not in self._processed_graphics:
                        add(f"page:{page}", kind, page=page, reason="Графическая обработка недоступна в текущем режиме")
                elif kind != "text":
                    add(f"page:{page}", kind, page=page, reason="На странице нет извлекаемого текста или таблиц")
        return missed

    def sandbox_data(self) -> dict[str, Any]:
        """Read-only структура данных для Python-песочницы."""
        out: dict[str, Any] = {}
        for doc in self.docs.values():
            out[doc.file_id] = {
                "name": doc.name,
                "kind": doc.kind,
                "parsed_items": _extract_structured_items(doc),
                "tables": [
                    {
                        "location": t.location,
                        "title": t.title,
                        "headers": list(t.headers),
                        "rows": [{"row": r["row"], "cells": list(r["cells"])} for r in t.rows],
                    }
                    for t in doc.tables
                ],
                "blocks": [{"location": b.location, "text": b.text} for b in doc.blocks],
            }
        return out

    def verify_evidence(self, file_id: str, location: str, quote: str, *, exact: bool = False) -> tuple[bool, str]:
        """Проверяет, что файл существует и цитата подтверждается в указанном месте."""
        doc = self.docs.get(file_id)
        if not doc:
            return False, f"Файл {file_id} не существует"

        loc = (location or "").strip().lower()
        target_texts: list[str] = []
        for tbl in doc.tables:
            t_loc = tbl.location.lower()
            if exact:
                matches = (loc == t_loc or loc.startswith(t_loc + ":row:")
                           or (loc.startswith("page:") and loc == t_loc.split(":table:")[0]))
            else:
                matches = not loc or loc.startswith(t_loc) or t_loc in loc or tbl.title.lower() in loc
            if matches:
                row_m = re.search(r"row[:\s]*(\d+)", loc)
                if row_m:
                    rnum = int(row_m.group(1))
                    for r in tbl.rows:
                        if r["row"] == rnum:
                            target_texts.append(" ".join(r["cells"]))
                else:
                    for r in tbl.rows:
                        target_texts.append(" ".join(r["cells"]))
        for blk in doc.blocks:
            if loc == blk.location.lower() or (not exact and (not loc or blk.location.lower() in loc)):
                target_texts.append(blk.text)

        if exact:
            tokens = lambda value: " ".join(re.findall(r"[^\W_]+(?:[.,]\d+)?", value.casefold()))
            quoted = tokens(quote)
            if quoted and any(f" {quoted} " in f" {tokens(text)} " for text in target_texts + [" ".join(target_texts)]):
                return True, "Цитата найдена в указанном источнике"
            return False, "Нет точной цитаты в указанном источнике"

        if not target_texts:
            all_t = [" ".join(r["cells"]) for t in doc.tables for r in t.rows] + [b.text for b in doc.blocks]
            corpus = norm_ws(" ".join(all_t)).lower()
            loc_exact = False
        else:
            corpus = norm_ws(" ".join(target_texts)).lower()
            loc_exact = True

        q = norm_ws(quote).lower()
        if not q:
            return loc_exact, "Нет цитаты" if not loc_exact else "OK"

        if q in corpus:
            return True, "OK" if loc_exact else "Цитата найдена в файле (локация уточнена)"

        nums = re.findall(r"\d+(?:[.,]\d+)?", q)
        words = [w for w in re.findall(r"[a-zа-яё0-9]{3,}", q) if not w.isdigit()]
        nums_ok = all(
            n in corpus or n.replace(".", ",") in corpus or n.replace(",", ".") in corpus
            for n in nums
        )
        words_hit = sum(1 for w in words if w in corpus)
        words_ok = (not words) or (words_hit / len(words) >= 0.6)
        if nums_ok and words_ok:
            return True, "OK"
        return False, f"Цитата не подтверждена в {file_id} ({location})"
