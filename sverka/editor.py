"""Режим редактирования: загрузка редактируемых Excel/Word/PDF, подсветка и сохранение исправленных копий."""
from __future__ import annotations

import os
import re
import shutil
import threading
import xml.etree.ElementTree as ET
import zipfile
from collections import OrderedDict
from pathlib import Path

from . import preview, system
from .excel_reader import load_grid
from .model import ReadError

_CACHE_LOCK = threading.Lock()
_EXCEL_CACHE: OrderedDict[tuple[str, float], dict[str, list[list]]] = OrderedDict()
_DOCX_CACHE: OrderedDict[tuple[str, float], list[dict]] = OrderedDict()
_PDF_PAGE_CACHE: OrderedDict[tuple[str, float, int], dict] = OrderedDict()
_PDF_IMG_CACHE: OrderedDict[tuple[str, float, int, str], dict] = OrderedDict()


def _cache_put(cache: OrderedDict, key, value, maxsize: int) -> None:
    cache[key] = value
    cache.move_to_end(key)
    while len(cache) > maxsize:
        cache.popitem(last=False)


def _file_mtime(path: str) -> float:
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0.0


def _cached_excel_sheets(path: str) -> dict[str, list[list]]:
    key = (path, _file_mtime(path))
    with _CACHE_LOCK:
        cached = _EXCEL_CACHE.get(key)
        if cached is not None:
            _EXCEL_CACHE.move_to_end(key)
            return cached
    sheets_list = load_grid(path)
    sheets_map = dict(sheets_list) if sheets_list else {}
    with _CACHE_LOCK:
        _cache_put(_EXCEL_CACHE, key, sheets_map, maxsize=6)
    return sheets_map


def _cached_docx_paragraphs(path: str) -> list[dict]:
    key = (path, _file_mtime(path))
    with _CACHE_LOCK:
        cached = _DOCX_CACHE.get(key)
        if cached is not None:
            _DOCX_CACHE.move_to_end(key)
            return cached
    paras = _docx_paragraphs_with_indices(path)
    with _CACHE_LOCK:
        _cache_put(_DOCX_CACHE, key, paras, maxsize=6)
    return paras

WORD_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W_P = f"{{{WORD_NS}}}p"
W_T = f"{{{WORD_NS}}}t"
W_R = f"{{{WORD_NS}}}r"
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"

_HEADER_HINTS = (
    "№", "п/п", "обоснован", "шифр", "наименован", "ед.", "единиц", "изм",
    "кол-во", "кол.", "количеств", "стоимост", "цена", "всего", "итого",
    "примеч", "разниц", "факт", "закрыт", "марка", "тип", "код", "масса",
)


def _parse_number(text: str):
    """Если строка выглядит как число (например '1 480' или '18,4'), возвращает int/float, иначе None."""
    s = str(text or "").strip().replace("\u00a0", "").replace(" ", "")
    if not s:
        return None
    if not re.fullmatch(r"[+-]?\d+(?:[.,]\d+)?", s):
        return None
    norm = s.replace(",", ".")
    try:
        return float(norm) if "." in norm else int(norm)
    except ValueError:
        return None


def _clean_cell_text(val) -> str:
    if val is None:
        return ""
    return re.sub(r"\s+", " ", str(val)).strip()


def _quote_tokens(quote: str) -> list[str]:
    """Выделяет значимые токены из цитаты/названия для поиска строки и координат."""
    raw = str(quote or "").strip().lower()
    if not raw:
        return []
    # Убираем служебные префиксы вроде 'стр. 2', 'page:1'
    cleaned = re.sub(r"\b(?:page|стр\.?|страница|row|строка|para|абз\.?)\s*[:#]?\s*\d+\b", " ", raw)
    tokens = re.findall(r"[a-zа-яё0-9][a-zа-яё0-9\-/.,×x*]{1,}", cleaned)
    stop = {"для", "или", "при", "без", "под", "над", "это", "все", "поз", "шт", "мм", "руб", "всего"}
    seen: set[str] = set()
    out: list[str] = []
    for t in tokens:
        t_clean = t.strip(".,;:")
        if len(t_clean) < 2 or t_clean in stop or t_clean in seen:
            continue
        seen.add(t_clean)
        out.append(t_clean)
    return out[:14]


def _match_score(text: str, tokens: list[str], raw_quote: str = "") -> int:
    if not text or not tokens:
        return 0
    low = text.lower()
    if raw_quote and len(raw_quote) >= 5 and raw_quote.lower() in low:
        return len(tokens) + 5
    hits = 0
    for tok in tokens:
        if tok in low:
            # Артикулы/цифро-буквенные марки весят больше
            hits += 2 if (any(ch.isdigit() for ch in tok) and len(tok) >= 3) else 1
    return hits


def _detect_excel_headers(grid: list[list], col_indices: list[int]) -> dict[int, str]:
    """Ищет реальную строку шапки таблицы в первых 55 строках и объединяет подзаголовки."""
    best_idx = -1
    best_score = 0
    scan_limit = min(len(grid), 55)
    for r_idx in range(scan_limit):
        row = grid[r_idx]
        score = 0
        non_empty = 0
        for c_idx in col_indices:
            if c_idx >= len(row) or row[c_idx] is None:
                continue
            txt = _clean_cell_text(row[c_idx]).lower()
            if not txt:
                continue
            non_empty += 1
            if any(h in txt for h in _HEADER_HINTS):
                score += 2
        if non_empty >= 3 and score > best_score:
            best_score = score
            best_idx = r_idx

    headers: dict[int, str] = {}
    if best_idx >= 0 and best_score >= 4:
        main_row = grid[best_idx]
        sub_rows = []
        for off in (1, 2):
            if best_idx + off < len(grid):
                sr = grid[best_idx + off]
                vals = [_clean_cell_text(sr[c]) for c in col_indices if c < len(sr) and sr[c] is not None]
                non_e = [v for v in vals if v]
                # Пропускаем нумерацию столбцов и строки разделов вроде «Раздел 1. ...»
                if not non_e or all(re.fullmatch(r"[\d\s]+", v) for v in non_e):
                    continue
                if any(v.lower().startswith("раздел ") for v in non_e):
                    break
                # Подстрока шапки имеет смысл, только если заполняет колонки, пустые в основной шапке, или содержит маркеры шапки
                fills_empty = sum(1 for c in col_indices if (c >= len(main_row) or not _clean_cell_text(main_row[c])) and c < len(sr) and _clean_cell_text(sr[c]))
                if fills_empty >= 2 or any(any(h in v.lower() for h in _HEADER_HINTS) for v in non_e):
                    sub_rows.append(sr)
        for c_idx in col_indices:
            top_txt = _clean_cell_text(main_row[c_idx]) if c_idx < len(main_row) else ""
            sub_txt = ""
            for sr in sub_rows:
                if c_idx < len(sr):
                    cand = _clean_cell_text(sr[c_idx])
                    if cand and cand.lower() != top_txt.lower():
                        sub_txt = cand
                        break
            if top_txt:
                headers[c_idx] = top_txt
            else:
                headers[c_idx] = sub_txt or f"Кол. {c_idx + 1}"
    elif grid:
        first = grid[0]
        non_e = sum(1 for c in col_indices if c < len(first) and _clean_cell_text(first[c]))
        for c_idx in col_indices:
            val = _clean_cell_text(first[c_idx]) if (non_e >= 2 and c_idx < len(first)) else ""
            headers[c_idx] = val or f"Кол. {c_idx + 1}"
    else:
        for c_idx in col_indices:
            headers[c_idx] = f"Кол. {c_idx + 1}"
    return headers


def _docx_paragraphs_with_indices(path: str) -> list[dict]:
    """Читает абзацы .docx с точными 1-based индексами элементов <w:p> внутри <w:body>."""
    if not zipfile.is_zipfile(path):
        raise ReadError("Файл Word повреждён или имеет неподдерживаемый формат (нужен .docx).")
    try:
        with zipfile.ZipFile(path, "r") as zf:
            if "word/document.xml" not in zf.namelist():
                raise ReadError("В файле Word отсутствует word/document.xml.")
            raw = zf.read("word/document.xml")
    except zipfile.BadZipFile as exc:
        raise ReadError("Не удалось открыть .docx как архив.") from exc

    root = ET.fromstring(raw)
    body = root.find(f"{{{WORD_NS}}}body")
    if body is None:
        return []
    out = []
    p_idx = 0
    for elem in body.iter(W_P):
        p_idx += 1
        text = "".join(t.text or "" for t in elem.iter(W_T)).strip()
        if text:
            out.append({"n": p_idx, "location": f"para:{p_idx}", "text": text})
    return out


def _pdf_find_boxes(pdf_page, quote: str) -> list[tuple[float, float, float, float]]:
    """Находит на странице PDF координаты строк, лучше всего совпадающих с quote."""
    tokens = _quote_tokens(quote)
    if not tokens:
        return []
    words = pdf_page.extract_words(use_text_flow=False, keep_blank_chars=False) or []
    if not words:
        return []
    lines: dict[int, list[dict]] = {}
    for w in words:
        key = int(round(float(w.get("top", 0)) / 5.0))
        lines.setdefault(key, []).append(w)

    scored: list[tuple[int, tuple[float, float, float, float]]] = []
    for grp in lines.values():
        grp_sorted = sorted(grp, key=lambda x: float(x["x0"]))
        line_text = " ".join(str(x.get("text", "")) for x in grp_sorted)
        sc = _match_score(line_text, tokens, quote)
        if sc >= 2 or (len(tokens) == 1 and sc >= 1):
            x0 = max(0.0, min(float(x["x0"]) for x in grp_sorted) - 4.0)
            top = max(0.0, min(float(x["top"]) for x in grp_sorted) - 3.0)
            x1 = min(float(pdf_page.width), max(float(x["x1"]) for x in grp_sorted) + 4.0)
            bottom = min(float(pdf_page.height), max(float(x["bottom"]) for x in grp_sorted) + 3.0)
            scored.append((sc, (x0, top, x1, bottom)))

    if not scored:
        return []
    scored.sort(key=lambda x: x[0], reverse=True)
    best_sc = scored[0][0]
    return [box for sc, box in scored[:4] if sc >= max(2, best_sc - 1)]


def _pdf_extract_page_table(pdf_page) -> tuple[list[str], list[list[str]]]:
    """Извлекает очищенную таблицу со страницы PDF (убирает пустые колонки и склеивает переносы)."""
    tables = pdf_page.extract_tables() or []
    raw_rows: list[list[str]] = []
    for tbl in tables:
        for row in tbl or []:
            if not row:
                continue
            cleaned = [_clean_cell_text(c) for c in row]
            if any(cleaned):
                raw_rows.append(cleaned)
    if len(raw_rows) < 2:
        return [], []

    max_cols = max(len(r) for r in raw_rows)
    padded = [r + [""] * (max_cols - len(r)) for r in raw_rows]
    used_cols = [c for c in range(max_cols) if any(r[c] for r in padded)]
    if not used_cols:
        return [], []

    # Первая строка обычно заголовок, если в ней >= 2 непустых ячеек
    first = [padded[0][c] for c in used_cols]
    start_data = 0
    if sum(1 for v in first if v) >= 2:
        headers = [v or f"Кол. {i + 1}" for i, v in enumerate(first)]
        start_data = 1
        # Если следующая строка — просто номера столбцов "1, 2, 3, ..." — пропускаем её из данных
        if len(padded) > 1:
            second = [padded[1][c] for c in used_cols]
            non_e = [v for v in second if v]
            if non_e and all(re.fullmatch(r"[\d\s]+", v) for v in non_e):
                start_data = 2
    else:
        headers = [f"Кол. {i + 1}" for i in range(len(used_cols))]

    data_rows = [[r[c] for c in used_cols] for r in padded[start_data:] if any(r[c] for c in used_cols)]
    return headers, data_rows


def _pdf_extract_page_paragraphs(pdf_page) -> list[str]:
    """Извлекает читаемые абзацы текста со страницы PDF."""
    raw = pdf_page.extract_text() or ""
    if not raw.strip():
        return []
    blocks: list[str] = []
    buf: list[str] = []
    for line in raw.splitlines():
        s = line.strip()
        if not s:
            if buf:
                blocks.append(" ".join(buf))
                buf = []
            continue
        # Новые нумерованные пункты начинаем с нового абзаца
        if buf and (re.match(r"^(?:\d+[.)]|[•\-—])\s+", s) or len(" ".join(buf)) > 260):
            blocks.append(" ".join(buf))
            buf = [s]
        else:
            if buf and buf[-1].endswith("-") and not buf[-1].endswith(" -"):
                buf[-1] = buf[-1][:-1] + s
            else:
                buf.append(s)
    if buf:
        blocks.append(" ".join(buf))
    return [b for b in blocks if b.strip()]


def load_editable_document(
    path: str,
    file_id: str,
    sheet: str = "",
    focus_row: int = 1,
    focus_loc: str = "",
    page: int = 1,
    boxes: list | None = None,
    edits: list[dict] | None = None,
    pdf_mode: str = "table",
    quote: str = "",
) -> dict:
    """Возвращает представление документа для экрана редактирования (Excel, Word или PDF)."""
    if not os.path.isfile(path):
        raise ReadError(f"Файл не найден: {Path(path).name}")
    ext = Path(path).suffix.lower()
    file_edits = [e for e in (edits or []) if e.get("file_id") == file_id]

    if ext in (".xlsx", ".xlsm", ".xls"):
        sheets_map = _cached_excel_sheets(path)
        if not sheets_map:
            raise ReadError("В Excel-файле нет листов.")
        sheet_names = list(sheets_map.keys())
        if sheet in sheets_map:
            sheet_name = sheet
        else:
            # Если первый лист пустой, автоматически выбираем первый непустой лист
            sheet_name = sheet_names[0]
            for sn in sheet_names:
                if any(any(v is not None and str(v).strip() != "" for v in r) for r in sheets_map[sn]):
                    sheet_name = sn
                    break
        grid = sheets_map[sheet_name]

        # Парсим фокус из focus_loc, если focus_row не задан явно
        target_row = int(focus_row or 1)
        row_explicit = target_row > 1
        if focus_loc:
            m_row = re.search(r"(?:row|стр\.?|строка)\s*[:#]?\s*(\d+)", focus_loc, re.IGNORECASE)
            if m_row:
                target_row = int(m_row.group(1))
                row_explicit = True
            for sn in sheet_names:
                if sn.lower() in focus_loc.lower():
                    sheet_name = sn
                    grid = sheets_map[sn]
                    break

        # Если строка не указана явно, но есть цитата — ищем лучшее совпадение на листе
        if not row_explicit and quote:
            tokens = _quote_tokens(quote)
            if tokens:
                best_r, best_s = 1, 0
                for r_i, raw_r in enumerate(grid, 1):
                    line_txt = " ".join(_clean_cell_text(v) for v in raw_r[:24] if v is not None)
                    sc = _match_score(line_txt, tokens, quote)
                    if sc > best_s:
                        best_s = sc
                        best_r = r_i
                if best_s >= 2:
                    target_row = best_r

        total_rows = len(grid)
        target_row = max(1, min(target_row, max(1, total_rows)))
        start_r = max(1, target_row - 35)
        end_r = min(total_rows, start_r + 100)

        edit_map = {
            (int(e["row"]), int(e["col"])): e
            for e in file_edits
            if e.get("kind") == "excel" and (e.get("sheet") or sheet_name) == sheet_name
        }

        # Собираем только реально непустые колонки в пределах первых 30 столбцов (отсекая скрытые колонки ГРАНД-Сметы)
        max_scan_col = 30
        non_empty_cols: set[int] = set()
        for r in grid[start_r - 1 : end_r]:
            limit = min(len(r), max_scan_col)
            for idx in range(limit):
                if r[idx] is not None and str(r[idx]).strip() != "":
                    non_empty_cols.add(idx)
        for (_, c1) in edit_map:
            if 1 <= c1 <= max_scan_col:
                non_empty_cols.add(c1 - 1)
        if not non_empty_cols:
            non_empty_cols = {0}
        visible_cols = sorted(non_empty_cols)[:16]

        hdr_map = _detect_excel_headers(grid, visible_cols)
        headers = [hdr_map[c_idx] for c_idx in visible_cols]

        rows = []
        for r_num in range(start_r, end_r + 1):
            raw_row = grid[r_num - 1]
            cells = []
            for c_idx in visible_cols:
                orig = "" if c_idx >= len(raw_row) or raw_row[c_idx] is None else str(raw_row[c_idx])
                ed = edit_map.get((r_num, c_idx + 1))
                cells.append({
                    "col": c_idx + 1,
                    "orig": orig,
                    "value": ed["new_value"] if ed else orig,
                    "edit_id": ed["id"] if ed else "",
                })
            if any(c["orig"] or c["value"] for c in cells) or r_num == target_row:
                rows.append({"n": r_num, "hit": r_num == target_row, "cells": cells})

        return {
            "type": "excel",
            "editable": True,
            "file_id": file_id,
            "file": Path(path).name,
            "ext": ext.lstrip("."),
            "sheet": sheet_name,
            "sheets": sheet_names,
            "focus_row": target_row,
            "start_row": start_r,
            "end_row": end_r,
            "total_rows": total_rows,
            "headers": headers,
            "rows": rows,
        }

    if ext == ".docx":
        paras = _cached_docx_paragraphs(path)
        hit_para = -1
        if focus_loc:
            m_p = re.search(r"(?:para|абз\.?|п\.)\s*[:#§]?\s*(\d+)", focus_loc, re.IGNORECASE)
            if m_p:
                hit_para = int(m_p.group(1))
        if hit_para < 0 and quote:
            tokens = _quote_tokens(quote)
            if tokens:
                best_p, best_s = -1, 0
                for p in paras:
                    sc = _match_score(p["text"], tokens, quote)
                    if sc > best_s:
                        best_s = sc
                        best_p = p["n"]
                if best_s >= 2:
                    hit_para = best_p

        total_paras = len(paras)
        # Центрируем окно из 150 абзацев вокруг нужного места (или focus_row для навигации вверх/вниз)
        anchor_idx = 0
        if hit_para > 0:
            for i, p in enumerate(paras):
                if p["n"] == hit_para:
                    anchor_idx = i
                    break
        elif focus_row and int(focus_row) > 1:
            anchor_idx = min(max(0, int(focus_row) - 1), max(0, total_paras - 1))
        win_start = max(0, anchor_idx - 40)
        win_end = min(total_paras, win_start + 150)
        if win_end - win_start < 150 and win_start > 0:
            win_start = max(0, win_end - 150)

        edit_map = {int(e["para"]): e for e in file_edits if e.get("kind") == "docx" and e.get("para")}
        items = []
        for p in paras[win_start:win_end]:
            ed = edit_map.get(p["n"])
            items.append({
                "n": p["n"],
                "location": p["location"],
                "orig": p["text"],
                "value": ed["new_value"] if ed else p["text"],
                "edit_id": ed["id"] if ed else "",
                "hit": p["n"] == hit_para,
            })
        return {
            "type": "docx",
            "editable": True,
            "file_id": file_id,
            "file": Path(path).name,
            "ext": "docx",
            "focus_para": hit_para,
            "start_para": win_start + 1 if total_paras else 0,
            "end_para": win_end,
            "total_paras": total_paras,
            "paragraphs": items,
        }

    if ext == ".pdf":
        import pdfplumber

        target_page = int(page or 1)
        if focus_loc:
            m_pg = re.search(r"(?:page|стр\.?|страница)\s*[:#]?\s*(\d+)", focus_loc, re.IGNORECASE)
            if m_pg:
                target_page = int(m_pg.group(1))

        mode = pdf_mode if pdf_mode in ("table", "image") else "table"
        search_hint = (quote or "").strip()
        mtime = _file_mtime(path)

        if mode == "image":
            img_key = (path, mtime, target_page, search_hint if not boxes else "__boxes__")
            cached_img = None
            if not boxes:
                with _CACHE_LOCK:
                    cached_img = _PDF_IMG_CACHE.get(img_key)
                    if cached_img is not None:
                        _PDF_IMG_CACHE.move_to_end(img_key)
            if cached_img is not None:
                return {**cached_img, "file_id": file_id}

            with pdfplumber.open(path) as pdf:
                total_pages = len(pdf.pages)
                if total_pages == 0:
                    raise ReadError("PDF-файл не содержит страниц.")
                target_page = max(1, min(target_page, total_pages))
                pg = pdf.pages[target_page - 1]
                pg_w, pg_h = float(pg.width), float(pg.height)
                found_boxes = list(boxes) if boxes else _pdf_find_boxes(pg, search_hint)

            view = preview.pdf_view(path, target_page, found_boxes, scale=2.2)
            view.update({
                "editable": True,
                "file_id": file_id,
                "ext": "pdf",
                "pdf_mode": "image",
                "page_width": round(pg_w),
                "page_height": round(pg_h),
                "boxes_count": len(found_boxes),
            })
            if not boxes:
                with _CACHE_LOCK:
                    _cache_put(_PDF_IMG_CACHE, img_key, dict(view), maxsize=12)
            return view

        # Режим "table" — кэшируем извлечённую таблицу и абзацы страницы по (path, mtime, page)
        pg_key = (path, mtime, target_page)
        with _CACHE_LOCK:
            pg_cached = _PDF_PAGE_CACHE.get(pg_key)
            if pg_cached is not None:
                _PDF_PAGE_CACHE.move_to_end(pg_key)

        if pg_cached is None:
            with pdfplumber.open(path) as pdf:
                total_pages = len(pdf.pages)
                if total_pages == 0:
                    raise ReadError("PDF-файл не содержит страниц.")
                target_page = max(1, min(target_page, total_pages))
                pg = pdf.pages[target_page - 1]
                pg_w, pg_h = float(pg.width), float(pg.height)
                headers, data_rows = _pdf_extract_page_table(pg)
                paras_pdf = [] if (headers and data_rows) else _pdf_extract_page_paragraphs(pg)
            pg_cached = {
                "total_pages": total_pages,
                "pg_w": pg_w,
                "pg_h": pg_h,
                "headers": headers,
                "data_rows": data_rows,
                "paragraphs": paras_pdf,
                "page": target_page,
            }
            with _CACHE_LOCK:
                _cache_put(_PDF_PAGE_CACHE, (path, mtime, target_page), pg_cached, maxsize=24)
        else:
            total_pages = pg_cached["total_pages"]
            target_page = pg_cached["page"]
            pg_w, pg_h = pg_cached["pg_w"], pg_cached["pg_h"]
            headers, data_rows = pg_cached["headers"], pg_cached["data_rows"]
            paras_pdf = pg_cached["paragraphs"]

        tokens = _quote_tokens(search_hint)
        if headers and data_rows:
            edit_map = {
                (int(e.get("row", 0)), int(e.get("col", 0))): e
                for e in file_edits
                if e.get("kind") == "pdf_cell" and int(e.get("page", 1) or 1) == target_page
            }
            best_row_idx = -1
            if tokens:
                best_s = 0
                for idx, rvals in enumerate(data_rows, 1):
                    sc = _match_score(" ".join(rvals), tokens, search_hint)
                    if sc > best_s:
                        best_s = sc
                        best_row_idx = idx
                if best_s < 2:
                    best_row_idx = -1

            rows_out = []
            for r_num, rvals in enumerate(data_rows, 1):
                cells = []
                for c_idx, orig in enumerate(rvals, 1):
                    ed = edit_map.get((r_num, c_idx))
                    cells.append({
                        "col": c_idx,
                        "orig": orig,
                        "value": ed["new_value"] if ed else orig,
                        "edit_id": ed["id"] if ed else "",
                    })
                rows_out.append({"n": r_num, "hit": r_num == best_row_idx, "cells": cells})

            return {
                "type": "pdf",
                "editable": True,
                "file_id": file_id,
                "file": Path(path).name,
                "ext": "pdf",
                "pdf_mode": "table",
                "pdf_content": "table",
                "page": target_page,
                "pages": total_pages,
                "page_width": round(pg_w),
                "page_height": round(pg_h),
                "headers": headers,
                "rows": rows_out,
            }

        # На странице нет таблиц — отдаём читаемые абзацы текста
        paras = paras_pdf
        edit_map_p = {
            int(e.get("para", 0)): e
            for e in file_edits
            if e.get("kind") == "pdf_para" and int(e.get("page", 1) or 1) == target_page
        }
        best_p_idx = -1
        if tokens:
            best_s = 0
            for idx, txt in enumerate(paras, 1):
                sc = _match_score(txt, tokens, search_hint)
                if sc > best_s:
                    best_s = sc
                    best_p_idx = idx
            if best_s < 2:
                best_p_idx = -1

        para_items = []
        for idx, txt in enumerate(paras, 1):
            ed = edit_map_p.get(idx)
            para_items.append({
                "n": idx,
                "orig": txt,
                "value": ed["new_value"] if ed else txt,
                "edit_id": ed["id"] if ed else "",
                "hit": idx == best_p_idx,
            })

        return {
            "type": "pdf",
            "editable": True,
            "file_id": file_id,
            "file": Path(path).name,
            "ext": "pdf",
            "pdf_mode": "table",
            "pdf_content": "text",
            "page": target_page,
            "pages": total_pages,
            "page_width": round(pg_w),
            "page_height": round(pg_h),
            "paragraphs": para_items,
        }

    raise ReadError(f"Формат {ext} не поддерживается в режиме редактирования.")


def _write_minimal_docx(dst_path: str, paragraphs: list[str]) -> None:
    """Создаёт корректный минимальный .docx из списка абзацев (для сохранения правок текста PDF)."""
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '</Types>'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/>'
        '</Relationships>'
    )
    ET.register_namespace("w", WORD_NS)
    doc_el = ET.Element(f"{{{WORD_NS}}}document")
    body_el = ET.SubElement(doc_el, f"{{{WORD_NS}}}body")
    for text in paragraphs:
        p_el = ET.SubElement(body_el, W_P)
        r_el = ET.SubElement(p_el, W_R)
        t_el = ET.SubElement(r_el, W_T)
        t_el.set(XML_SPACE, "preserve")
        t_el.text = text
    doc_xml = ET.tostring(doc_el, encoding="utf-8", xml_declaration=True)
    with zipfile.ZipFile(dst_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("word/document.xml", doc_xml)


def save_edited_copy(src_path: str, dst_path: str, edits: list[dict]) -> str:
    """Сохраняет исправленную копию Excel, Word или извлечённой таблицы/текста PDF, не изменяя оригинал."""
    if not os.path.isfile(src_path):
        raise ReadError(f"Исходный файл не найден: {Path(src_path).name}")
    if system.same_file(src_path, dst_path):
        raise ReadError("Выберите другое имя файла: исходный документ не перезаписывается.")
    if not edits:
        raise ReadError("Нет правок для сохранения.")

    ext = Path(src_path).suffix.lower()
    Path(dst_path).parent.mkdir(parents=True, exist_ok=True)

    if ext in (".xlsx", ".xlsm", ".xls"):
        import openpyxl

        if ext == ".xls":
            wb = openpyxl.Workbook()
            wb.remove(wb.active)
            for sname, grid in load_grid(src_path):
                ws = wb.create_sheet(title=sname[:31])
                for row in grid:
                    ws.append(list(row))
        else:
            shutil.copyfile(src_path, dst_path)
            wb = openpyxl.load_workbook(dst_path, keep_vba=(ext == ".xlsm"))

        for ed in edits:
            if ed.get("kind") != "excel":
                continue
            sname = ed.get("sheet") or wb.sheetnames[0]
            if sname not in wb.sheetnames:
                sname = wb.sheetnames[0]
            ws = wb[sname]
            cell = ws.cell(row=int(ed["row"]), column=int(ed["col"]))
            new_text = str(ed.get("new_value", ""))
            num = _parse_number(new_text)
            if num is not None and (isinstance(cell.value, (int, float)) or cell.value is None or _parse_number(str(cell.value)) is not None):
                cell.value = num
            else:
                cell.value = new_text

        log_name = "Журнал правок"
        if log_name in wb.sheetnames:
            del wb[log_name]
        log_ws = wb.create_sheet(title=log_name)
        log_ws.append(["Лист", "Строка", "Колонка", "Было", "Стало", "Замечание"])
        for ed in edits:
            if ed.get("kind") != "excel":
                continue
            log_ws.append([
                ed.get("sheet", ""),
                ed.get("row", ""),
                ed.get("col", ""),
                ed.get("old_value", ""),
                ed.get("new_value", ""),
                ed.get("issue_title", ""),
            ])

        wb.save(dst_path)
        wb.close()
        return dst_path

    if ext == ".docx":
        if not zipfile.is_zipfile(src_path):
            raise ReadError("Файл Word повреждён.")
        para_edits = {int(e["para"]): str(e.get("new_value", "")) for e in edits if e.get("kind") == "docx" and e.get("para")}
        ET.register_namespace("w", WORD_NS)
        with zipfile.ZipFile(src_path, "r") as zin:
            raw_xml = zin.read("word/document.xml")
            root = ET.fromstring(raw_xml)
            body = root.find(f"{{{WORD_NS}}}body")
            if body is not None:
                p_idx = 0
                for elem in body.iter(W_P):
                    p_idx += 1
                    if p_idx not in para_edits:
                        continue
                    new_text = para_edits[p_idx]
                    t_nodes = list(elem.iter(W_T))
                    if t_nodes:
                        t_nodes[0].text = new_text
                        t_nodes[0].set(XML_SPACE, "preserve")
                        for extra in t_nodes[1:]:
                            extra.text = ""
                    else:
                        run = ET.SubElement(elem, W_R)
                        t_el = ET.SubElement(run, W_T)
                        t_el.set(XML_SPACE, "preserve")
                        t_el.text = new_text
            updated_xml = ET.tostring(root, encoding="utf-8", xml_declaration=True)
            with zipfile.ZipFile(dst_path, "w", compression=zipfile.ZIP_DEFLATED) as zout:
                for item in zin.infolist():
                    if item.filename == "word/document.xml":
                        zout.writestr(item, updated_xml)
                    else:
                        zout.writestr(item, zin.read(item.filename))
        return dst_path

    if ext == ".pdf":
        import pdfplumber

        has_cells = any(e.get("kind") == "pdf_cell" for e in edits)
        dst_ext = Path(dst_path).suffix.lower()

        if dst_ext == ".docx" or (not has_cells and dst_ext != ".xlsx"):
            edited_pages = sorted({int(e.get("page", 1) or 1) for e in edits})
            para_map = {
                (int(e.get("page", 1) or 1), int(e.get("para", 0) or 0)): str(e.get("new_value", ""))
                for e in edits
                if e.get("kind") == "pdf_para"
            }
            out_paras: list[str] = [f"Исправленная копия из PDF: {Path(src_path).name}"]
            with pdfplumber.open(src_path) as pdf:
                pages_to_export = range(1, len(pdf.pages) + 1) if len(pdf.pages) <= 15 else edited_pages
                for pno in pages_to_export:
                    if not 1 <= pno <= len(pdf.pages):
                        continue
                    out_paras.append(f"--- Страница {pno} ---")
                    for idx, txt in enumerate(_pdf_extract_page_paragraphs(pdf.pages[pno - 1]), 1):
                        out_paras.append(para_map.get((pno, idx), txt))
            _write_minimal_docx(dst_path, out_paras)
            return dst_path

        # Сохраняем извлечённые таблицы PDF в .xlsx + лист «Журнал правок»
        import openpyxl

        cell_map = {
            (int(e.get("page", 1) or 1), int(e.get("row", 0) or 0), int(e.get("col", 0) or 0)): str(e.get("new_value", ""))
            for e in edits
            if e.get("kind") == "pdf_cell"
        }
        edited_pages = sorted({int(e.get("page", 1) or 1) for e in edits})
        wb = openpyxl.Workbook()
        wb.remove(wb.active)
        with pdfplumber.open(src_path) as pdf:
            pages_to_export = range(1, len(pdf.pages) + 1) if len(pdf.pages) <= 15 else edited_pages
            for pno in pages_to_export:
                if not 1 <= pno <= len(pdf.pages):
                    continue
                headers, data_rows = _pdf_extract_page_table(pdf.pages[pno - 1])
                if not headers and not data_rows:
                    continue
                ws = wb.create_sheet(title=f"Стр. {pno}")
                if headers:
                    ws.append(headers)
                for r_num, rvals in enumerate(data_rows, 1):
                    out_row = []
                    for c_num, val in enumerate(rvals, 1):
                        new_v = cell_map.get((pno, r_num, c_num), val)
                        num = _parse_number(new_v)
                        out_row.append(num if num is not None and _parse_number(val) is not None else new_v)
                    ws.append(out_row)

        if not wb.sheetnames:
            wb.create_sheet(title="Данные PDF")
        log_ws = wb.create_sheet(title="Журнал правок")
        log_ws.append(["Страница PDF", "Строка / Абзац", "Колонка", "Было", "Стало", "Замечание"])
        for ed in edits:
            log_ws.append([
                ed.get("page", 1),
                ed.get("row") or ed.get("para") or "",
                ed.get("col", ""),
                ed.get("old_value", ""),
                ed.get("new_value", ""),
                ed.get("issue_title", ""),
            ])
        wb.save(dst_path)
        wb.close()
        return dst_path

    raise ReadError(f"Сохранение копии не поддерживается для формата {ext}.")
