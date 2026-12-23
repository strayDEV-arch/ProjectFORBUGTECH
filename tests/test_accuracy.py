"""Случаи, на которых программа однажды ошибалась: молча совпадало разное или различалось одинаковое."""
import openpyxl
import pytest
from test_engine import codes, item, only, run

from sverka import engine
from sverka.excel_reader import read_estimate
from sverka.model import Document


def pair(spec_name, est_name, unit="шт", spec_mark="", est_mark=""):
    return run([item("spec", 1, spec_name, 10, unit, mark=spec_mark)],
               [item("est", 1, est_name, 10, unit, mark=est_mark)])


# ---------- разные изделия не должны молча совпадать ----------
@pytest.mark.parametrize("spec, est", [
    ("Гильза медная луженая ГМЛ 16-6", "Гильза медная луженая ГМЛ 25-8"),
    ("Гайка М8", "Гайка М10"),
    ("Кронштейн настенный 200 мм", "Кронштейн настенный 300 мм"),
    ("Крышка лотка 100 мм", "Лоток 100 мм"),
    ("Уголок для кабель-канала внутренний 25х16", "Уголок для кабель-канала внешний 25х16"),
    ("Кабель ВВГ 3х2,5-0,66", "Кабель ВВГнг(А)-LS 3х2,5-0,66"),
    ("Кабель ВВГнг(А)-LS 3х2,5", "Кабель КВВГнг(А)-LS 3х2,5"),
    ("Кабель ВВГнг(А)-LS 3х2,5", "Кабель ВВГнг(А)-LSLTx 3х2,5"),
    ("Кабель ВВГнг(А)-LS 5х16(мк)-1", "Кабель ВВГнг(А)-LS 5х16(ок)-1"),
    ("Кабель КГ 3х2,5", "Кабель КГ 3х2,5 экранированный"),
    ("Провод ПуГВ 1х6 ж/з", "Провод ПуГВ 1х6 синий"),
    ("Кабель UTP 4х2х0,52 cat 5e", "Кабель UTP 4х2х0,52 cat 6"),
    ("АВДТ 4P 25А 300мА", "Устройство защитного отключения 4Р 25 А, ток утечки 300 мА"),
    ("Розетка с заземлением и шторками 16А", "Розетка с заземлением без шторок 16А"),
    ("Выключатель одноклавишный с подсветкой", "Выключатель одноклавишный"),
    ("Выключатель одноклавишный проходной", "Выключатель одноклавишный"),
    ("Блок аварийного питания на 1 час", "Блок аварийного питания на 3 часа"),
    ("Щит распределительный на 12 модулей", "Щит распределительный на 18 модулей"),
    ("УЗИП класс I+II, 4P", "УЗИП класс II, 4P"),
    ("Труба жесткая гладкая ПВХ d20", "Труба гофрированная ПВХ d20"),
    ("Труба гофрированная ПНД d20", "Труба гофрированная d20"),
    ("Светильник светодиодный 40 Вт IP65 4000К", "Светильники светодиодные 40 Вт, IP65"),
    ("Светильник светодиодный аварийный 36 Вт IP65", "Светильник светодиодный 36 Вт IP65"),
    ("Коробка распаячная огнестойкая 100х100х50", "Коробка распаячная 100х100х50"),
])
def test_different_products_never_match_silently(spec, est):
    assert "match" not in {g["status"] for g in pair(spec, est)}


# ---------- одно и то же, записанное по-разному ----------
@pytest.mark.parametrize("spec, est", [
    ("Кабель ВВГнг(A)-LS 3x2.5-0.66", "Кабель ВВГнг(А)-LS 3х2,5-0,66"),
    ("Кабель ВВГ 5х4-660", "Кабель ВВГ 5х4-0,66"),
    ("Кабель силовой медный ВВГ 4х16-1", "Кабель силовой ВВГ 4х16, напряжение 1 кВ"),
    ("Провод ПуГВ 1х6 ж/з", "Провод ПуГВ 1х6, желто-зеленый"),
    ("Светильник LED, 18Вт, 4000 K, IP40", "Светильники светодиодные 18 Вт, 4000К, IP40"),
    ("Лоток перфорированный 50х80", "Лотки металлические перфорированные, размеры 50х80 мм"),
    ("Клипса для гофрированной трубы d=20 мм", "Крепеж-клипса для гофрированных труб, d 20 мм"),
    ("Устройство защитного отключения 40А/100мА 2P тип АС", "УЗО 2Р 40 А, дифференциальный ток 100 мА, тип AC"),
    ("Автоматический выключатель 3P, C16, 6 кА",
     "Выключатели автоматические, число полюсов 3, номинальный ток 16 А, тип C, 6 кА"),
    ("Розетка скрытой установки, 2-местная, с заземлением, белая, 16 А, IP44",
     "Розетка скрытой проводки 2 поста с/з, 16 А, степень защиты IP44, белая"),
    ("Наконечник ТМЛ 16-8-6", "Наконечники кабельные медные луженые ТМЛ 16-8-6"),
    ("Металлорукав d20", "Рукав металлический из стальной оцинкованной ленты, негерметичный, условный проход 20 мм"),
])
def test_same_product_written_differently_matches(spec, est):
    group = only(pair(spec, est))
    assert group["status"] == "match", [f["text"] for f in group["findings"]]


def test_circuit_purpose_is_not_a_difference():
    group = only(pair("Автоматический выключатель — освещение", "Выключатель автоматический 1P, 10 А, 4,5 кА, характеристика C",
                      spec_mark="ВА-101 1P, 10 А, C, 4,5 кА"))
    assert group["status"] == "match"


def test_input_and_output_power_are_not_rated_power():
    group = only(pair("Блок аварийного питания, 90 мин",
                      "Блок аварийного питания, 90 мин, входная мощность до 6 Вт, выходная мощность до 40 Вт",
                      spec_mark="БАП-10W90", est_mark="БАП-10W90"))
    assert "selfconflict" not in codes(group)


def test_series_mark_does_not_decide_the_pair():
    spec = [item("spec", 1, "Автоматический выключатель 2P, C40, 10 кА", 27, "шт", mark="ВА47-29"),
            item("spec", 2, "Автоматический выключатель 2P, D40, 4,5 кА", 5, "шт", mark="ВА47-29")]
    est = [item("est", 1, "Выключатель автоматический 2P, 40 А, 10 кА, характеристика C", 27, "шт"),
           item("est", 2, "Выключатель автоматический ВА47-29 2P 40А (D) 4,5кА", 5, "шт")]
    groups = run(spec, est)
    assert [sorted(g["spec"] + g["est"]) for g in sorted(groups, key=lambda g: g["spec"])] == \
        [["est1", "spec1"], ["est2", "spec2"]]


def test_missing_main_characteristic_is_shown_as_missing_not_absent():
    group = only(pair("Коробка распределительная 80х80х40, IP55", "Коробки распаячные пластмассовые IP55"))
    assert group["status"] == "manual" and group["delta"] is None


# ---------- чтение количеств ----------
def book(tmp_path, rows, hidden=None):
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    for row in rows:
        sheet.append(row)
    if hidden:
        other = workbook.create_sheet("Старый вариант")
        for row in hidden:
            other.append(row)
        other.sheet_state = "hidden"
    workbook.save(tmp_path / "s.xlsx")
    return read_estimate(str(tmp_path / "s.xlsx"))


HEAD = ["№ п/п", "Наименование", "Ед. изм.", "Количество"]


def test_total_quantity_column_is_chosen(tmp_path):
    document = book(tmp_path, [["№ п/п", "Наименование", "Ед. изм.", "Кол-во на этаж", "Кол-во этажей", "Кол-во всего"],
                               [1, "Розетка", "шт", 5, 4, 20]])
    assert [str(i.qty) for i in document.items] == ["20"]
    document = book(tmp_path, [HEAD + [None, None], [None, None, None, "на этаж", "этажей", "всего"],
                               [1, "Розетка", "шт", 5, 4, 20]])
    assert [str(i.qty) for i in document.items] == ["20"]


def test_unclear_quantity_column_is_not_calculated(tmp_path):
    document = book(tmp_path, [["№ п/п", "Наименование", "Ед. изм.", "Кол-во 1 этаж", "Кол-во 2 этаж"],
                               [1, "Розетка", "шт", 5, 4]])
    entry = document.items[0]
    assert entry.qty is None and "несколько столбцов" in entry.issues[0]
    group = only(engine.run(Document("spec", "s.pdf", [item("spec", 1, "Розетка", 9, "шт")]), document))
    assert group["status"] == "manual" and group["delta"] is None and "qty" not in codes(group)


def test_hidden_sheet_is_reported_not_added(tmp_path):
    document = book(tmp_path, [HEAD, [1, "Розетка", "шт", 5]], hidden=[HEAD, [1, "Розетка", "шт", 3]])
    assert [str(i.qty) for i in document.items] == ["5"]
    groups = engine.run(Document("spec", "s.pdf", [item("spec", 1, "Розетка", 5, "шт")]), document)
    sheet = next(g for g in groups if g["category"] == "sheet")
    assert sheet["status"] == "manual" and "Старый вариант" in sheet["title"]
    mark = {"id": "d1", "type": "ack", "reason": "старый", "doc": sheet["doc"], "fp": {}}
    groups = engine.run(Document("spec", "s.pdf", [item("spec", 1, "Розетка", 5, "шт")]), document, decisions=[mark])
    assert {g["status"] for g in groups} == {"match"}


def test_different_objects_are_pointed_out():
    spec = Document("spec", "s.pdf", [item("spec", 1, "Розетка", 5, "шт")], meta={"object": "Дом 1"})
    est = Document("est", "e.xlsx", [item("est", 1, "Розетка", 5, "шт")], meta={"object": "Дом 2"})
    groups = engine.run(spec, est)
    assert next(g for g in groups if g["category"] == "doc")["status"] == "manual"


# ---------- сокращения, множественное число, обозначения ----------
@pytest.mark.parametrize("spec, est", [
    ("Выкл. авт. 1P C16 4,5кА", "Выключатель автоматический 1P, 16 А, характеристика C, 4,5 кА"),
    ("Св-к светодиодный 36 Вт IP65 4000К", "Светильник светодиодный 36 Вт IP65 4000К"),
    ("Гофра ПНД d20 с протяжкой", "Труба гофрированная ПНД d20 с протяжкой"),
    ("ВВГнг(А)-LS 3х2,5-0,66", "Кабель силовой с медными жилами ВВГнг(А)-LS 3х2,5-0,66"),
    ("Сжим ответвительный У-731М", "Сжимы ответвительные У-731М"),
    ("Зажим анкерный РА 1500", "Зажимы анкерные РА 1500"),
    ("Реле напряжения РН-111М", "Реле контроля напряжения РН-111М"),
    ("Прибор учета Меркурий 234 ART-03", "Счетчик электроэнергии Меркурий 234 ART-03"),
    ("Шпилька М8х1000", "Шпильки резьбовые М8х1000"),
    ("Труба стальная ВГП 25х3,2", "Трубы стальные водогазопроводные 25х3,2 мм"),
])
def test_usual_short_and_plural_forms_match(spec, est):
    group = only(pair(spec, est))
    assert group["status"] == "match", [f["text"] for f in group["findings"]]


@pytest.mark.parametrize("spec, est", [
    ("Разъем силовой 32 А 3P+PE", "Разъем силовой 32 А 3P+N+PE"),
    ("Розетка силовая 32А 3P+PE IP44", "Розетка силовая 32А 3P+N+PE IP44"),
    ("Автоматический выключатель 1P+N C16 6кА", "Автоматический выключатель 1P C16 6кА"),
    ("Реле напряжения РН-111", "Реле напряжения РН-111М"),
    ("Сжим ответвительный У-731М", "Сжим ответвительный У-733М"),
    ("Прибор учета Меркурий 234 ART-03", "Счетчик электроэнергии Меркурий 234 ART-02"),
    ("Блок питания 100 Вт", "Блок 100 Вт"),
    ("Реле 220 В", "Реле промежуточное 220 В"),
])
def test_similar_designations_never_match_silently(spec, est):
    assert "match" not in {g["status"] for g in pair(spec, est)}


@pytest.mark.parametrize("spec, est", [
    ("Бокс ЩРН-П-12", "Щит распределительный ЩРН-П-12"),
    ("Эл. счетчик Меркурий 230", "Счетчик электрической энергии Меркурий 230"),
    ("Изолента ПВХ 19 мм 20 м синяя", "Лента изоляционная ПВХ, ширина 19 мм, длина 20 м, синяя"),
])
def test_same_item_under_another_word_is_one_row(spec, est):
    only(pair(spec, est))                      # одна строка с подтверждением, а не две «нет в…»


def test_designation_suffix_is_not_read_as_metres():
    group = only(pair("Сжим ответвительный У-731М", "Сжим ответвительный У-733М"))
    assert "numbers" not in codes(group)


# ---------- похожие строки без пары: подсказка, а не две «пропажи» ----------
@pytest.mark.parametrize("spec, est", [
    ("Рубильник ВР32-35 250А", "Выключатель-разъединитель ВР32-35, 250 А"),
    ("Сальник PG29", "Ввод кабельный (сальник) PG29"),
    ("Шина ГЗШ медная 40х4х300", "Главная заземляющая шина ГЗШ, медь, 40х4х300 мм"),
    ("Аккумулятор 12В 7Ач", "Аккумуляторные батареи 12 В, 7 А·ч"),
])
def test_similar_unlinked_rows_get_a_hint(spec, est):
    groups = pair(spec, est)
    assert {g["status"] for g in groups} == {"manual"}
    if len(groups) == 2:
        assert all(g["proposal"] == {**g["proposal"], "spec": ["spec1"], "est": ["est1"]} for g in groups)
        linked = engine.run(Document("spec", "s.pdf", [item("spec", 1, spec, 10, "шт")]),
                            Document("est", "e.xlsx", [item("est", 1, est, 10, "шт")]),
                            decisions=[{"id": "d1", "type": "link", "spec": ["spec1"], "est": ["est1"], "fp": {}}])
        assert len(linked) == 1 and linked[0]["spec"] and linked[0]["est"]


@pytest.mark.parametrize("spec, est", [
    ("Дюбель-гвоздь 6х40", "Пена монтажная противопожарная 750 мл"),
    ("Муфта соединительная 4СТп-1-70/120", "Сжим ответвительный У-733М"),
    ("Кабель ППГнг(А)-HF 3х2,5", "Кабель ППГнг(А)-HF 3х4"),
    ("Коробка распаячная 100х100х50", "Крышка коробки распаячной 100х100"),
])
def test_unrelated_rows_stay_missing_without_a_hint(spec, est):
    groups = pair(spec, est)
    assert len(groups) == 2 and not any(g["proposal"] for g in groups)
    assert {g["status"] for g in groups} == {"diff"}


def test_metal_hose_diameter_is_read_from_the_mark():
    for mark in ("РЗ-ЦХнг-25, с протяжкой", "РЗ-ЦХ 25", "Р3-ЦХ-25"):
        assert engine.profile(item("spec", 1, "Металлорукав", 5, "м", mark=mark)).attrs.get("diameter") == "25", mark


def test_kilovolt_amperes_explain_volt_amperes():
    group = only(pair("ИБП 3 кВА on-line", "Источник бесперебойного питания on-line 3000 ВА"))
    assert group["status"] == "match", [f["text"] for f in group["findings"]]


# ---------- принадлежности и единицы ----------
@pytest.mark.parametrize("name, wrong", [
    ("Заглушка для кабель-канала 40х25", "channel"),
    ("Шина соединительная для автоматических выключателей 3P 63А", "breaker"),
    ("Муфта вводная для металлорукава 25 мм", "hose"),
    ("Катушка управления для контактора КМИ 230В", "contactor"),
    ("Крышка клеммная для дифференциального автомата", "diffbreaker"),
])
def test_accessory_is_not_the_item_it_is_for(name, wrong):
    assert engine.profile(item("est", 1, name, 1, "шт")).category != wrong


def test_accessory_is_not_merged_with_the_item():
    spec = [item("spec", 1, "Кабель-канал 40х25", 120, "м"), item("spec", 2, "Заглушка для кабель-канала 40х25", 30, "шт")]
    est = [item("est", 1, "Кабель-канал 40х25 мм", 120, "м"), item("est", 2, "Заглушки торцевые для кабель-канала 40х25 мм", 30, "шт")]
    groups = run(spec, est)
    assert sorted(sorted(g["spec"] + g["est"]) for g in groups) == [["est1", "spec1"], ["est2", "spec2"]]
    assert "units" not in set().union(*[codes(g) for g in groups])


def test_current_transformer_ratio_is_not_a_rated_current():
    same = only(pair("Трансформатор тока ТТИ-А 150/5 кл. 0,5S", "Трансформаторы тока ТТИ-А 150/5А, класс точности 0,5S"))
    assert "nodata" not in codes(same)
    other = pair("Трансформатор тока ТТИ-А 150/5", "Трансформатор тока ТТИ-А 200/5")
    assert "match" not in {g["status"] for g in other}
