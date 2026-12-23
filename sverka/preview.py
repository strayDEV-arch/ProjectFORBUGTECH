"""Показ исходного места: строки Excel вокруг позиции и страница PDF с подсветкой."""
from __future__ import annotations

import base64
import io
import re
import threading
from pathlib import Path

from .docstore import read_docx_structure
from .excel_reader import find_columns, load_grid
from .model import ReadError

_cache: dict = {}
_pdf_lock = threading.Lock()  # pdfium не рассчитан на несколько потоков
COLUMNS = (("pos", "№ п/п"), ("code", "Обоснование"), ("name", "Наименование"), ("unit", "Ед. изм."), ("qty", "Кол-во"))


def excel_view(path: str, sheet: str, row: int, around: int = 5) -> dict:
    key = (path, Path(path).stat().st_mtime)
    if key not in _cache:
        _cache.clear()
        _cache[key] = dict(load_grid(path))
    grid = _cache[key].get(sheet)
    if grid is None or not 1 <= row <= len(grid):
        raise ReadError("В файле сметы нет этой строки: файл изменился после проверки.")
    columns = find_columns(grid) or {}
    shown = [(k, title) for k, title in COLUMNS if k in columns]
    rows = []
    for number in range(max(1, row - around), min(len(grid), row + around + 3) + 1):
        values = grid[number - 1]
        cells = ["" if columns[k] >= len(values) or values[columns[k]] is None else str(values[columns[k]])
                 for k, _ in shown]
        if any(cells) or number == row:
            rows.append({"n": number, "cells": cells, "hit": number == row})
    return {"type": "excel", "file": Path(path).name, "sheet": sheet, "row": row,
            "headers": [title for _, title in shown], "rows": rows}


def pdf_view(path: str, page: int, boxes: list, scale: float = 1.7) -> dict:
    import pypdfium2
    from PIL import Image, ImageDraw

    with _pdf_lock:
        document = pypdfium2.PdfDocument(path)
        try:
            total = len(document)
            if not 1 <= page <= total:
                raise ReadError("В спецификации нет этой страницы: файл изменился после проверки.")
            image = document[page - 1].render(scale=scale).to_pil().convert("RGBA")
        finally:
            document.close()
    layer = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    for box in boxes:
        x0, top, x1, bottom = [v * scale for v in box]
        draw.rectangle([x0, top, x1, bottom], fill=(255, 214, 0, 85), outline=(190, 30, 20, 255), width=3)
    output = io.BytesIO()
    Image.alpha_composite(image, layer).convert("RGB").save(output, "PNG", optimize=True)
    focus = min((b[1] for b in boxes), default=0) / (image.size[1] / scale)
    return {"type": "pdf", "file": Path(path).name, "page": page, "pages": total, "focus": round(focus, 3),
            "image": "data:image/png;base64," + base64.b64encode(output.getvalue()).decode("ascii")}


def generic_excel_view(path: str, sheet: str = "", row: int = 1, around: int = 6) -> dict:
    """Показ фрагмента произвольного листа Excel (для универсального режима v2)."""
    key = (path, Path(path).stat().st_mtime)
    if key not in _cache:
        _cache.clear()
        _cache[key] = dict(load_grid(path))
    sheets = _cache[key]
    if not sheets:
        raise ReadError("В Excel-файле нет листов.")
    sheet_name = sheet if sheet in sheets else next(iter(sheets))
    grid = sheets[sheet_name]
    row = max(1, min(int(row or 1), max(1, len(grid))))
    width = 0
    for r in grid[max(0, row - around - 1) : min(len(grid), row + around + 2)]:
        for idx in range(len(r) - 1, -1, -1):
            if r[idx] is not None and str(r[idx]).strip() != "":
                width = max(width, idx + 1)
                break
    width = max(1, min(width, 12))
    headers = [f"Кол. {i}" for i in range(1, width + 1)]
    if grid:
        first = ["" if i >= len(grid[0]) or grid[0][i] is None else str(grid[0][i]).strip() for i in range(width)]
        if sum(1 for c in first if c) >= 2:
            headers = [c or f"Кол. {i + 1}" for i, c in enumerate(first)]
    rows = []
    for number in range(max(1, row - around), min(len(grid), row + around + 3) + 1):
        values = grid[number - 1]
        cells = ["" if i >= len(values) or values[i] is None else str(values[i]) for i in range(width)]
        if any(cells) or number == row:
            rows.append({"n": number, "cells": cells, "hit": number == row})
    return {"type": "excel", "file": Path(path).name, "sheet": sheet_name, "row": row,
            "headers": headers, "rows": rows}


def docx_view(path: str, location: str = "") -> dict:
    """Показ фрагмента Word (.docx): абзацы и таблицы с подсветкой нужного места."""
    doc = read_docx_structure(Path(path))
    loc = (location or "").strip().lower()
    para_m = re.search(r"para[:\s]*(\d+)", loc)
    tbl_m = re.search(r"table[:\s]*(\d+)", loc)
    row_m = re.search(r"row[:\s]*(\d+)", loc)

    if tbl_m and doc.tables:
        t_idx = min(int(tbl_m.group(1)), len(doc.tables) - 1)
        tbl = doc.tables[t_idx]
        target_row = int(row_m.group(1)) if row_m else 1
        rows = [
            {"n": r["row"], "cells": r["cells"][:12], "hit": r["row"] == target_row}
            for r in tbl.rows[:60]
        ]
        headers = tbl.headers[:12] or [f"Кол. {i}" for i in range(1, max((len(r["cells"]) for r in rows), default=1) + 1)]
        return {
            "type": "excel",
            "file": doc.name,
            "sheet": tbl.title,
            "row": target_row,
            "headers": headers,
            "rows": rows,
        }

    hit_para = int(para_m.group(1)) if para_m else -1
    blocks = [
        {"n": idx, "location": b.location, "text": b.text, "hit": idx == hit_para}
        for idx, b in enumerate(doc.blocks[:80], start=1)
    ]
    return {"type": "docx", "file": doc.name, "location": location or "Текст документа", "blocks": blocks}
