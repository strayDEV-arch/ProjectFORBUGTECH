"""Чтение файлов, хранение, отчёт и локальная модель.

Проверки на настоящем примере заказчика пропускаются, если файлов нет рядом.
"""
import json
import shutil
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import openpyxl
import pytest
from conftest import ROOT

from sverka import agent, engine, preview
from sverka.excel_reader import read_estimate
from sverka.model import ReadError
from sverka.pdf_reader import read_spec
from sverka.session import Session
from sverka.storage import Storage

EST, SPEC, DRAWINGS = (ROOT / n for n in ("reference_estimate.xlsx", "project_specification_text.pdf",
                                          "project_drawings_reference.pdf"))
sample = pytest.mark.skipif(not (EST.exists() and SPEC.exists()), reason="нет примера документов")


def make_estimate(path):
    book = openpyxl.Workbook()
    sheet = book.active
    rows = [
        ["Основание", "Объект А"],
        ["№ п/п", "Обоснование", "Наименование работ и затрат", "Единица измерения", "Количество"],
        ["1", "2", "3", "4", "5"],
        ["Раздел 1. Монтаж"],
        ["1", "ГЭСН-1", "Прокладка кабеля", "100 м", 4],
        [None, None, "ОТ(ЗТ)", "чел.-ч", 1],
        [None, "М-1", "Дюбели", "шт", 10],
        [None, None, "Итого прямые затраты"],
        ["2", "ФСБЦ-1\nВВГ 3х2,5-0,66", "Кабель ВВГ 3х2,5-0,66", "1000 м", 0.408],
        [None, None, "Объем=(400*1,02) / 1000"],
        ["3\nО", "ТЦ-1", "Розетка 16 А", "шт", 5],
        [None, None, "Объем=2+2"],
        ["4", "ГЭСН-2", "Установка щита", "шт", 1],
        [None, None, "ОТ(ЗТ)", "чел.-ч", 1],
        ["4.1", "ФСБЦ-9\nЩРН-12", "Щит ЩРН-12", "шт", 2],
        [None, None, "Объем=1+1"],
        ["4.2", "Пр/812", "НР Электротехнические установки", "%", 98],
        [None, None, "ФОТ"],
        ["Итоги по разделу 1"],
        [None, None, "Всего", None, 999],
    ]
    for row in rows:
        sheet.append(row)
    book.save(path)


def test_estimate_reader(tmp_path):
    path = tmp_path / "s.xlsx"
    make_estimate(path)
    document = read_estimate(str(path))
    assert document.title == "Объект А"
    assert _counts(document.stats) == {"numbered": 4, "works": 2, "materials": 3, "skipped_sheets": []}
    cable, socket, board = document.items
    assert (board.pos, board.mark, str(board.qty), board.issues) == ("4.1", "ЩРН-12", "2", [])
    assert cable.mark == "ВВГ 3х2,5-0,66" and str(cable.qty) == "408" and str(cable.reserve_base) == "400"
    assert socket.ref["equipment"] and "формула" in socket.issues[0]      # 2+2 != 5
    assert [r["name"] for r in document.resources] == ["Дюбели"]


@pytest.mark.parametrize("name,content", [("a.xlsx", b"not a zip"), ("a.docx", b"x"), ("a.pdf", b"%PDF-broken")])
def test_broken_files_give_readable_error(tmp_path, name, content):
    path = tmp_path / name
    path.write_bytes(content)
    reader = read_spec if name.endswith("pdf") else read_estimate
    with pytest.raises(ReadError):
        reader(str(path))


def test_scan_pdf_goes_to_manual_review(tmp_path):
    from PIL import Image

    path = tmp_path / "scan.pdf"
    Image.new("RGB", (600, 800), "white").save(path)
    document = read_spec(str(path))
    assert not document.items and "без текстового слоя" in document.problems[0]["text"]


@sample
def test_sample_documents():
    est, spec = read_estimate(str(EST)), read_spec(str(SPEC))
    assert _counts(est.stats) == {"numbered": 70, "works": 25, "materials": 45, "skipped_sheets": []}
    assert len(spec.items) == 48 and not spec.problems
    assert not [i for i in est.items + spec.items if i.issues]
    groups = engine.run(spec, est)
    used = [u for g in groups for u in g["spec"] + g["est"]]
    assert len(used) == len(set(used)) == 93
    items = {i.uid: i for i in est.items + spec.items}
    by_spec = {items[u].pos: g for g in groups for u in g["spec"]}
    enclosure = by_spec["30"]
    assert enclosure["status"] == "diff" and "IP66 → IP31" in enclosure["short"]
    assert by_spec["46"]["short"] == by_spec["48"]["short"] == "нет в смете"
    assert all(by_spec[p]["status"] == "match" and by_spec[p]["reserve"] for p in "1234568")
    # в смете ресурс «КГ» вместо КГТП и рукав без «нг» и протяжки: решает специалист
    assert by_spec["7"]["status"] == by_spec["9"]["status"] == "manual"
    assert by_spec["16"]["status"] == by_spec["31"]["status"] == by_spec["19"]["status"] == "manual"
    # щиты сравниваются раздельно, а не общим итогом
    for here, there in (("36", "44"), ("39", "45")):
        assert by_spec[here]["id"] != by_spec[there]["id"]
        assert by_spec[here]["status"] == by_spec[there]["status"] == "match"
    # степень защиты, названная только сметой, не даёт молчаливого «Совпадает»
    assert by_spec["13"]["short"] == "не хватает данных" and "в смете IP20" in by_spec["13"]["summary"]
    assert all(by_spec[p]["status"] == "match" for p in ("27", "29", "33", "34", "37", "40", "41"))
    # марка клеммы та же, а ресурс в смете — винтовые колодки: решает специалист
    assert by_spec["10"]["status"] == by_spec["11"]["status"] == "manual"
    # цвет рамок спецификация называет, а смета нет
    assert by_spec["23"]["short"] == "не хватает данных" and "Цвет" in by_spec["23"]["summary"]
    clips = [g for g in groups if g["est"] and not g["spec"]]
    assert [items[u].pos for g in clips for u in g["est"]] == ["18"]


@sample
def test_drawings_are_rejected_as_specification():
    if DRAWINGS.exists():
        with pytest.raises(ReadError):
            read_spec(str(DRAWINGS))


@sample
def test_session_history_report_and_sources(tmp_path):
    storage = Storage(str(tmp_path / "home"))
    est_copy = tmp_path / "смета.xlsx"
    shutil.copyfile(EST, est_copy)
    session = Session.create(storage, str(SPEC), str(est_copy), "", lambda *a: None)
    assert session.record["object"] == "Учебный проект ЭОМ"

    bus = next(g for g in session.groups() if g["category"] == "bus")
    with pytest.raises(ReadError):
        session.decide({"type": "confirm", "group": bus["id"]})                 # без причины нельзя
    session.decide({"type": "confirm", "group": bus["id"], "reason": "согласовано"})
    reopened = Session(storage, storage.load(session.record["id"]))
    assert next(g for g in reopened.groups() if g["category"] == "bus")["status"] == "match"
    assert storage.list()[0]["decisions"] == 1 and len(storage.replacements()) == 1

    with pytest.raises(ReadError):
        reopened.export_estimate(str(tmp_path / "copy.xlsx"))                   # есть расхождения
    target = tmp_path / "отчёт.xlsx"
    reopened.export_report(str(target))
    book = openpyxl.load_workbook(target)
    assert book.sheetnames == ["Сводка", "Расхождения", "Проверить вручную", "Совпадает", "Исходные строки"]
    assert book["Исходные строки"].max_row == 94
    assert not [c for s in book.worksheets for row in s.iter_rows() for c in row if c.data_type == "f"]
    assert "нет в смете" in str([c.value for row in book["Расхождения"].iter_rows() for c in row])
    assert "обнаружены расхождения" in reopened.letter()

    item = reopened.est.items[0]
    view = preview.excel_view(str(est_copy), item.ref["sheet"], item.ref["row"])
    assert [r["n"] for r in view["rows"] if r["hit"]] == [item.ref["row"]]
    first = reopened.spec.items[0]
    assert preview.pdf_view(str(SPEC), first.ref["page"], [first.ref["bbox"]])["image"].startswith("data:image/png")

    moved = tmp_path / "new" / "смета.xlsx"
    moved.parent.mkdir()
    est_copy.rename(moved)
    assert reopened.check_file("est") == "missing"
    reopened.relocate("est", str(moved))
    assert reopened.check_file("est") is None
    with pytest.raises(ReadError):
        reopened.relocate("est", str(SPEC))


def test_history_id_cannot_escape_folder(tmp_path):
    with pytest.raises(ValueError):
        Storage(str(tmp_path)).load("../../secret")


def test_local_model_over_http():
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(body["response_format"]["type"])
            if body["response_format"]["type"] == "json_schema":
                self.send_response(400)
                self.end_headers()
                return
            self.send_response(200)
            self.end_headers()
            reply = {"choices": [{"message": {"content": "```json\n{\"ok\": true}\n```"}}]}
            self.wfile.write(json.dumps(reply).encode())

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        provider = agent.make_provider({"provider": "local", "local_model": "m",
                                        "local_url": f"http://127.0.0.1:{server.server_port}/v1"})
        assert provider.ask("s", "u", {"type": "object"}) == {"ok": True}
        assert seen == ["json_schema", "json_object"]
    finally:
        server.shutdown()


def test_unreachable_model_is_explained():
    provider = agent.make_provider({"provider": "local", "local_model": "m", "local_url": "http://127.0.0.1:9/v1", "timeout": 3})
    with pytest.raises(agent.AgentError, match="Нет связи"):
        provider.ask("s", "u", {})
    with pytest.raises(agent.AgentError, match="Codex не найден"):
        agent.make_provider({"codex_path": "C:/нет/codex.cmd"}).ask("s", "u", {})


def test_every_module_compiles():
    """Сборщик молча пропускает модуль с синтаксической ошибкой, а exe потом не запускается."""
    for path in [ROOT / "run.py", *(ROOT / "sverka").glob("*.py"), *(ROOT / "tools").glob("*.py")]:
        compile(path.read_text(encoding="utf-8"), str(path), "exec")


def test_wrapped_names_and_foreign_tables_in_pdf():
    from sverka.model import Document
    from sverka.pdf_reader import _holds_positions, _problem, _row

    class Page:
        width, height = 800, 600

    document, columns = Document("spec", "s.pdf"), {"pos": 0, "name": 1, "mark": 2, "unit": 3, "qty": 4}
    for number, row in enumerate([["1", "Корпус металлический с монтажной", "ЩРНМ-4", "шт", "1"],
                                  ["", "панелью, IP31", "", "", ""],
                                  ["", "Освещение", "", "", ""]]):
        _row(document, 1, Page, (0, 0, 1, 1), number, row, columns)
    assert [i.name for i in document.items] == ["Корпус металлический с монтажной панелью, IP31"]
    assert _holds_positions([["Кабель", "м", "20"]]) and not _holds_positions([["Разраб.", "Иванов", "12.26"]])
    _problem(document, 2, "первое.")
    _problem(document, 2, "второе.")
    assert document.problems == [{"page": 2, "text": "первое. второе."}]


def _counts(stats: dict) -> dict:
    """Счётчики чтения без подробностей о найденных столбцах (они проверяются в test_reading)."""
    return {k: v for k, v in stats.items() if k != "reading"}
