"""Тесты универсального режима v2.0: DocStore, Sandbox, Verifier, UniversalAgent, Session, Preview, Report."""
from __future__ import annotations

import json
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

import openpyxl
import pytest

from sverka.api import Api
from sverka.docstore import DocStore
from sverka.preview import docx_view, generic_excel_view
from sverka.report import build_universal
from sverka.sandbox import run_analysis_code
from sverka.session import UniversalSession, open_session
from sverka.storage import Storage
from sverka.universal_agent import load_relevant_skills, run_universal_analysis
from sverka.verifier import verify_report


def _make_xlsx(path: Path, sheet: str, rows: list[list]) -> Path:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet
    for r in rows:
        ws.append(r)
    wb.save(path)
    return path


def _make_docx(path: Path, paragraphs: list[str], tables: list[list[list[str]]]) -> Path:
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
    parts = [f"<w:p><w:r><w:t>{escape(p)}</w:t></w:r></w:p>" for p in paragraphs]
    for tbl in tables:
        trs = "".join(
            "<w:tr>" + "".join(f"<w:tc><w:p><w:r><w:t>{escape(str(c))}</w:t></w:r></w:p></w:tc>" for c in row) + "</w:tr>"
            for row in tbl
        )
        parts.append(f"<w:tbl>{trs}</w:tbl>")
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{''.join(parts)}</w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("word/document.xml", doc_xml)
    return path


class FakeToolBackend:
    name = "FakeModel"

    def __init__(self, script: list[dict]):
        self.script = list(script)
        self.calls = 0

    def step(self, messages):
        item = self.script[self.calls]
        self.calls += 1
        return {
            "tokens": 100,
            "assistant_message": {"role": "assistant", "content": ""},
            "tool_call": item,
            "text": "",
        }

    def tool_result_message(self, call_id, name, content):
        return {"role": "function", "name": name, "content": content}


def test_docstore_docx_and_excel(tmp_path):
    xl = _make_xlsx(tmp_path / "kp.xlsx", "Прайс", [
        ["Позиция", "Ед.", "Цена"],
        ["Кабель ВВГ 3х2,5", "м", 85],
    ])
    dx = _make_docx(
        tmp_path / "exp.docx",
        ["Заключение по фасаду", "Применена керамическая плитка"],
        [[["Акт", "Сумма"], ["Акт № 5", "5 824 358,96"]]],
    )
    store = DocStore([xl, dx])
    ws = store.inspect_workspace()
    assert len(ws["files"]) == 2
    assert ws["files"][1]["has_both_text_and_tables"] is True

    # Непрочитанные части до чтения
    assert len(store.uncovered_parts()) >= 2

    # Чтение DOCX через location='all' сразу читает и текст, и таблицу
    frag = store.read_fragment("F2", "all")
    assert len(frag["blocks"]) == 2
    assert len(frag["tables"]) == 1
    assert not any(u["file_id"] == "F2" for u in store.uncovered_parts())

    # Поиск и верификация цитаты
    found = store.search_documents("керамическая")
    assert found["matches"] and found["matches"][0]["file_id"] == "F2"
    ok, _ = store.verify_evidence("F2", "para:2", "керамическая плитка")
    assert ok is True
    bad, _ = store.verify_evidence("F2", "para:2", "выдуманная строка 99999")
    assert bad is False


def test_sandbox_security_and_calc():
    data = {"F1": {"tables": [{"rows": [{"row": 2, "cells": ["10", "25"]}]}]}}
    res = run_analysis_code(
        "from decimal import Decimal\nimport math\nvals = [Decimal(c) for c in DATA['F1']['tables'][0]['rows'][0]['cells']]\nresult = str(sum(vals))\nprint(result)",
        data,
    )
    assert res["ok"] is True
    assert res["result"] == "35"

    # Запрещённый импорт
    blocked = run_analysis_code("import os\nprint(os.getcwd())", data)
    assert blocked["ok"] is False
    assert "запрещён" in blocked["error"].lower()

    # Запрещённый dunder
    dunder = run_analysis_code("x = ().__class__.__bases__", data)
    assert dunder["ok"] is False


def test_verifier_downgrades_unverified(tmp_path):
    xl = _make_xlsx(tmp_path / "a.xlsx", "Лист1", [["Товар", "Цена"], ["Автомат C16", 198]])
    store = DocStore([xl])
    rep = verify_report({
        "summary": "Итог",
        "findings": [
            {
                "status": "diff",
                "title": "Подтверждённая",
                "details": "Цена 198",
                "evidence": [{"file_id": "F1", "location": "sheet:Лист1:row:2", "quote": "Автомат C16 198"}],
            },
            {
                "status": "diff",
                "title": "Выдуманная",
                "details": "Цена 9999",
                "evidence": [{"file_id": "F1", "location": "sheet:Лист1:row:2", "quote": "Выдуманный щит 9999"}],
            },
        ],
    }, store)
    assert rep["findings"][0]["status"] == "diff"
    assert rep["findings"][0]["verified"] is True
    assert rep["findings"][1]["status"] == "manual"
    assert rep["findings"][1]["verified"] is False
    assert rep["verification_stats"]["downgraded_to_manual"] == 1


def test_universal_agent_coverage_reminder_and_session(tmp_path):
    dx = _make_docx(
        tmp_path / "doc.docx",
        ["Итого: 32 009,96 руб."],
        [[["Этап", "Сумма"], ["Итого", "32 009 045,69"]]],
    )
    store = DocStore([dx])
    backend = FakeToolBackend([
        {"id": "1", "name": "inspect_workspace", "arguments": {}},
        # Пытается сдать отчёт не прочитав файл -> получит coverage_check
        {"id": "2", "name": "emit_report", "arguments": {"summary": "Рано", "findings": []}},
        {"id": "3", "name": "read_fragment", "arguments": {"file_id": "F1", "location": "all"}},
        {
            "id": "4",
            "name": "emit_report",
            "arguments": {
                "summary": "Найдено расхождение",
                "findings": [{
                    "status": "diff",
                    "title": "Итог не сходится",
                    "details": "32 009,96 vs 32 009 045,69",
                    "evidence": [
                        {"file_id": "F1", "location": "para:1", "quote": "32 009,96"},
                        {"file_id": "F1", "location": "table:0:row:2", "quote": "32 009 045,69"},
                    ],
                }],
            },
        },
    ])
    storage = Storage(str(tmp_path / "store"))
    session = UniversalSession.create(
        storage,
        [str(dx)],
        "Проверь противоречия в заключении",
        "Тест DOCX",
        {},
        backend=backend,
    )
    view = session.view()
    assert view["kind"] == "universal"
    assert any(t["action"] == "coverage_check" for t in view["trace"])
    assert view["counts"]["diff"] == 1
    assert view["findings"][0]["verified"] is True

    # Проверяем переоткрытие из истории, решение, превью и экспорт Excel
    reopened = open_session(storage, storage.load(view["id"]))
    assert isinstance(reopened, UniversalSession)
    reopened.decide_finding(view["findings"][0]["id"], "match", "Проверено вручную")
    assert reopened.view()["counts"]["match"] == 1

    pv_para = reopened.source_view("F1", "para:1")
    assert pv_para["type"] == "docx" and pv_para["blocks"][0]["hit"] is True
    pv_tbl = reopened.source_view("F1", "table:0:row:2")
    assert pv_tbl["type"] == "excel" and pv_tbl["rows"][1]["hit"] is True

    out_xlsx = tmp_path / "out.xlsx"
    build_universal(str(out_xlsx), reopened.record)
    assert out_xlsx.is_file() and out_xlsx.stat().st_size > 1000


def test_skills_and_api_universal_files(tmp_path):
    assert "бухта 100 м" in load_relevant_skills("Найди позиции подешевле среди КП").lower()
    xl = _make_xlsx(tmp_path / "t.xlsx", "Лист1", [["А", "Б"], [1, 2]])
    api = Api(Storage(str(tmp_path / "home")))
    res = api.add_universal_file(str(xl))
    assert res["ok"] is True and len(res["data"]) == 1
    pv = generic_excel_view(str(xl), "Лист1", 2)
    assert pv["type"] == "excel" and any(r["hit"] for r in pv["rows"])
    dx = _make_docx(tmp_path / "d.docx", ["Текст 1"], [])
    dv = docx_view(str(dx), "para:1")
    assert dv["type"] == "docx" and dv["blocks"][0]["hit"] is True


def test_forced_finalization_and_output_formats(tmp_path):
    xl = _make_xlsx(tmp_path / "m.xlsx", "Лист1", [["Позиция", "Объём"], ["Фасад", 125]])
    store = DocStore([xl])

    class ForcedFinalizeBackend:
        name = "ForcedFake"

        def __init__(self):
            self.forced_seen = False

        def step(self, messages, force_tool=None):
            if force_tool == "emit_report":
                self.forced_seen = True
                return {
                    "tokens": 50,
                    "assistant_message": {"role": "assistant", "content": ""},
                    "tool_call": {
                        "id": "final",
                        "name": "emit_report",
                        "arguments": {
                            "summary": "Итоговый прирост 125 м2.",
                            "recommended_view": "chat",
                            "answer_text": "Добавлена позиция Фасад (125 м2).",
                            "kpi": [{"label": "Прирост фасада", "value": "125 м2"}],
                            "findings": [{
                                "status": "info",
                                "title": "Фасад",
                                "details": "Объём 125 м2",
                                "evidence": [{"file_id": "F1", "location": "sheet:Лист1:row:2", "quote": "Фасад 125"}],
                            }],
                        },
                    },
                    "text": "",
                }
            return {
                "tokens": 20,
                "assistant_message": {"role": "assistant", "content": ""},
                "tool_call": {"id": "1", "name": "inspect_workspace", "arguments": {}},
                "text": "",
            }

        def tool_result_message(self, call_id, name, content):
            return {"role": "function", "name": name, "content": content}

    be = ForcedFinalizeBackend()
    res = run_universal_analysis(store, "Сколько добавится?", {}, max_steps=3, backend=be, output_format="memo")
    assert be.forced_seen is True
    rep = res["report"]
    assert rep["recommended_view"] == "memo"
    assert rep["kpi"] == [{"label": "Прирост фасада", "value": "125 м2"}]
    assert "125 м2" in rep["answer_text"]
    assert len(rep["findings"]) == 1 and rep["findings"][0]["verified"] is True


def test_editor_excel_and_docx_save_copy_without_overwriting_original(tmp_path):
    import pytest
    from sverka import editor
    from sverka.docstore import read_docx_structure
    from sverka.model import ReadError

    xl = _make_xlsx(tmp_path / "vor.xlsx", "ЭОМ", [["Наименование", "Кол-во"], ["Кабель 3x2,5", 1240]])
    dx = _make_docx(tmp_path / "note.docx", ["Старый текст 0,8 мм", "Второй абзац"], [])

    # Excel: загрузка, правка числа, защита от перезаписи оригинала, сохранение копии + Журнал правок
    ev = editor.load_editable_document(str(xl), "F1", focus_row=2)
    assert ev["type"] == "excel" and ev["editable"] is True
    assert ev["rows"][1]["cells"][1]["value"] == "1240"

    xl_edits = [{
        "id": "e1", "file_id": "F1", "kind": "excel", "sheet": "ЭОМ",
        "row": 2, "col": 2, "old_value": "1240", "new_value": "1 480", "issue_title": "Кабель",
    }]
    with pytest.raises(ReadError):
        editor.save_edited_copy(str(xl), str(xl), xl_edits)

    xl_out = tmp_path / "vor_исправлено.xlsx"
    editor.save_edited_copy(str(xl), str(xl_out), xl_edits)
    wb_orig = openpyxl.load_workbook(xl)
    assert wb_orig["ЭОМ"].cell(2, 2).value == 1240  # оригинал не тронут
    wb_orig.close()

    wb_new = openpyxl.load_workbook(xl_out)
    assert wb_new["ЭОМ"].cell(2, 2).value == 1480
    assert "Журнал правок" in wb_new.sheetnames
    wb_new.close()

    # Word: загрузка, правка абзаца, сохранение копии
    dv = editor.load_editable_document(str(dx), "F2", focus_loc="para:1")
    assert dv["type"] == "docx" and dv["paragraphs"][0]["hit"] is True
    dx_out = tmp_path / "note_исправлено.docx"
    editor.save_edited_copy(str(dx), str(dx_out), [{
        "id": "e2", "file_id": "F2", "kind": "docx", "para": 1,
        "old_value": "Старый текст 0,8 мм", "new_value": "Новый текст 1,0 мм",
    }])
    assert "Старый текст" in read_docx_structure(dx).blocks[0].text
    assert "Новый текст 1,0 мм" in read_docx_structure(dx_out).blocks[0].text


def test_session_and_api_edit_lifecycle(tmp_path):
    xl = _make_xlsx(tmp_path / "smeta.xlsx", "Лист1", [["Позиция", "Кол-во"], ["Щит ЩР-2", 2]])
    dx = _make_docx(tmp_path / "memo.docx", ["Щит ЩР-2: 3 шт."], [])
    backend = FakeToolBackend([
        {"id": "1", "name": "read_fragment", "arguments": {"file_id": "F1", "location": "all"}},
        {"id": "2", "name": "read_fragment", "arguments": {"file_id": "F2", "location": "all"}},
        {"id": "3", "name": "emit_report", "arguments": {
            "summary": "1 расхождение",
            "findings": [{
                "status": "diff", "title": "Щит ЩР-2", "details": "2 vs 3",
                "evidence": [{"file_id": "F1", "location": "sheet:Лист1:row:2", "quote": "Щит ЩР-2 2"}],
            }],
        }},
    ])
    storage = Storage(str(tmp_path / "st"))
    session = UniversalSession.create(storage, [str(xl), str(dx)], "Сверь", "Тест", {}, backend=backend)
    api = Api(storage)
    api._session = session

    fid = session.view()["findings"][0]["id"]
    doc_res = api.edit_doc("F1", "", 2, "", 1)
    assert doc_res["ok"] is True and doc_res["data"]["type"] == "excel"

    # Правка автоматически помечает находку как match (Вариант А)
    ap = api.edit_apply({
        "file_id": "F1", "kind": "excel", "sheet": "Лист1",
        "row": 2, "col": 2, "old_value": "2", "new_value": "3",
        "issue_id": fid, "issue_title": "Щит ЩР-2",
    })
    assert ap["ok"] is True
    assert ap["data"]["counts"]["match"] == 1 and ap["data"]["counts"]["diff"] == 0
    assert len(ap["data"]["edits"]) == 1
    edit_id = ap["data"]["edits"][0]["id"]

    # Сохранение 1 файла
    saved = api.edit_save(str(tmp_path / "saved_copy.xlsx"))
    assert saved["ok"] is True and len(saved["data"]) == 1

    # Откат правки восстанавливает исходный статус diff
    un = api.edit_undo(edit_id)
    assert un["ok"] is True
    assert un["data"]["counts"]["diff"] == 1 and len(un["data"]["edits"]) == 0


def _make_simple_pdf(path: Path, lines: list[str]) -> Path:
    """Создаёт минимальный валидный PDF с текстовыми строками (ASCII) для тестов."""
    stream_lines = ["BT", "/F1 12 Tf", "50 750 Td", "18 TL"]
    for i, ln in enumerate(lines):
        esc = ln.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream_lines.append(f"({esc}) Tj" if i == 0 else f"T* ({esc}) Tj")
    stream_lines.append("ET")
    stream = "\n".join(stream_lines).encode("latin-1")
    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >> endobj\n",
        b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        f"5 0 obj << /Length {len(stream)} >> stream\n".encode("ascii") + stream + b"\nendstream endobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(f"trailer << /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii"))
    path.write_bytes(bytes(out))
    return path


def test_editor_excel_smart_headers_and_hidden_empty_cols(tmp_path):
    """Шапка в глубине листа (как в ГРАНД-Смете) находится автоматически, а пустые столбцы скрываются с сохранением индексов."""
    import openpyxl
    from sverka import editor

    rows = [
        ["Локальный сметный расчёт", None, None, None, None, None],
        [None, None, None, None, None, None],
        ["№ п/п", "Обоснование", "Наименование работ", None, None, "Количество"],
        ["1", "2", "3", None, None, "4"],
        ["1", "ФСБЦ-01", "Кабель ВВГнг 3x2.5", None, None, 150],
        ["2", "ФСБЦ-02", "Щит ЩРНМ-4", None, None, 2],
    ]
    xl = _make_xlsx(tmp_path / "grand.xlsx", "Смета", rows)
    view = editor.load_editable_document(str(xl), "F1", focus_loc="стр. 6")
    assert view["headers"] == ["№ п/п", "Обоснование", "Наименование работ", "Количество"]
    hit_row = next(r for r in view["rows"] if r["hit"])
    assert hit_row["n"] == 6
    # Истинный 1-based индекс колонки "Количество" — 6 (колонки 4 и 5 скрыты, но адресация точная)
    qty_cell = hit_row["cells"][-1]
    assert qty_cell["col"] == 6 and qty_cell["value"] == "2"

    out = tmp_path / "grand_fixed.xlsx"
    editor.save_edited_copy(str(xl), str(out), [{
        "kind": "excel", "sheet": "Смета", "row": 6, "col": 6,
        "old_value": "2", "new_value": "4", "issue_title": "ЩРНМ-4",
    }])
    wb = openpyxl.load_workbook(out)
    assert wb["Смета"].cell(6, 6).value == 4
    wb.close()


def test_editor_pdf_dual_mode_and_save_copy(tmp_path):
    """PDF открывается в режиме текста и картинки с подсветкой цитаты, а правки сохраняются в .docx копию."""
    from sverka import editor
    from sverka.docstore import read_docx_structure

    pdf = _make_simple_pdf(tmp_path / "spec.pdf", [
        "Specification Section 1",
        "Cable VVGng 3x2.5 qty 500 m",
        "Panel ShRNM-4 IP31 qty 2 pcs",
    ])
    v_txt = editor.load_editable_document(str(pdf), "P1", page=1, pdf_mode="table", quote="Panel ShRNM-4")
    assert v_txt["type"] == "pdf" and v_txt["pdf_mode"] == "table" and v_txt["pdf_content"] == "text"
    assert any(p["hit"] for p in v_txt["paragraphs"])

    v_img = editor.load_editable_document(str(pdf), "P1", page=1, pdf_mode="image", quote="Panel ShRNM-4")
    assert v_img["type"] == "pdf" and v_img["pdf_mode"] == "image"
    assert v_img["boxes_count"] >= 1 and v_img["image"].startswith("data:image/png;base64,")

    out_docx = tmp_path / "spec_fixed.docx"
    editor.save_edited_copy(str(pdf), str(out_docx), [{
        "kind": "pdf_para", "page": 1, "para": 1,
        "old_value": "Specification Section 1", "new_value": "Updated Section 1", "issue_title": "PDF",
    }])
    assert "Updated Section 1" in read_docx_structure(out_docx).blocks[2].text


def test_editor_skips_empty_first_sheet_and_verifier_handles_absence_ref(tmp_path):
    """Пустой первый лист пропускается в редакторе; ссылка на отсутствие в одном файле не понижает diff в manual."""
    import openpyxl
    from sverka import editor
    from sverka.docstore import DocStore
    from sverka.verifier import verify_report

    wb = openpyxl.Workbook()
    ws0 = wb.active
    ws0.title = "Пустой"
    ws1 = wb.create_sheet("Данные")
    ws1.append(["№ п/п", "Наименование", "Кол-во"])
    ws1.append([1, "Шумоглушитель ГТП 400х250", 2])
    xl = tmp_path / "empty_first.xlsx"
    wb.save(xl)
    wb.close()

    view = editor.load_editable_document(str(xl), "F1")
    assert view["sheet"] == "Данные" and len(view["rows"]) == 2

    dx = _make_docx(tmp_path / "spec.docx", ["Требуется шумоглушитель ГТП 400х250 — 2 шт."], [])
    store = DocStore([str(xl), str(dx)])
    rep = {
        "summary": "1 пропуск",
        "findings": [{
            "status": "diff",
            "title": "Шумоглушитель ГТП 400х250",
            "details": "Отсутствует в ВОР",
            "evidence": [
                {"file_id": "F1", "location": "sheet:Данные", "quote": "отсутствует в листе"},
                {"file_id": "F2", "location": "para:1", "quote": "шумоглушитель ГТП 400х250"},
            ],
        }],
    }
    verified = verify_report(rep, store)
    assert verified["findings"][0]["status"] == "diff"
    assert verified["findings"][0]["verified"] is True
    assert verified["verification_stats"]["downgraded_to_manual"] == 0


def test_editor_long_docx_window_and_excel_range_meta(tmp_path):
    """Длинный Word центрируется на целевом абзаце (>150), Excel отдаёт границы окна."""
    from sverka import editor

    paras = [f"Пункт договора {i}. Условия поставки." for i in range(1, 201)]
    paras[179] = "Пункт договора 180. Гарантийный срок составляет 60 месяцев."
    dx = _make_docx(tmp_path / "long_contract.docx", paras, [])

    view = editor.load_editable_document(str(dx), "F1", focus_loc="para:180")
    assert view["total_paras"] == 200
    assert view["start_para"] > 1
    hit_nums = [p["n"] for p in view["paragraphs"] if p["hit"]]
    assert hit_nums == [180]

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["№ п/п", "Наименование", "Кол-во"])
    for i in range(1, 251):
        ws.append([i, f"Позиция {i}", i * 2])
    xl = tmp_path / "long_est.xlsx"
    wb.save(xl)
    wb.close()

    ev = editor.load_editable_document(str(xl), "F2", focus_row=180)
    assert ev["total_rows"] == 251
    assert ev["start_row"] > 1 and ev["end_row"] < 251
    assert any(r["n"] == 180 and r["hit"] for r in ev["rows"])


def test_api_drop_feedback_and_cancel_check(tmp_path):
    """_on_drop фиксирует добавленные, дубликаты и неподдерживаемые файлы; cancel_check сбрасывает running."""
    from sverka.api import Api
    from sverka.storage import Storage

    api = Api(Storage(tmp_path / "data"))
    dx = _make_docx(tmp_path / "doc.docx", ["Текст"], [])
    bad = tmp_path / "photo.jpg"
    bad.write_bytes(b"fake")

    api._on_drop({"dataTransfer": {"files": [{"pywebviewFullPath": str(dx), "name": "doc.docx"}]}})
    f1 = api.files()["data"]
    assert f1["drop_note"]["added"] == 1
    assert f1["drop_note"]["rejected"] == []

    api._on_drop({"dataTransfer": {"files": [{"pywebviewFullPath": str(dx), "name": "doc.docx"}]}})
    f2 = api.files()["data"]
    assert f2["drop_note"]["duplicates"] == ["doc.docx"]

    api._on_drop({"dataTransfer": {"files": [{"pywebviewFullPath": str(bad), "name": "photo.jpg"}]}})
    f3 = api.files()["data"]
    assert f3["drop_note"]["rejected"] == ["photo.jpg"]

    api._progress = {"running": True, "stage": "Тест", "percent": 30, "error": ""}
    res = api.cancel_check()["data"]
    assert res["running"] is False
    assert "отменена" in res["error"].lower()


def test_chat_source_snippets_finds_unreported_contract_clause(tmp_path):
    """Поиск в чате находит пункты исходного документа, даже если их не было в итоговом отчёте."""
    from sverka.universal_agent import _chat_source_snippets

    dx = _make_docx(
        tmp_path / "dogovor.docx",
        [
            "1. Предмет договора: поставка оборудования.",
            "7.4. Гарантийный срок на выполненные работы составляет 36 месяцев с даты акта.",
        ],
        [],
    )
    rec = {
        "universal_files": [{"id": "F1", "name": "dogovor.docx", "path": str(dx)}],
        "universal_report": {"summary": "Найдено 1 расхождение по сумме", "findings": []},
    }
    snippets = _chat_source_snippets(rec, "Какой гарантийный срок в договоре?")
    assert snippets
    assert any("36 месяцев" in s["snippet"] for s in snippets)


def test_gigachat_ultra_default_clean_key_and_no_eom_tool(tmp_path):
    """По умолчанию GigaChat-3-Ultra, ключ чистится от 'Basic ' и пробелов, а run_eom_reconciliation удалён."""
    from sverka import gigachat
    from sverka.api import Api
    from sverka.storage import Storage
    from sverka.universal_agent import FUNCTIONS, _compact_messages

    assert gigachat.DEFAULT_MODEL == "GigaChat-3-Ultra"
    assert gigachat.clean_key("  Basic  abc123\n456  ") == "abc123456"
    assert "run_eom_reconciliation" not in [f["name"] for f in FUNCTIONS]

    storage = Storage(str(tmp_path / "st"))
    api = Api(storage)
    assert storage.settings()["provider"] == "gigachat"
    assert storage.settings()["gigachat_model"] == "GigaChat-3-Ultra"
    assert api.open_url("https://evil.example.com/")["ok"] is False

    # Компактизация длинной истории инструментов удерживает размер ниже лимита
    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "task"},
        {"role": "function", "name": "read_fragment", "content": "x" * 30000},
        {"role": "function", "name": "read_fragment", "content": "y" * 30000},
        {"role": "assistant", "content": "ok1"},
        {"role": "user", "content": "u1"},
        {"role": "assistant", "content": "ok2"},
        {"role": "user", "content": "u2"},
    ]
    compacted = _compact_messages(msgs, max_total_chars=10000)
    assert len(compacted[2]["content"]) < 2000
    assert "compacted" in compacted[2]["content"]


def test_universal_recovery_when_late_step_fails(tmp_path):
    """Если на позднем шаге API упало, агент собирает отчёт из уже выполненных расчётов."""
    from sverka import agent
    from sverka.docstore import DocStore
    from sverka.universal_agent import run_universal_analysis

    xl = _make_xlsx(tmp_path / "smeta.xlsx", "Лист1", [["Наименование", "Кол-во"], ["Щит ЩР-1", 5]])
    store = DocStore([xl])

    class FlakyBackend:
        name = "FakeGigaChat"

        def __init__(self):
            self.calls = 0

        def step(self, messages, force_tool=None):
            self.calls += 1
            if self.calls == 1:
                return {"tokens": 10, "assistant_message": {"role": "assistant", "content": ""},
                        "tool_call": {"id": "1", "name": "inspect_workspace", "arguments": {}}, "text": ""}
            if self.calls == 2:
                return {"tokens": 10, "assistant_message": {"role": "assistant", "content": ""},
                        "tool_call": {"id": "2", "name": "run_analysis_code",
                                      "arguments": {"code": "print('Щит ЩР-1: 5 шт')"}}, "text": ""}
            if self.calls == 3:
                raise agent.AgentError("GigaChat вернул ошибку HTTP 400.")
            return {
                "tokens": 10,
                "assistant_message": {"role": "assistant", "content": ""},
                "tool_call": {
                    "id": "4",
                    "name": "emit_report",
                    "arguments": {
                        "summary": "Щит ЩР-1 в количестве 5 шт.",
                        "recommended_view": "memo",
                        "answer_text": "Найдена позиция Щит ЩР-1 — 5 шт.",
                        "kpi": [{"label": "Щиты", "value": "5 шт"}],
                        "findings": [{
                            "status": "info", "title": "Щит ЩР-1", "details": "5 шт",
                            "evidence": [{"file_id": "F1", "location": "sheet:Лист1:row:2", "quote": "Щит ЩР-1 5"}],
                        }],
                    },
                },
                "text": "",
            }

        def tool_result_message(self, call_id, name, content):
            return {"role": "function", "name": name, "content": content}

    res = run_universal_analysis(store, "Сколько щитов?", {}, backend=FlakyBackend())
    assert "Щит ЩР-1" in res["report"]["summary"]
    assert not res["report"]["coverage"]["complete"]
    assert len(res["report"]["findings"]) == 1


def test_sandbox_reconcile_items_and_helpers():
    """Встроенные хелперы песочницы сопоставляют позиции, приводят единицы и ловят расхождения."""
    from sverka.sandbox import run_analysis_code

    data = {
        "F1": {
            "parsed_items": [
                {"name": "Кабель ППГ-Пнг(А)-HF 3х2,5", "unit": "м", "qty": "500", "location": "page:1"},
                {"name": "Выключатель ДИФ-103 16А", "unit": "шт", "qty": "6", "location": "page:2"},
                {"name": "Заглушка ЗП-101", "unit": "шт", "qty": "2", "location": "page:3"},
            ]
        },
        "F2": {
            "parsed_items": [
                {"name": "Кабель силовой ППГ-Пнг(А)-HF 3х2,5ок", "unit": "100 м", "qty": "5.1", "location": "sheet:S:row:10"},
                {"name": "Дифференциальный выключатель ДИФ-103 16А DEKraft", "unit": "шт", "qty": "9", "location": "sheet:S:row:20"},
            ]
        },
    }
    res = run_analysis_code('result = reconcile_items(DATA["F1"]["parsed_items"], DATA["F2"]["parsed_items"])', data)
    assert res["ok"] is True
    c = res["result"]["counts"]
    assert c["matched"] == 1
    assert c["qty_diffs"] == 1
    assert c["only_in_first"] == 1


def test_sandbox_reconcile_1to1_grouping_and_amp_guard():
    """reconcile_items суммирует дубли (6+3=9) и не склеивает автоматы разных номиналов (1P 10A vs 1P 25A)."""
    from sverka.sandbox import run_analysis_code

    data = {
        "F1": {
            "parsed_items": [
                {"name": "Дифференциальный автомат ДИФ-103 2P 16А", "unit": "шт", "qty": "6", "location": "page:2"},
                {"name": "Дифференциальный автомат ДИФ-103 2P 16А", "unit": "шт", "qty": "3", "location": "page:3"},
                {"name": "Автоматический выключатель ВА-101 1P 10A", "unit": "шт", "qty": "5", "location": "page:2"},
                {"name": "Автоматический выключатель ВА-101 1P 25A", "unit": "шт", "qty": "1", "location": "page:2"},
            ]
        },
        "F2": {
            "parsed_items": [
                {"name": "Автомат дифференциальный ДИФ-103 2P 16A DEKraft", "unit": "шт", "qty": "9", "location": "sheet:S:row:597"},
                {"name": "Выключатель автоматический ВА-101 1P 25A DEKraft", "unit": "шт", "qty": "1", "location": "sheet:S:row:582"},
            ]
        },
    }
    res = run_analysis_code('result = reconcile_items(DATA["F1"]["parsed_items"], DATA["F2"]["parsed_items"])', data)
    assert res["ok"] is True
    c = res["result"]["counts"]
    assert c["matched"] == 2  # ДИФ-103 (6+3 == 9) и ВА-101 1P 25A (1 == 1)
    assert c["qty_diffs"] == 0
    assert c["only_in_first"] == 1  # ВА-101 1P 10A не склеился с 25A


def test_collapsed_findings_guard_and_canonical_merge():
    """Анти-свёртывание ловит '(примеры)' и 'manual' на совпадениях, а _merge_canonical_findings страхует от потерь."""
    from sverka.universal_agent import _has_collapsed_findings, _merge_canonical_findings

    assert _has_collapsed_findings([{"status": "info", "title": "Только в спецификации (примеры)"}]) is not None
    assert _has_collapsed_findings([{"status": "manual", "title": "Совпавшие позиции"}]) is not None
    assert _has_collapsed_findings([{"status": "match", "title": "Кабель ВВГнг 3x2.5"}]) is None

    canon = [
        {"status": "diff", "title": "ЩРНМ-4", "details": "800x600 vs 800x650", "evidence": []},
        {"status": "manual", "title": "СМК 222-413", "details": "проверить", "evidence": []},
    ]
    merged = _merge_canonical_findings([{"status": "info", "title": "Только в спецификации (примеры)"}], canon)
    assert len(merged) == 2
    assert merged[0]["title"] == "ЩРНМ-4"


def _coverage_pdf(path, pages, drawing=False):
    """PDF с таблицами, текстовым слоем и необязательной страницей с чертежом."""
    chars = sorted({ch for page in pages for row in page for value in row for ch in str(value)})
    codes = {ch: i for i, ch in enumerate(chars, 1)}
    cmap = ("begincmap\n1 begincodespacerange\n<00> <ff>\nendcodespacerange\n"
            + f"{len(chars)} beginbfchar\n"
            + "\n".join(f"<{codes[ch]:02x}> <{ord(ch):04x}>" for ch in chars)
            + "\nendbfchar\nendcmap")

    def stream(content):
        content = content.encode("ascii")
        return f"<< /Length {len(content)} >>\nstream\n".encode() + content + b"\nendstream"

    contents = []
    for rows in pages:
        x = (25, 75, 315, 405, 450, 540)
        y = 760
        commands = [f"{left} {y} m {left} {y - 18 * len(rows)} l S" for left in x]
        for index, row in enumerate(rows):
            top = y - index * 18
            commands.append(f"{x[0]} {top} m {x[-1]} {top} l S")
            for col, value in enumerate(row):
                encoded = bytes(codes[ch] for ch in str(value)).hex()
                commands.append(f"BT /F1 7 Tf {x[col] + 4} {top - 11} Td <{encoded}> Tj ET")
        bottom = y - 18 * len(rows)
        commands.append(f"{x[0]} {bottom} m {x[-1]} {bottom} l S")
        contents.append("\n".join(commands))
    if drawing:
        contents.append("25 25 340 530 re S\n80 80 100 110 re S")
    ids = [5 + 2 * i for i in range(len(contents))]
    kids = " ".join(f"{num} 0 R" for num in ids)
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {len(ids)} >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /ToUnicode 4 0 R >>",
        stream(cmap),
    ]
    for num, content in zip(ids, contents):
        objects.extend([
            (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
             f"/Resources << /Font << /F1 3 0 R >> >> /Contents {num + 1} 0 R >>").encode(),
            stream(content),
        ])
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for index, obj in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(f"{index} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = len(pdf)
    pdf.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        pdf.extend(f"{offset:010d} 00000 n \n".encode())
    pdf.extend(f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    path.write_bytes(pdf)
    return path


class _CoverageBackend:
    name = "fake"

    def __init__(self, steps):
        self.steps = iter(steps)

    def step(self, messages, force_tool=None):
        from sverka.agent import AgentError

        step = next(self.steps, None)
        if step is None:
            raise AgentError("Тестовый сбой связи")
        name, args = step
        return {"tokens": 0, "assistant_message": {"role": "assistant", "content": ""},
                "tool_call": {"id": "test", "name": name, "arguments": args}, "text": ""}

    def tool_result_message(self, call_id, name, content):
        return {"role": "function", "name": name, "content": content}


def test_coverage_counts_delivered_rows_and_every_pdf_page(tmp_path):
    sheet = _make_xlsx(tmp_path / "rows.xlsx", "Items", [[i, "Позиция"] for i in range(1, 201)])
    pdf = _coverage_pdf(tmp_path / "pages.pdf", [[["1"]], [["2"]], [["3"]]], drawing=True)
    emit = ("emit_report", {"summary": "Проверка", "findings": []})
    first = ("read_fragment", {"file_id": "F1", "location": "all"})
    tail = ("read_fragment", {"file_id": "F1", "location": "sheet:Items", "start": 181})
    keys = ("run_analysis_code", {"code": "result = list(DATA.keys())"})
    for steps, expected in [([first], (51, 200)), ([tail], (1, 180)), ([keys], (1, 200)),
                            ([first, tail], (51, 180))]:
        res = run_universal_analysis(DocStore([sheet]), "Проверь строки", {},
                                     backend=_CoverageBackend(steps + [emit, emit]))
        coverage = res["report"]["coverage"]
        assert not coverage["complete"]
        assert [(gap["start"], gap["end"]) for gap in coverage["uncovered"]] == [expected]

    store = DocStore([pdf])
    for page in (1, 3):
        store.read_fragment("F1", f"page:{page}")
    gaps = {(part["location"], part["kind"]) for part in store.uncovered_parts()}
    assert ("page:2", "text") in gaps
    assert ("page:4", "graphic") in gaps


def test_two_real_pairs_keep_last_difference_matches_and_graphic_gap(tmp_path):
    headers = ["№", "Наименование", "Код", "Ед.", "Количество"]

    def pair(stem, count, change, drawing=False):
        rows = [[i, f"Светильник {stem}{i:05d}", f"{stem}{i:05d}", "шт", 1]
                for i in range(1, count + 1)]
        sheet = _make_xlsx(tmp_path / f"{stem}.xlsx", "Items", [[*headers[:2], "Обоснование", *headers[3:]], *rows])
        rows[change - 1][-1] = 5
        chunks = [[headers, *rows[i:i + 30]] for i in range(0, len(rows), 30)]
        return sheet, _coverage_pdf(tmp_path / f"{stem}.pdf", chunks, drawing=drawing)

    paths = [*pair("AB", 200, 196, True), *pair("CD", 16, 3)]
    steps = [
        ("reconcile_estimate_spec", {"est_file_id": "F1", "spec_file_id": "F2"}),
        ("reconcile_estimate_spec", {"est_file_id": "F3", "spec_file_id": "F4"}),
    ]
    emit = ("emit_report", {"summary": "Сверка", "findings": []})
    report = run_universal_analysis(DocStore(paths), "Сверь позиции", {},
                                    backend=_CoverageBackend(steps + [emit, emit]))["report"]
    diffs = [f for f in report["findings"] if f["status"] == "diff"]
    assert len(diffs) == 2
    assert sum(f["status"] == "match" for f in report["findings"]) == 214, report["findings"][:1]
    refs = {(e["file_id"], e["location"]) for f in diffs for e in f["evidence"]}
    assert refs == {("F1", "sheet:Items:row:197"), ("F2", "page:7"),
                    ("F3", "sheet:Items:row:4"), ("F4", "page:1")}
    assert not report["coverage"]["complete"]
    gaps = report["coverage"]["uncovered"]
    assert [(p["file_id"], p["location"], p["kind"]) for p in gaps] == [("F2", "page:8", "graphic")]

    recovered = run_universal_analysis(DocStore(paths), "Сверь позиции", {},
                                       backend=_CoverageBackend(steps[:1]))["report"]
    assert not recovered["coverage"]["complete"]
    assert any(f["status"] == "diff" for f in recovered["findings"])
    assert {p["file_id"] for p in recovered["coverage"]["uncovered"]} == {"F2", "F3", "F4"}

    complete = run_universal_analysis(
        DocStore(paths[2:]), "Сверь позиции", {}, backend=_CoverageBackend([steps[0], emit])
    )["report"]
    assert complete["coverage"] == {"complete": True, "uncovered": []}


def test_fragment_preview_preserves_cursor_and_records_only_delivered_rows(tmp_path):
    from sverka.universal_agent import _fit_fragment
    import json

    sheet = _make_xlsx(tmp_path / "wide.xlsx", "Items", [[str(i) * 1200] for i in range(10, 30)])
    store = DocStore([sheet])
    fragment = store.read_fragment("F1", "all", track=False)
    delivered = json.loads(_fit_fragment(fragment))
    store.record_fragment(delivered)
    count = len(delivered["rows"])
    assert 0 < count < 20
    assert delivered["next_start"] == count + 1
    assert [(gap["start"], gap["end"]) for gap in store.uncovered_parts()] == [(count + 1, 20)]


def test_sandbox_saves_all_unmatched_rows_with_source_ids():
    from sverka.sandbox import run_analysis_code

    rows = [{"name": f"Автомат {16 + i}А", "unit": "шт", "qty": "1",
             "location": f"sheet:Items:row:{i + 2}"} for i in range(55)]
    output = run_analysis_code('result = reconcile_items(DATA["F1"], [], first_file_id="F1", second_file_id="F2")',
                               {"F1": rows})
    result = output["result"]
    assert len(result["only_in_first"]) == len(result["findings"]) == 55
    assert result["findings"][-1]["evidence"][0]["location"] == "sheet:Items:row:56"


def test_sandbox_tracks_actual_rows_and_full_vs_partial_progress(tmp_path):
    """Песочница учитывает только реально прочитанные строки: срез [:50] оставляет 51–200, полный проход закрывает всё."""
    sheet = _make_xlsx(tmp_path / "rows200.xlsx", "Items", [[i, f"Позиция {i}"] for i in range(1, 201)])
    emit = ("emit_report", {"summary": "Анализ", "findings": []})

    stages_partial = []
    partial_code = ("run_analysis_code", {"code": 'result = len([r["row"] for r in DATA["F1"]["tables"][0]["rows"][:50]])'})
    res_partial = run_universal_analysis(
        DocStore([sheet]), "Проверь строки", {},
        progress=lambda st, p: stages_partial.append(st),
        backend=_CoverageBackend([partial_code, emit, emit]),
    )
    assert not res_partial["report"]["coverage"]["complete"]
    assert [(g["start"], g["end"]) for g in res_partial["report"]["coverage"]["uncovered"]] == [(51, 200)]
    assert stages_partial[-1] == "Проверка частичная"

    stages_full = []
    full_code = ("run_analysis_code", {"code": 'result = sum(1 for r in DATA["F1"]["tables"][0]["rows"])'})
    res_full = run_universal_analysis(
        DocStore([sheet]), "Проверь строки", {},
        progress=lambda st, p: stages_full.append(st),
        backend=_CoverageBackend([full_code, emit]),
    )
    assert res_full["report"]["coverage"] == {"complete": True, "uncovered": []}
    assert stages_full[-1] == "Готово"


def test_graphic_page_reason_and_complete_after_graphic_check(tmp_path):
    """Непроверенная схема даёт «Проверка частичная» с номером страницы и причиной; после record_graphic_check — «Готово»."""
    pdf = _coverage_pdf(tmp_path / "scheme.pdf", [[["1", "Кабель"]]], drawing=True)
    emit = ("emit_report", {"summary": "Проверено", "findings": []})
    read_p1 = ("read_fragment", {"file_id": "F1", "location": "page:1"})

    stages1 = []
    res1 = run_universal_analysis(
        DocStore([pdf]), "Проверь документ", {},
        progress=lambda st, p: stages1.append(st),
        backend=_CoverageBackend([read_p1, emit, emit]),
    )
    assert not res1["report"]["coverage"]["complete"]
    assert stages1[-1] == "Проверка частичная"
    assert "стр. 2" in res1["report"]["summary"]
    assert "Графическая обработка недоступна" in res1["report"]["summary"]

    stages2 = []
    store2 = DocStore([pdf])
    store2.record_graphic_check("F1", [2])
    res2 = run_universal_analysis(
        store2, "Проверь документ", {},
        progress=lambda st, p: stages2.append(st),
        backend=_CoverageBackend([read_p1, emit]),
    )
    assert res2["report"]["coverage"] == {"complete": True, "uncovered": []}
    assert stages2[-1] == "Готово"



def test_cancel_does_not_save_a_finished_universal_check(tmp_path, monkeypatch):
    import threading
    from sverka import session as session_module

    doc = _make_docx(tmp_path / "contract.docx", ["Заказчик предоставляет доступ."], [])
    api = Api(Storage(tmp_path / "store"))
    assert api.add_universal_file(str(doc))["ok"]
    hashing = threading.Event()
    release = threading.Event()
    finished = threading.Event()
    original_hash = session_module.file_hash
    worker = api._run_universal

    def fake_analysis(*args, **kwargs):
        return {"report": {"coverage": {"complete": True}, "findings": []},
                "provider": "test", "elapsed_sec": 0, "total_tokens": 0, "steps": 0, "trace": []}

    def pause_before_save(path):
        hashing.set()
        if not release.wait(5):
            raise AssertionError("Проверка не получила сигнал продолжения.")
        return original_hash(path)

    def track_worker(*args):
        try:
            worker(*args)
        finally:
            finished.set()

    monkeypatch.setattr(session_module.universal_agent, "run_universal_analysis", fake_analysis)
    monkeypatch.setattr(session_module, "file_hash", pause_before_save)
    monkeypatch.setattr(api, "_run_universal", track_worker)

    assert api.start_universal("Проверь договор")["ok"]
    try:
        assert hashing.wait(5)
        assert api.cancel_check()["data"]["error"] == "Проверка отменена."
    finally:
        release.set()
    assert finished.wait(5)
    assert api.history()["data"] == []
    assert not api.report()["ok"]
    assert api.progress()["data"]["error"] == "Проверка отменена."

    finished.clear()
    assert api.start_universal("Проверь договор заново")["ok"]
    assert finished.wait(5)
    assert len(api.history()["data"]) == 1
    assert api.report()["data"]["coverage"]["complete"]
