"""Программный верификатор отчётов универсального агента."""
from __future__ import annotations

import re
from typing import Any

from .docstore import DocStore


_ACCESS_DUTY = re.compile(
    r"предостав\w*\s+(?:\w+\s+){0,3}доступ|обеспеч\w*\s+(?:\w+\s+){0,3}доступ|допуск\w*\s+на\s+объект",
    re.I,
)
_WORK_START = re.compile(
    r"начал\w*|начат\w*|начина\w*|приступ\w*|продолж\w*|выполнен\w*\s+работ", re.I,
)
_CONDITION = re.compile(
    r"услови\w*|предпосыл\w*|завис\w*|после|пока|невозмож\w*|допуска\w*|"
    r"необходим\w*|требу\w*|основан\w*|только|предварительн\w*|"
    r"не\s+(?:мож\w*|вправе)|нельзя|разреш\w*|позвол\w*|долж\w*\s+быть\s+предостав",
    re.I,
)
_NEGATED_CONDITION = re.compile(
    r"не\s+(?:явля\w*|назван\w*|указан\w*|установл\w*|предусмотр\w*|определ\w*|говор\w*|уточн\w*)"
    r"|не\s+(?:сказано|следует|связано|поставлено)|отсутству\w*|нет\s+(?:услови\w*|формулиров\w*|указани\w*)",
    re.I,
)
_SENTENCE_BOUNDARY = re.compile(r"(?<=[.!?;])(?=\s+)|\n")


def _access_timing(text: str) -> int:
    """Уровень утверждения: срок предоставления доступа или зависимость работ."""
    if not _WORK_START.search(text) or _NEGATED_CONDITION.search(text):
        return 0
    if _CONDITION.search(text):
        return 2
    return 1 if re.search(r"\bдо\b|\bперед\b|\bк\s+началу\b", text, re.I) else 0


def qualify_access_conditions(
    answer: str, findings: list[dict[str, Any]], store: DocStore,
) -> tuple[str, bool]:
    """Сохраняет обязанность из договора и убирает отсутствующее условие начала работ."""
    duties: list[tuple[str, str, str]] = []
    for doc in store.docs.values():
        fragments = [(block.location, block.text) for block in doc.blocks]
        fragments.extend(
            (f"{table.location}:row:{row['row']}", " ".join(row["cells"]))
            for table in doc.tables for row in table.rows
        )
        for location, text in fragments:
            duties.extend(
                (doc.file_id, location, sentence.strip())
                for sentence in _SENTENCE_BOUNDARY.split(text)
                if _ACCESS_DUTY.search(sentence)
            )
    if not duties:
        return answer, False
    limits = {fid: max(_access_timing(text) for file_id, _, text in duties if file_id == fid)
              for fid, _, _ in duties}
    public_limit = min(limits.values())
    if public_limit == 2:
        return answer, False

    notice = ("В документе указана обязанность предоставить доступ. "
              "Прямое условие начала или продолжения работ в этой формулировке не установлено.")
    access_title = re.compile(r"доступ|допуск", re.I)

    def clean(text: str, level: int, related: bool) -> tuple[str, bool]:
        kept = []
        changed = False
        in_access = related
        for sentence in _SENTENCE_BOUNDARY.split(text):
            if not sentence.strip():
                continue
            mentions = bool(access_title.search(sentence))
            references_previous = bool(re.search(r"^\s*(?:это|эт[аои]|данн\w+|такое)\b", sentence, re.I))
            ungrounded_schedule = level == 0 and bool(re.search(
                r"все\s+обязанност\w*\s+(?:привязан\w*|связан\w*|установлен\w*)\s+к", sentence, re.I
            ))
            if ungrounded_schedule or (
                _access_timing(sentence) > level and (mentions or related or in_access and references_previous)
            ):
                changed = True
            else:
                kept.append(sentence)
                in_access = mentions
        return text if not changed else " ".join(part.strip() for part in kept), changed

    answer, changed = clean(answer, public_limit, False)
    cleaned_findings = []
    qualification_evidence = None
    for finding in findings:
        title = str(finding.get("title") or "")
        details = str(finding.get("details") or "")
        evidence = [ev for ev in finding.get("evidence") or [] if isinstance(ev, dict)]
        related = bool(access_title.search(title + " " + details) or
                       any(access_title.search(str(ev.get("quote") or "")) for ev in evidence))
        linked = {str(ev.get("file_id")) for ev in evidence} & limits.keys()
        level = min((limits[fid] for fid in linked), default=public_limit)
        clean_title, title_changed = clean(title, level, related)
        clean_details, details_changed = clean(details, level, related)
        if title_changed or details_changed:
            changed = True
            candidates = [(fid, loc, text) for fid, loc, text in duties if not linked or fid in linked]
            fid, loc, quote = candidates[0]
            qualification_evidence = {"file_id": fid, "location": loc, "quote": quote}
            if clean_details:
                cleaned_findings.append({**finding, "title": clean_title or "Предоставление доступа",
                                         "details": clean_details})
        else:
            cleaned_findings.append(finding)
    if not changed:
        return answer, False
    if qualification_evidence is None:
        fid, loc, quote = duties[0]
        qualification_evidence = {"file_id": fid, "location": loc, "quote": quote}
    cleaned_findings.append({"status": "info", "title": "Предоставление доступа",
                            "details": notice, "evidence": [qualification_evidence]})
    findings[:] = cleaned_findings
    return (answer + "\n\n" + notice).strip(), True


def verify_report(report: dict[str, Any], store: DocStore) -> dict[str, Any]:
    """Проверяет ссылки, цитаты и покрытие файлов. Неподтверждённое понижается до manual."""
    findings = report.get("findings")
    if not isinstance(findings, list):
        findings = []
        report["findings"] = findings

    verified_count = 0
    downgraded_count = 0

    for idx, finding in enumerate(findings, start=1):
        if not isinstance(finding, dict):
            continue
        finding.setdefault("id", f"U{idx}")
        status = finding.get("status")
        if status not in ("diff", "manual", "match", "info"):
            status = "manual"
            finding["status"] = status

        evs = finding.get("evidence") or []
        if not isinstance(evs, list) or not evs:
            finding["verified"] = False
            finding["verify_note"] = "Нет ссылок на исходные документы"
            if status not in ("manual", "info"):
                finding["status"] = "manual"
                downgraded_count += 1
            continue

        notes = []
        verified_evs = 0
        hard_fail = False
        for ev in evs:
            if not isinstance(ev, dict):
                hard_fail = True
                notes.append("Некорректный формат ссылки")
                continue
            loc = str(ev.get("location", "")).strip()
            quote = str(ev.get("quote", "")).strip()
            ok, msg = store.verify_evidence(
                str(ev.get("file_id", "")),
                loc,
                quote,
            )
            ev["verified"] = ok
            ev["verify_note"] = msg
            if ok:
                verified_evs += 1
            else:
                # Если модель добавила «отрицательную» ссылку на лист/файл, где позиция отсутствует
                # (нет конкретного :row:/:para: или цитата явно указывает на отсутствие), не считаем это жёсткой ошибкой,
                # если при этом есть подтверждённые ссылки на другие документы.
                q_low = quote.lower()
                is_absence_ref = (
                    (not any(k in loc.lower() for k in (":row:", "row:", "para:", "table:")))
                    or any(w in q_low for w in ("отсутств", "не найден", "нет в ", "не учтен", "не указан"))
                    or not quote
                )
                if not is_absence_ref:
                    hard_fail = True
                notes.append(msg)

        unsupported = finding.get("claim_supported") is False
        if unsupported:
            notes.append("Цитаты не подтверждают вывод или проверка вывода не завершена")
        all_ok = verified_evs > 0 and not hard_fail and not unsupported
        finding["verified"] = all_ok
        if all_ok:
            finding["verify_note"] = "Источники подтверждены программой"
            verified_count += 1
        else:
            finding["verify_note"] = "; ".join(notes)
            if status not in ("manual", "info"):
                finding["status"] = "manual"
                downgraded_count += 1

    uncovered = store.uncovered_parts()
    report["verification_stats"] = {
        "total": len(findings),
        "verified": verified_count,
        "downgraded_to_manual": downgraded_count,
        "uncovered_parts": uncovered,
    }
    return report
