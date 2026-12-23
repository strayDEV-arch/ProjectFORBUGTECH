"""Тесты архитектуры v3 (Python-First Pipeline + Python-Driven Batch LLM)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import openpyxl

from sverka.docstore import DocStore
from sverka.normalizer import normalize_workspace
from sverka.pipeline import BatchLLMError, execute_pipeline
from sverka.universal_agent import run_universal_analysis
from tests.test_universal import _coverage_pdf


def _make_xlsx(path: Path, sheet_name: str, rows: list[list[Any]]) -> Path:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet_name
    for r in rows:
        ws.append(r)
    wb.save(path)
    wb.close()
    return path


class _MockBatchLLM:
    """Детерминированный подставной LLM для проверки конвейера v3 без расхода токенов."""

    name = "MockBatchLLM-v3"

    def __init__(self, fail_on_call: int | None = None):
        self.calls = 0
        self.fail_on_call = fail_on_call

    def ask_text(self, system_prompt: str, user_prompt: str, max_tokens: int = 1600) -> tuple[str, int]:
        self.calls += 1
        if self.fail_on_call is not None and self.calls == self.fail_on_call:
            raise BatchLLMError("Симуляция обрыва сети на батче")
        return "Факты из окна документа обработаны.", 10

    def ask_json(self, system_prompt: str, user_prompt: str, max_tokens: int = 1800) -> tuple[Any, int]:
        self.calls += 1
        if self.fail_on_call is not None and self.calls == self.fail_on_call:
            raise BatchLLMError("Симуляция обрыва сети на батче")
        if "САМ ВЫВОД" in system_prompt:
            return {"answer_supported": True, "unsupported_rows": []}, 10
        if "маршрутизатор" in system_prompt.lower():
            # Пусть сработает надёжная эвристика при возврате пустого словаря, либо явный JSON
            return {}, 15
        if "ведущий инженер пто" in system_prompt.lower():
            return {
                "summary": "Проверка выполнена полностью (100% строк и страниц).",
                "answer_text": "Все документы разобраны от первой до последней строки.",
            }, 25
        if "учтена ли она в целевых документах" in system_prompt.lower():
            import json
            # Разбираем батч проверяемых позиций и отмечаем последнюю позицию как diff, остальные match
            marker = "Батч проверяемых позиций"
            pos = user_prompt.find("[{")
            items = json.loads(user_prompt[pos:]) if pos >= 0 else []
            out = []
            for row in items:
                is_missing = "НЕУЧТЕННАЯ" in row.get("name", "")
                out.append({
                    "idx": row["idx"],
                    "status": "diff" if is_missing else "match",
                    "note": "Не найдено в заключении" if is_missing else "Учтено в полном объёме",
                })
            return out, 30
        if "сопоставь позиции" in system_prompt.lower():
            return [], 10
        return {"answer_text": "Ответ готов", "kpi": [], "findings": []}, 10


def test_v3_300_rows_tail_diff_gost_stamps_and_scheme_variant_a(tmp_path):
    """Смета на 300 позиций (расхождение в строке №299) + PDF со штампом ГОСТ, экспликацией и схемой -> Готово (100%)."""
    headers = ["№", "Наименование", "Обоснование", "Код", "Ед.", "Количество"]
    spec_headers = ["№", "Наименование", "Код", "Ед.", "Количество"]
    est_rows = [headers]
    spec_rows = []
    for i in range(1, 301):
        spec_qty = 10 if i == 298 else 1  # i=298 находится в физической строке Excel №299!
        est_rows.append([i, f"Светильник AB{i:05d}", f"ФСБЦ-{i:04d}", f"AB{i:05d}", "шт", 1])
        spec_rows.append([i, f"Светильник AB{i:05d}", f"AB{i:05d}", "шт", spec_qty])

    xlsx = _make_xlsx(tmp_path / "est300.xlsx", "Смета", est_rows)
    pdf_pages = [
        [spec_headers, *spec_rows[i : i + 30]]
        for i in range(0, len(spec_rows), 30)
    ]
    # Добавим страницу экспликации помещений (стр. 11) и страницу со схемой (стр. 12, drawing=True)
    pdf_pages.append([
        ["Наименование помещения", "Площадь, м²", "Кат. помещения"],
        ["Электрощитовая", "14,2", "В4"],
    ])
    pdf = _coverage_pdf(tmp_path / "spec300.pdf", pdf_pages, drawing=True)

    store = DocStore([xlsx, pdf])
    stages: list[str] = []
    res = run_universal_analysis(
        store,
        "Сверь смету со спецификацией, покажи расхождения и совпадения",
        {},
        progress=lambda st, p: stages.append(st),
        backend=_MockBatchLLM(),
    )
    rep = res["report"]
    findings = rep["findings"]

    # 1. Единственное расхождение в хвосте (строка Excel 299, последняя текстовая страница спецификации 10) найдено!
    diffs = [f for f in findings if f["status"] == "diff"]
    matches = [f for f in findings if f["status"] == "match"]
    assert len(diffs) == 1
    assert "AB00298" in diffs[0]["title"]
    ev_locs = {(e["file_id"], e["location"]) for e in diffs[0]["evidence"]}
    assert ("F1", "sheet:Смета:row:299") in ev_locs
    assert ("F2", "page:10") in ev_locs

    # 2. Все 299 совпадений сохранены без обрезки [:12], а сортировка ставит diff строго первым!
    assert len(matches) == 299
    assert findings[0]["status"] == "diff"
    assert findings[-1]["status"] == "match"

    # 3. Вариант А: экспликация помещений и схема в конце PDF НЕ вызывают ложный «Проверка частичная»!
    assert rep["coverage"]["complete"] is True, rep["coverage"]["uncovered"]
    assert rep["coverage"]["uncovered"] == []
    assert stages[-1] == "Готово"
    passports = rep["reading_passport"]
    assert len(passports) == 2
    assert passports[0]["total_rows"] == 301 and passports[0]["accounted_rows"] == 301
    assert 12 in passports[1]["graphic_only_pages"]


def test_v3_multi_pair_reconciliation_preserves_both_pairs(tmp_path):
    """Две пары файлов в одном запуске: сохраняются расхождения и все совпадения обеих пар."""
    h_est = ["№", "Наименование", "Обоснование", "Код", "Ед.", "Количество"]
    h_spec = ["№", "Наименование", "Код", "Ед.", "Количество"]

    def make_pair(tag: str, count: int, diff_idx: int):
        er = [h_est]
        sr = [h_spec]
        for i in range(1, count + 1):
            er.append([i, f"Светильник {tag}-{i:03d}", f"ФСБЦ-{tag}{i:03d}", f"{tag}{i:03d}", "шт", 5 if i == diff_idx else 2])
            sr.append([i, f"Светильник {tag}-{i:03d}", f"{tag}{i:03d}", "шт", 2])
        return (
            _make_xlsx(tmp_path / f"{tag}.xlsx", "Лист1", er),
            _coverage_pdf(tmp_path / f"{tag}.pdf", [sr]),
        )

    e1, p1 = make_pair("AA", 15, 14)
    e2, p2 = make_pair("BB", 10, 3)
    res = execute_pipeline(
        DocStore([e1, p1, e2, p2]),
        "Сверь обе пары смет и спецификаций",
        {},
        llm=_MockBatchLLM(),
    )
    rep = res["report"]
    diffs = [f for f in rep["findings"] if f["status"] == "diff"]
    matches = [f for f in rep["findings"] if f["status"] == "match"]
    assert len(diffs) == 2
    assert len(matches) == 23  # (15 - 1) + (10 - 1) > 12
    titles = " | ".join(d["title"] for d in diffs)
    assert "AA-014" in titles and "BB-003" in titles


def test_v3_claim_verification_batches_all_items_and_handles_network_drop(tmp_path):
    """Пайплайн C прокручивает ВСЕ 30 позиций ВОР батчами, а при обрыве сети ставит «Проверка частичная» без потери данных."""
    vor_rows = [["№ п/п", "Обоснование", "Наименование работ", "Ед. изм.", "Количество"]]
    for i in range(1, 31):
        name = f"НЕУЧТЕННАЯ работа {i}" if i == 29 else f"Монтаж фасадной кассеты тип {i}"
        vor_rows.append([i, f"ГЭСН15-01-{i:03d}-01", name, "м2", 10 + i])
    vor_xlsx = _make_xlsx(tmp_path / "vor30.xlsx", "ВОР", vor_rows)

    expert_pages = [
        [["Раздел заключения", "Содержание"], ["Экспертиза фасада", "Учтены работы ГЭСН15-01 по монтажу фасадных кассет в полном объёме."]],
    ]
    expert_pdf = _coverage_pdf(tmp_path / "expert.pdf", expert_pages)

    # 1. Полный успешный прогон всех батчей (30 позиций / 12 = 3 батча)
    stages_ok: list[str] = []
    res_ok = execute_pipeline(
        DocStore([vor_xlsx, expert_pdf]),
        "Проверь, учитываются ли работы из ВОР в заключении эксперта",
        {},
        progress=lambda st, p: stages_ok.append(st),
        llm=_MockBatchLLM(),
    )
    rep_ok = res_ok["report"]
    assert len(rep_ok["findings"]) == 30
    assert rep_ok["findings"][0]["status"] == "diff"
    assert "НЕУЧТЕННАЯ работа 29" in rep_ok["findings"][0]["title"]
    assert rep_ok["coverage"]["complete"] is True
    assert stages_ok[-1] == "Готово"

    # 2. Обрыв сети на 2-м батче LLM -> все 30 позиций всё равно в таблице (с детерминированным fallback), статус «Проверка частичная»!
    stages_drop: list[str] = []
    res_drop = execute_pipeline(
        DocStore([vor_xlsx, expert_pdf]),
        "Проверь, учитываются ли работы из ВОР в заключении эксперта",
        {},
        progress=lambda st, p: stages_drop.append(st),
        llm=_MockBatchLLM(fail_on_call=3),
    )
    rep_drop = res_drop["report"]
    assert len(rep_drop["findings"]) == 30
    assert rep_drop["coverage"]["complete"] is False
    assert stages_drop[-1] == "Проверка частичная"
    assert "Проверка частичная" in rep_drop["summary"]


def test_v3_delta_volume_and_price_optimization(tmp_path):
    """Пайплайн B (доп. работы) и Пайплайн D ('найди подешевле') точно считают объёмы и экономию в Decimal."""
    base_xlsx = _make_xlsx(tmp_path / "закрытие_основное.xlsx", "Закрытие", [
        ["№ п/п", "Обоснование", "Наименование", "Ед. изм.", "Кол."],
        [1, "ГЭСН15-01-090-02", "Устройство вентфасада", "100 м2", 2.0],
    ])
    addon_xlsx = _make_xlsx(tmp_path / "ВОР_доп_работы.xlsx", "Доп", [
        ["№ п/п", "Обоснование", "Наименование", "Ед. изм.", "Кол."],
        [1, "ГЭСН15-01-090-02", "Устройство вентфасада", "м2", 50],
        [2, "ФСБЦ-01", "Светильник фасадный LED", "шт", 12],
    ])
    res_delta = execute_pipeline(
        DocStore([base_xlsx, addon_xlsx]),
        "На сколько увеличивается объём работ при добавлении доп. работ к основному закрытию?",
        {},
        llm=_MockBatchLLM(),
    )
    rep_delta = res_delta["report"]
    assert len(rep_delta["findings"]) == 2
    assert any(f["status"] == "diff" and "250 м2" in f["details"] for f in rep_delta["findings"])
    assert any(f["status"] == "info" and "12 шт" in f["details"] for f in rep_delta["findings"])

    # Поиск позиций подешевле между двумя КП
    kp1 = _make_xlsx(tmp_path / "КП_Поставщик_1.xlsx", "Прайс", [
        ["№", "Наименование", "Ед. изм.", "Кол-во", "Цена"],
        [1, "Кабель ВВГнг(А)-LS 3х2,5", "м", 1000, 95],
        [2, "Щит ЩРН-24 IP54", "шт", 5, 4200],
    ])
    kp2 = _make_xlsx(tmp_path / "КП_Поставщик_2.xlsx", "Прайс", [
        ["№", "Наименование", "Ед. изм.", "Кол-во", "Цена"],
        [1, "Кабель ВВГнг(А)-LS 3х2,5", "м", 1000, 82],
        [2, "Щит ЩРН-24 IP54", "шт", 5, 4500],
    ])
    res_opt = execute_pipeline(
        DocStore([kp1, kp2]),
        "Найди позиции подешевле между двумя коммерческими предложениями",
        {},
        llm=_MockBatchLLM(),
    )
    rep_opt = res_opt["report"]
    # Экономия на кабеле: (95 - 82) * 1000 = 13000 руб.
    assert any("13000" in k["value"] for k in rep_opt["kpi"])


def test_free_questions_keep_source_fields_and_distinguish_absence(tmp_path):
    pdf = _coverage_pdf(tmp_path / "electrical.pdf", [[
        ["№", "Наименование", "Ед.", "Количество", "Характеристика"],
        [1, "Розетка", "шт", 2, "номинал 250 В"],
    ]])

    class QuestionLLM(_MockBatchLLM):
        def ask_json(self, system_prompt, user_prompt, max_tokens=1800):
            if "САМ ВЫВОД" in system_prompt:
                return {"answer_supported": True, "unsupported_rows": []}, 0
            if "Напиши короткий Python-скрипт" in system_prompt:
                return {}, 0
            assert "нулевое количество от отсутствия сведений" in system_prompt
            assert "номинал 250 В" in user_prompt
            assert "[F1 page:1" in user_prompt
            if "кранов" in user_prompt:
                return {"answer_text": "Краны в спецификации не указаны.", "findings": []}, 0
            assert "предельный режим" in system_prompt
            return {"answer_text": "Максимально допустимое напряжение розетки — 250 В.",
                    "findings": [{"title": "Номинал розетки", "status": "info",
                                  "details": "Указан номинал",
                                  "evidence": [{"file_id": "F1", "location": "page:1", "quote": "номинал 250 В"}]}]}, 0

    for question, expected in [
        ("Сколько кранов указано в спецификации?", "Краны в спецификации не указаны"),
        ("Какое максимальное напряжение выдержит розетка?", "Предельное напряжение по загруженным данным подтвердить нельзя"),
    ]:
        result = execute_pipeline(DocStore([pdf]), question, {}, llm=QuestionLLM())
        assert expected in result["report"]["answer_text"]
        assert result["trace"][1]["action"] == "route:optimize_or_query"
    assert result["report"]["findings"][0]["verified"]


def test_free_question_sees_end_of_long_paragraph(tmp_path):
    from tests.test_universal import _make_docx

    condition = "Условие для передачи акта: приложить подписанный протокол."
    doc = _make_docx(tmp_path / "contract.docx", ["Справочный текст. " * 670 + condition], [])

    class TailLLM(_MockBatchLLM):
        def ask_text(self, system_prompt, user_prompt, max_tokens=1600):
            return (condition if condition in user_prompt else "Нет существенных условий в этом фрагменте."), 0

        def ask_json(self, system_prompt, user_prompt, max_tokens=1800):
            if "САМ ВЫВОД" in system_prompt:
                return {"answer_supported": True, "unsupported_rows": []}, 0
            assert condition in user_prompt
            return {"answer_text": condition, "findings": []}, 0

    report = execute_pipeline(DocStore([doc]), "Какое условие для передачи акта?", {}, llm=TailLLM())["report"]
    assert report["coverage"]["complete"]
    assert condition in report["answer_text"]


def test_route_omissions_and_invalid_batch_ids_are_reported(tmp_path):
    from sverka.pipeline import _validated_batch

    files = [_make_xlsx(tmp_path / f"file{i}.xlsx", "Материалы",
                        [["№", "Наименование", "Ед.", "Количество"], [1, "Кабель", "м", 7]])
             for i in range(4)]

    class ShortRoute(_MockBatchLLM):
        def ask_json(self, system_prompt, user_prompt, max_tokens=1800):
            if "маршрутизатор" in system_prompt:
                return {"mode": "reconcile", "pairs": [["F1", "F2"], ["F2", "F1"]]}, 0
            return super().ask_json(system_prompt, user_prompt, max_tokens)

    result = execute_pipeline(DocStore(files), "Сверь все четыре файла", {}, llm=ShortRoute())["report"]
    assert not result["coverage"]["complete"]
    assert [f["file_id"] for f in result["coverage"]["uncovered"]] == ["F3", "F4"]
    assert len(result["findings"]) == 1

    options = {0: {2}, 1: {3}, 2: {4}}
    result = _validated_batch([
        {"idx": -1, "candidate": 2},
        {"idx": 0, "candidate": 3},
        {"idx": 1, "candidate": 3},
        {"idx": 1, "candidate": 3},
        {"idx": 2, "candidate": 4},
    ], set(options), "idx", lambda idx, row: row["candidate"] in options[idx])
    assert list(result) == [2]


def test_graphic_request_is_partial_with_exact_page(tmp_path):
    pdf = _coverage_pdf(tmp_path / "graphic.pdf", [[["Электрическая спецификация"]]], drawing=True)
    report = execute_pipeline(DocStore([pdf]), "Что показано на схеме?", {}, llm=_MockBatchLLM())["report"]
    assert not report["coverage"]["complete"]
    assert [(gap["location"], gap["kind"]) for gap in report["coverage"]["uncovered"]] == [("page:2", "graphic")]


def test_authentic_quote_does_not_verify_unrelated_claim(tmp_path):
    from tests.test_universal import _make_docx

    source = "Отчёт передают в течение 10 рабочих дней."
    doc = _make_docx(tmp_path / "terms.docx", [source], [])

    class UnsupportedClaimLLM(_MockBatchLLM):
        def ask_json(self, system_prompt, user_prompt, max_tokens=1800):
            if "САМ ВЫВОД" in system_prompt:
                assert source in user_prompt
                return {"answer_supported": False, "unsupported_rows": [0]}, 0
            return {
                "answer_text": "Гарантия длится 10 рабочих дней.",
                "findings": [{"title": "Гарантия", "status": "match", "details": "10 рабочих дней",
                              "evidence": [{"file_id": "F1", "location": "para:1", "quote": source}]}],
            }, 0

    report = execute_pipeline(DocStore([doc]), "Какая гарантия? Покажи таблицу.", {},
                              llm=UnsupportedClaimLLM())["report"]
    assert "Не удалось подтвердить вывод" in report["answer_text"]
    assert report["recommended_view"] == "table"
    row = report["findings"][0]
    assert row["evidence"][0]["verified"] is True
    assert row["verified"] is False
    assert row["status"] == "manual"



def test_contract_duty_does_not_become_an_unstated_start_condition(tmp_path):
    from tests.test_universal import _make_docx

    clause = "Заказчик предоставляет доступ к объекту."
    invented = "Данная обязанность является необходимым условием начала и продолжения работ."
    doc = _make_docx(tmp_path / "contract.docx", [clause, "Подрядчик передаёт отчёт."], [])

    class PermissiveLLM(_MockBatchLLM):
        def ask_json(self, system_prompt, user_prompt, max_tokens=1800):
            if "САМ ВЫВОД" in system_prompt:
                assert invented not in user_prompt
                return {"answer_supported": True, "unsupported_rows": []}, 0
            if "маршрутизатор" in system_prompt:
                return {"mode": "optimize_or_query", "recommended_view": "table"}, 0
            return {
                "answer_text": f"{clause} {invented} Подрядчик передаёт отчёт.",
                "findings": [
                    {"status": "info", "title": "Доступ — условие начала работ", "details": f"{clause} {invented}",
                     "evidence": [{"file_id": "F1", "location": "para:1", "quote": clause}]},
                    {"status": "info", "title": "Отчёт", "details": "Подрядчик передаёт отчёт.",
                     "evidence": [{"file_id": "F1", "location": "para:2", "quote": "Подрядчик передаёт отчёт."}]},
                ],
            }, 0

    report = execute_pipeline(DocStore([doc]), "Составь таблицу обязанностей сторон.", {},
                              llm=PermissiveLLM())["report"]
    assert report["recommended_view"] == "table"
    assert clause in report["answer_text"]
    assert "Подрядчик передаёт отчёт." in report["answer_text"]
    assert invented not in report["answer_text"]
    assert "Прямое условие начала" in report["answer_text"]
    assert not any(invented in row["details"] or "условие начала работ" in row["title"] for row in report["findings"])
    assert any(row["verified"] and "не установлено" in row["details"] for row in report["findings"])


def test_contract_explicit_dependency_preserved_and_deadline_not_upgraded(tmp_path):
    from sverka.verifier import qualify_access_conditions
    from tests.test_universal import _make_docx

    condition = "Подрядчик вправе приступить к работам только после предоставления доступа к объекту."
    explicit = _make_docx(tmp_path / "explicit.docx", [condition], [])
    assert qualify_access_conditions(condition, [], DocStore([explicit])) == (condition, False)

    deadline = "Заказчик предоставляет доступ к объекту до начала работ."
    limited = _make_docx(tmp_path / "deadline.docx", [deadline], [])
    assert qualify_access_conditions(deadline, [], DocStore([limited])) == (deadline, False)
    corrected, changed = qualify_access_conditions(deadline + " " + condition, [], DocStore([limited]))
    assert changed
    assert deadline in corrected
    assert condition not in corrected



def test_contract_duty_is_not_a_condition_for_performing_work(tmp_path):
    from sverka.verifier import qualify_access_conditions
    from tests.test_universal import _make_docx

    clause = "Заказчик предоставляет доступ к объекту."
    invented = "Данная обязанность не привязана к конкретному сроку, а является условием для выполнения работ."
    doc = _make_docx(tmp_path / "contract.docx", [clause], [])
    findings = [{"title": "Предоставление доступа", "details": f"{clause} {invented}"}]
    answer, changed = qualify_access_conditions(f"{clause} Все обязанности привязаны к конкретным событиям. "
                                                f"{invented}", findings, DocStore([doc]))
    assert changed
    assert clause in answer
    assert "условием для выполнения" not in answer
    assert "Все обязанности привязаны" not in answer
    assert all("условием для выполнения" not in row["details"] for row in findings)
