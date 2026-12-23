"""Карточка чтения, причины ручной проверки, массовое подтверждение, пример, подключение модели."""
from pathlib import Path

import pytest
from openpyxl import load_workbook

from sverka.api import Api
from sverka.model import ReadError
from sverka.session import Session
from sverka.storage import Storage

EXAMPLE = Path(__file__).resolve().parent.parent / "example"
ESTIMATE, SPEC = EXAMPLE / "example_estimate.xlsx", EXAMPLE / "example_specification.pdf"


@pytest.fixture(scope="module")
def storage_root(tmp_path_factory):
    return tmp_path_factory.mktemp("home")


def make(storage_root):
    return Session.create(Storage(str(storage_root)), str(SPEC), str(ESTIMATE), "", lambda *a: None)


def test_example_gives_the_documented_result(storage_root):
    counts = make(storage_root).view()["counts"]
    assert (counts["diff"], counts["manual"], counts["match"]) == (3, 3, 6)


def test_reading_card_shows_columns_and_pages(storage_root):
    reading = make(storage_root).view()["reading"]
    est = dict(reading["est"]["rows"])
    spec = dict(reading["spec"]["rows"])
    assert est["Материалов и оборудования"] == "13"
    assert any(k.startswith("Лист «") and "Наименование: «" in v and "столбец" in v for k, v in reading["est"]["rows"])
    assert spec["Позиций"] == "13" or int(spec["Позиций"]) > 0
    assert any(k.startswith("Таблица на стр.") and "Количество" in v for k, v in reading["spec"]["rows"])
    assert "объект «ЭОМ-03»" in est["Объект и редакция в шапке"]
    assert reading["attention"] is False and "Спецификация:" in reading["summary"]


def test_reading_card_warns_about_unread_pages(storage_root):
    session = make(storage_root)
    session.spec.problems.append({"page": 9, "text": "Страница 9 спецификации без текстового слоя."})
    reading = session.reading_view()
    assert reading["attention"] and "Страница 9" in reading["spec"]["notes"][0]


def test_every_manual_group_has_a_reason(storage_root):
    groups = make(storage_root).groups()
    manual = [g for g in groups if g["status"] == "manual"]
    assert {g["reason"] for g in manual} <= {"nodata", "pairing", "unread", "doc", "agent", "other"}
    assert all(g["reason"] for g in manual) and all(g["reason"] == "" for g in groups if g["status"] != "manual")
    box = next(g for g in manual if "JB-101" in g["title"])
    assert box["reason"] == "nodata"
    assert next(g for g in manual if "Автоматический выключатель" in g["title"])["reason"] == "pairing"


def test_bulk_confirm_takes_only_missing_data(storage_root):
    session = make(storage_root)
    groups = session.groups()
    box = next(g for g in groups if "JB-101" in g["title"])
    other = next(g for g in groups if g["status"] == "manual" and g["reason"] != "nodata")
    with pytest.raises(ReadError):
        session.decide_many([box["id"]], "")
    with pytest.raises(ReadError):
        session.decide_many([box["id"], other["id"]], "проверено")
    assert next(g for g in session.groups() if g["id"] == box["id"])["status"] == "manual"   # ничего не применилось
    assert session.decide_many([box["id"]], "Значение не влияет на выбор") == 1
    done = next(g for g in session.groups() if "JB-101" in g["title"])
    assert done["status"] == "match" and done["origin"] == "user"
    session.undo(done["decision"])
    assert next(g for g in session.groups() if "JB-101" in g["title"])["status"] == "manual"


def test_bulk_confirm_refuses_differences_and_unknown_ids(storage_root):
    session = make(storage_root)
    diff = next(g for g in session.groups() if g["status"] == "diff")
    with pytest.raises(ReadError):
        session.decide_many([diff["id"]], "проверено")
    with pytest.raises(ReadError):
        session.decide_many(["нет-такой"], "проверено")
    with pytest.raises(ReadError):
        session.decide_many([], "проверено")


def test_report_describes_how_documents_were_read(storage_root, tmp_path):
    session = make(storage_root)
    path = tmp_path / "report.xlsx"
    session.export_report(str(path))
    sheet = load_workbook(path)["Сводка"]
    labels = [row[0].value for row in sheet.iter_rows()]
    assert "Чтение: эталонная смета" in labels and "Чтение: проектная спецификация" in labels


def test_example_loads_into_the_program(tmp_path):
    api = Api(Storage(str(tmp_path / "home")))
    answer = api.load_example()
    assert answer["ok"] and answer["data"]["est"]["name"].endswith("смета.xlsx")
    assert answer["data"]["spec"]["name"].endswith("спецификация.pdf")
    assert Path(answer["data"]["est"]["path"]).is_file()


def test_agent_state_for_the_setup_dialog(tmp_path):
    api = Api(Storage(str(tmp_path / "home")))
    api._storage.save_settings({"provider": "codex", "codex_path": str(tmp_path / "нет-такого")})
    answer = api.agent_state()["data"]
    assert answer["provider"] == "codex" and answer["found"] is False
    fake = tmp_path / "codex"
    fake.write_text("")
    api._storage.save_settings({"codex_path": str(fake)})
    assert api.agent_state()["data"]["found"] is True
    api._storage.save_settings({"provider": "local", "local_url": "http://x/v1", "local_model": "m"})
    assert api.agent_state()["data"] == {"provider": "local", "found": True, "path": "http://x/v1"}


def test_successful_connection_test_ends_the_setup(tmp_path, monkeypatch):
    from sverka import agent

    class Provider:
        name = "Проба"

        def ask(self, *args):
            return {"ok": True}

    monkeypatch.setattr(agent, "make_provider", lambda settings: Provider())
    api = Api(Storage(str(tmp_path / "home")))
    assert api._storage.settings()["setup_done"] is False
    assert api.test_agent({})["ok"]
    assert api._storage.settings()["setup_done"] is True
