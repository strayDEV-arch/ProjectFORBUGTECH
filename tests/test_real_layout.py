"""Случаи, на которых программа ошиблась на сметах и спецификациях из практики (версия 1.3.1).

Данные придуманы: повторяются только особенности оформления.
"""
from sverka import engine
from sverka.excel_reader import _PRICE_SOURCE
from sverka.model import Document
from sverka.pdf_reader import _cells, _header, _return_lines, _row, _unknown_titles
from test_engine import codes, item, only, run


# ---------------------------------------------------------------- PDF
def word(text, x0, top=10.0, step=5.0, height=8.0):
    chars = [{"text": c, "x0": x0 + n * step, "x1": x0 + (n + 1) * step, "top": top, "bottom": top + height}
             for n, c in enumerate(text)]
    return {"text": text, "x0": x0, "x1": x0 + len(text) * step, "top": top, "bottom": top + height, "chars": chars}


class Table:
    """Таблица с вертикальными линиями xs и горизонтальными ys."""

    def __init__(self, xs, ys):
        self.rows = [type("Row", (), {"cells": [(a, top, b, bottom) for a, b in zip(xs, xs[1:])]})
                     for top, bottom in zip(ys, ys[1:])]
        self.cells = [c for r in self.rows for c in r.cells]
        self.bbox = (xs[0], ys[0], xs[-1], ys[-1])


class Page:
    width, height = 800, 600

    def __init__(self, words):
        self.words = words

    def extract_words(self, **_):
        return self.words


def test_text_shifted_left_of_the_line_stays_in_its_column():
    table = Table([0, 200, 400], [0, 30])
    # марка начинается на 3 пункта левее линии столбца
    rows, _, shifted = _cells(Page([word("Металлорукав", 5), word("РЗ-ЦХ-25", 197)]), table)
    assert rows == [["Металлорукав", "РЗ-ЦХ-25"]] and not shifted          # одна такая буква ещё не повод шуметь


def test_neighbouring_texts_glued_into_one_word_are_split_by_the_line():
    left, right = word("кабель", 168), word("ВВГ", 202)
    glued = {**left, "text": "кабельВВГ", "x1": right["x1"], "chars": left["chars"] + right["chars"]}
    rows, _, _ = _cells(Page([glued]), Table([0, 200, 400], [0, 30]))
    assert rows == [["кабель", "ВВГ"]]


def test_first_line_of_two_line_name_returns_to_its_row():
    table = Table([0, 300], [0, 28, 40])
    words = [word("Пластрон", 5, top=5), word("Счетчик", 5, top=20), word("(тип", 5, top=31)]
    rows, lines, _ = _cells(Page(words), table)
    assert _return_lines(table, rows, lines, {"name": 0}) == {0, 1}
    assert rows == [["Пластрон"], ["Счетчик\n(тип"]]


def test_column_numbers_row_is_not_a_position():
    document = Document("spec", "s.pdf")
    columns = {"pos": 0, "name": 1, "mark": 2, "unit": 5, "qty": 6}
    _row(document, 1, Page([]), (0, 0, 1, 1), 1, ["1", "2 3", "", "4", "5", "6", "7"], columns)
    assert not document.items


def test_unrecognised_column_is_reported():
    row = ["Поз.", "Наименование", "ип, марка", "Ед.", "Кол.", "Масса"]
    assert _unknown_titles(row, _header(row)) == ["ип, марка"]


def test_unrecognised_column_blocks_agreement_until_a_person_decides():
    pair = [item("spec", 1, "Розетка", 2, "шт", mark="X-10")], [item("est", 1, "Розетка", 2, "шт", mark="X-10")]
    problem = {"page": 1, "column": "ип, марка", "text": "не распознан столбец"}
    group = next(g for g in run(*pair, problems=[problem]) if g["category"] == "column")
    assert group["status"] == "manual"
    ack = {"id": "a1", "type": "ack", "doc": group["doc"], "reason": "справочный", "fp": {}}
    group = next(g for g in run(*pair, problems=[problem], decisions=[ack]) if g["category"] == "column")
    assert group["status"] == "match" and group["decision"] == "a1"


def test_drawing_pages_stop_hiding_missing_positions_only_after_confirmation():
    spec = [item("spec", 1, "Розетка", 2, "шт", mark="X-10")]
    est = [item("est", 1, "Розетка", 2, "шт", mark="X-10"), item("est", 2, "Клипса для труб 20 мм", 100, "шт")]
    problems = [{"page": 4, "text": "таблица не найдена"}]

    def clip(groups):
        return next(g for g in groups if g["est"] == ["est2"])

    assert clip(run(spec, est, problems=problems))["status"] == "manual"
    ack = {"id": "a1", "type": "ack", "doc": "page:4", "reason": "чертёж", "fp": {}}
    after = run(spec, est, problems=problems, decisions=[ack])
    assert clip(after)["status"] == "diff" and "only_est" in codes(clip(after))


# ---------------------------------------------------------------- смета
def test_price_source_is_not_a_mark():
    def clean(text):
        return " ".join(_PRICE_SOURCE.sub(" ", text).split())

    assert clean("ЩРНМ-4 Сплит-форма Край (2 зона) на 2 квартал 2026 года.xlsx") == "ЩРНМ-4"
    assert clean("КА п.4.1") == ""
    assert clean("БАП-10W-90 прайс.pdf") == "БАП-10W-90"
    assert clean("СМК 222-413") == "СМК 222-413"


# ---------------------------------------------------------------- правила
def test_cabinet_named_by_type_is_compared_and_differences_are_shown():
    group = only(run([item("spec", 1, "Корпус металлический 800х650х250 IP31 ЩРНМ-4", 1, "шт", article="30504DEK")],
                     [item("est", 1, "Щит с монтажной панелью, размеры 800х600х250 мм, IP66", 1, "шт",
                           mark="ЩРНМ-4")]))
    assert group["status"] == "diff" and "IP66 → IP31" in group["short"] and "weak" not in codes(group)


def test_frames_by_modules_are_summed_against_posts():
    groups = run([item("spec", 1, "Рамка с/у 1м белый", 14, "шт"), item("spec", 2, "Рамка с/у 1м алюминий", 1, "шт")],
                 [item("est", 1, "Рамки из термопласта, 1 пост", 15, "шт")])
    group = only(groups)
    assert group["status"] == "manual" and group["qty_spec"] == group["qty_est"] == "15 шт"


def test_emergency_unit_in_the_name_is_not_the_lamp_power_or_its_mark():
    spec = [item("spec", 1, "Панель светодиодная без БАП-10W90", 9, "шт", mark="ДВО-02 EMERGENCY"),
            item("spec", 2, "Блок аварийного питания 90 мин", 9, "шт", mark="БАП-10W90")]
    est = [item("est", 1, "Светильник светодиодный, мощность 45 Вт", 9, "шт", mark="ДВО-02-EMERGENCY"),
           item("est", 2, "Блок аварийного питания, не менее 1 ч", 9, "шт", mark="БАП-10W-90")]
    groups = run(spec, est)
    assert sorted((g["spec"], g["est"]) for g in groups) == [(["spec1"], ["est1"]), (["spec2"], ["est2"])]
    assert not any("diff" in codes(g, "diff") or "attr" in codes(g) for g in groups)


def test_hose_without_fire_marking_in_estimate_is_not_a_match():
    group = only(run([item("spec", 1, "Металлорукав", 20, mark="РЗ-ЦХнг-25 с протяжкой")],
                     [item("est", 1, "Рукав металлический РЗ-ЦХ, диаметр 25 мм", 20)]))
    assert group["status"] == "manual" and codes(group, "check") == {"nodata"}


def test_cable_of_another_family_in_estimate_resource_needs_a_person():
    group = only(run([item("spec", 1, "КГТП-ХЛ 5х4-0,66", 30)],
                     [item("est", 1, "Кабель гибкий КГ 5х4-660", 30, mark="КГТП-ХЛ 5х4-0,66")]))
    assert group["status"] == "manual" and "selfconflict" in codes(group, "check")


def test_same_mark_but_another_product_name_needs_a_person():
    group = only(run([item("spec", 1, "Строительно-монтажная клемма", 100, "шт", mark="СМК 222-413")],
                     [item("est", 1, "Колодки клеммные винтовые", 100, "шт", mark="СМК 222-413")]))
    assert group["status"] == "manual" and "words" in codes(group, "check")


def test_position_counted_in_another_section_needs_a_person():
    name = "Счетчик трехфазный CE308 (сам счетчик учтен в разделе - ЭУ)"
    group = only(run([item("spec", 1, name, 1, "шт", mark="CE308")],
                     [item("est", 1, "Счетчик трехфазный CE308", 1, "шт")]))
    assert group["status"] == "manual" and "note" in codes(group, "check")
