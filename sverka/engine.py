"""Сопоставление позиций и сравнение. Здесь считаются все числа отчёта.

run() — чистая функция: документы + решения пользователя + заключения агента
дают список групп. Правило безопасности: при любом сомнении статус не «совпадает».
Агент может только ужесточить оценку или предложить аналог.
"""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from decimal import Decimal

from . import eom, wording
from .model import Document, Item
from .normalize import dec, find_code, fmt, looks_like_code, mkey, signed, soft

DEFAULT_VALUES = {"fire": "без пометки", "portable": "нет"}
# Эти признаки часто опускают, и их отсутствие само по себе не повод для проверки
OPTIONAL = ("portable", "fire", "family", "material")
# Сомнения о самом сопоставлении: снимаются, когда пользователь сам связал позиции
MATCHING_DOUBTS = ("ambiguous", "convert", "agent", "agent_missing", "mark", "type", "weak", "partial_places",
                   "numbers", "words")
PLACE_KINDS = ("щит", "этаж", "зона", "секция", "помещение", "квартира", "отметка")
SERIOUS_NOTE = ("требу", "провер", "замен", "аналог", "демонтаж", "исключ", "уточн", "аннулир", "повторн")


@dataclass
class Profile:
    item: Item
    category: str
    attrs: dict
    codes: list             # марки и артикулы, по которым строку можно узнать
    models: list            # обозначения самого изделия: если они разные, это не одно и то же молча
    text: str
    designation: str
    places: dict
    conflicts: list = field(default_factory=list)   # (характеристика, в марке, в наименовании)

    @property
    def mark_key(self) -> str:
        return mkey(self.item.mark if self.item.doc == "spec" else " ".join(self.models))


def profile(item: Item) -> Profile:
    kind = eom.category(item.name)
    if kind == "other" and item.mark:
        kind = eom.category(item.mark)
    text = " | ".join(filter(None, (item.name, item.mark, item.article)))
    shared = dict(item=item, category=kind, text=text, designation=eom.designation(item.name, item.note),
                  places=eom.locations(item.name, item.note, item.section))
    if item.doc == "spec":
        codes = [c for c in (item.mark, item.article) if looks_like_code(c)]
        return Profile(attrs=eom.attributes(kind, f"{item.name}. {item.mark}"), codes=codes, models=codes, **shared)
    described = eom.attributes(kind, item.name)
    marked = eom.attributes(kind, item.mark) if item.mark else {}
    if kind == "cable" and "section" not in marked:
        marked = {}
    marked = {k: v for k, v in marked.items() if not (k == "portable" and v == "нет")}
    if marked and kind == "cable":
        # проектная марка кабеля задана отдельно: признаки, которые есть только в названии ресурса расценки,
        # к проекту не относятся
        for key in ("conductors", "ngclass", "cold", "wire", "color"):
            if key not in marked:
                described.pop(key, None)
    conflicts = [(k, v, described[k]) for k, v in marked.items()
                 if k in described and not compatible(k, v, described[k]) and k != "fire"]
    codes = [c for c in (item.article, item.mark) if looks_like_code(c)]
    # Артикул считается обозначением изделия, если смета повторяет его в наименовании (а не это шифр норматива)
    models = [item.article] if looks_like_code(item.article) and find_code(item.name, item.article) == 2 else []
    if looks_like_code(item.mark) and len(item.mark) <= 40:
        models.append(item.mark)
    return Profile(attrs={**described, **marked}, codes=codes, models=models, conflicts=conflicts, **shared)


def compatible(key: str, first: str, second: str) -> bool:
    if first == second:
        return True
    if key == "dims":
        a, b = first.split("×"), second.split("×")
        return all(x == y for x, y in zip(a, b))
    if key == "volts":
        a, b = set(first.split("-")), set(second.split("-"))
        return a <= b or b <= a
    return False


def _same_writing(p: Profile, text: str) -> str:
    """В марке кабеля «-660» и «-0,66», «-1000» и «-1», «ок» перед скобкой и запятая пишутся по-разному."""
    if p.category != "cable":
        return text
    text = re.sub(r"(?<=\d)\.(?=\d)", ",", text or "")
    text = re.sub(r"-\s*660(?!\d)", "-0,66", text)
    return re.sub(r"-\s*1000(?!\d)", "-1", text)


# «Светильник без БАП-10W90»: названное после «без» в изделие как раз не входит
_WITHOUT = re.compile(r"(?<![а-яё])без\s+(?=\S*\d)\S+", re.I)


def _find(profile_: Profile, code: str) -> int:
    return find_code(_same_writing(profile_, _WITHOUT.sub(" ", profile_.text)), _same_writing(profile_, code))


def code_link(spec: Profile, est: Profile) -> int:
    """2 — марка названа в обоих документах; 1 — только часть более длинного обозначения; 0 — нет."""
    best = 0
    for code in spec.codes:
        key = mkey(_same_writing(spec, code))
        if key in (mkey(_same_writing(est, est.item.article)), mkey(_same_writing(est, est.item.mark))):
            return 2
        if len(key) >= 4:
            best = max(best, _find(est, code))
    mark = est.item.mark
    if len(mkey(mark)) >= 6 and looks_like_code(mark):
        best = max(best, _find(spec, mark))
    return best


def _similarity(a: Item, b: Item) -> float:
    first, second = eom.core_words(a.name), eom.core_words(b.name)
    return len(first & second) / len(first | second) if first and second else 0.0


def _same_type(spec: Profile, est: Profile) -> bool:
    """В обоих названиях одно типовое обозначение и одно и то же главное слово."""
    shared = eom.type_marks(spec.item.name) & eom.type_marks(est.item.name)
    return bool(shared) and wording.same_subject(spec.item.name, est.item.name, spec.category)


def _kind(*profiles) -> str:
    return next((p.category for p in profiles if p.category != "other"), "other")


def _signature(p: Profile, keys: tuple) -> tuple:
    return tuple(p.attrs.get(k) for k in keys)


def _series(spec: list, est: list) -> set:
    """Марки серии («ВА-101»): одна марка у изделий с разными параметрами, по ней одной пару не выбрать."""
    result = set()
    for code in {c for p in spec for c in p.codes}:
        def signature(p):
            return _signature(p, eom.IDENTITY.get(p.category, ()) + eom.CRITICAL.get(p.category, ()))

        mine = {signature(p) for p in spec if code in p.codes}
        theirs = {signature(p) for p in est if _find(p, code) == 2}
        if len(mine) > 1 or len(theirs) > 1:
            result.add(mkey(code))
    return result


def _differences(spec: Profile, est: Profile, keys: tuple) -> list:
    return [k for k in dict.fromkeys(keys) if k in spec.attrs and k in est.attrs
            and not (k == "color" and "цветной" in (spec.attrs[k], est.attrs[k]))
            and not compatible(k, spec.attrs[k], est.attrs[k])]


def _same_cabinet(spec: Profile, est: Profile) -> bool:
    """«ЩРНМ-4» назван в обоих документах: это тот же щит, даже если размеры или IP разошлись."""
    return spec.category == est.category == "enclosure" and bool(
        eom.type_marks(spec.item.name) & eom.type_marks(f"{est.item.name} {est.item.mark}"))


def pairing(spec: Profile, est: Profile, context: dict) -> int | None:
    """None — разные позиции. Иначе очередь, в которой пара рассматривается (меньше — надёжнее):

    0 — общая марка, 1 — общее обозначение, 2 — марка или обозначение общие, но есть отличия,
    3 — совпадают характеристики или название, 4 — то же, но часть главных характеристик названа
    только в одном документе, 5 — та же позиция по характеристикам, но с отличиями (чем отличий
    меньше, тем раньше), 6 — похожая позиция без главной характеристики или без марки.
    """
    if any(spec.places[k] != est.places[k] for k in spec.places if k in est.places):
        return None                                  # разные щиты, этажи или зоны не складываются
    a, b = spec.designation, est.designation
    if a and b and a != b and (a in context["est_designations"] or b in context["spec_designations"]):
        return None
    same = bool(a) and a == b
    link = code_link(spec, est)
    serial = bool(spec.codes) and all(mkey(c) in context["series"] for c in spec.codes)
    named = same or _same_cabinet(spec, est) or link == 2 and not serial
    if spec.category != est.category and not (same or link == 2):
        return None
    kind = _kind(spec, est)
    identity = eom.IDENTITY.get(kind, ())
    conflicting = bool(_differences(spec, est, identity))
    differs = _differences(spec, est, identity + eom.CRITICAL.get(kind, ()) + eom.GENERIC)
    doubtful = False
    if conflicting:
        # общая марка объясняет одно отличие; несколько отличий значат, что это марка целой серии
        unique = link == 2 and len(differs) < 2 and not serial
        if not (same or unique):
            return None
    elif not named:
        if kind in eom.MODEL_CATEGORIES:
            if not link and kind != "plastron":
                close = _similarity(spec.item, est.item)
                alike = (close >= 0.6 or _same_type(spec, est)
                         or close >= 0.5 and not differs and _shared(spec, est, eom.significant(kind))
                         and wording.same_subject(spec.item.name, est.item.name, kind)
                         # «Бокс ЩРН-П-12» и «Щит ЩРН-П-12»: вид изделия и обозначение общие, пару подтвердит человек
                         or kind != "other" and eom.type_marks(spec.item.name) & eom.type_marks(est.item.name))
                if not alike or len(differs) > 1:
                    return None
                if any(len(mkey(c)) >= 4 for c in spec.codes) and not _same_type(spec, est):
                    if est.codes or est.models or not _shared(spec, est, eom.significant(kind)):
                        return None
                    doubtful = True                  # в смете марки нет вовсе: пару подтверждает человек
        else:
            shared = _shared(spec, est, identity)
            if kind == "cable" and not ("section" in spec.attrs and "section" in est.attrs) and not link:
                return None
            if not shared and not link:
                complete = all(k in spec.attrs for k in identity) and all(k in est.attrs for k in identity)
                alike = _shared(spec, est, eom.significant(kind)) or _similarity(spec.item, est.item) >= 0.5
                if kind == "cable" or differs or complete or not alike:
                    return None
                doubtful = True                      # главной характеристики нет в одном из документов
    if differs:
        return 2 if named else 5 + len(differs) / 100
    if named:
        return 0 if link == 2 else 1
    if doubtful:
        return 6
    return 4 if any((k in spec.attrs) != (k in est.attrs) for k in identity if k not in OPTIONAL) else 3


def _shared(spec: Profile, est: Profile, keys: tuple) -> int:
    return sum(k in spec.attrs and k in est.attrs and k not in DEFAULT_VALUES for k in keys)


def _components(edges: list) -> list:
    parent: dict = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for s, e in edges:
        parent[find(s.item.uid)] = find(e.item.uid)
    groups: dict = {}
    for s, e in edges:
        found = groups.setdefault(find(s.item.uid), ({}, {}))
        found[0][s.item.uid] = s
        found[1][e.item.uid] = e
    return [(list(s.values()), list(e.values())) for s, e in groups.values()]


def _by_places(spec: list, est: list) -> list:
    """Делит связанную группу по щитам, этажам и зонам, если их называют оба документа.

    Третье значение True: разбивка названа не во всех строках, и сравнить по частям нельзя.
    """
    groups = [(spec, est, False)]
    for kind in PLACE_KINDS:
        divided = []
        for ours, theirs, partial in groups:
            mine, other = [p.places.get(kind) for p in ours], [p.places.get(kind) for p in theirs]
            if not any(mine) or not any(other):
                divided.append((ours, theirs, partial))
            elif (None in mine) != (None in other):
                divided.append((ours, theirs, partial or len(set(mine + other)) > 2))
            else:
                for value in sorted(set(mine + other), key=str):
                    divided.append(([p for p, v in zip(ours, mine) if v == value],
                                    [p for p, v in zip(theirs, other) if v == value], partial))
        groups = divided
    return groups


def _by_units(spec: list, est: list, partial: bool) -> list:
    """Если обе стороны называют строки в одних и тех же разных единицах, это разные позиции."""
    ours, theirs = {p.item.unit for p in spec}, {p.item.unit for p in est}
    if len(ours) < 2 or ours != theirs:
        return [(spec, est, partial)]
    return [([p for p in spec if p.item.unit == unit], [p for p in est if p.item.unit == unit], partial)
            for unit in sorted(ours)]


def _context(spec: list, est: list) -> dict:
    return {"spec_designations": {p.designation for p in spec}, "est_designations": {p.designation for p in est},
            "series": _series(spec, est)}


def match(spec: list, est: list) -> list:
    """[(строки спецификации, строки сметы, разбивка названа не везде)]"""
    context = _context(spec, est)
    edges = [(tier, s, e) for s in spec for e in est if (tier := pairing(s, e, context)) is not None]
    used: set = set()
    result: list = []
    for tier in sorted({t for t, _, _ in edges}):
        level = [(s, e) for t, s, e in edges if t == tier and s.item.uid not in used and e.item.uid not in used]
        for ours, theirs in _components(level):
            for mine, other, partial in [g for p in _by_places(ours, theirs) for g in _by_units(*p)]:
                if mine and other:
                    result.append((mine, other, partial))
                    used.update(p.item.uid for p in mine + other)
    _attach(spec, est, edges, result, used)
    result += [([p], [], False) for p in spec if p.item.uid not in used]
    return result + [([], [p], False) for p in est if p.item.uid not in used]


def _attach(spec: list, est: list, edges: list, result: list, used: set) -> None:
    """Строка без марки и обозначения может быть частью объёма уже найденной пары."""
    for side, pool in ((0, spec), (1, est)):
        for lone in pool:
            if lone.item.uid in used or lone.designation or (lone.codes if side == 0 else lone.models):
                continue
            partners = {(e if side == 0 else s).item.uid for t, s, e in edges
                        if t in (3, 4) and (s if side == 0 else e) is lone}
            homes = [group for group in result if partners & {p.item.uid for p in group[1 - side]}]
            if len(homes) == 1:
                homes[0][side].append(lone)
                used.add(lone.item.uid)


def prepare(spec: Document, est: Document) -> None:
    """Материал внутри расценки на работу сверяется, если спецификация называет его по марке.

    Если тот же материал есть и отдельной позицией, ресурс не прибавляется, а на позиции
    появляется предупреждение о возможном двойном учёте.
    """
    if not est.resources:
        return
    wanted = [profile(i) for i in spec.items]
    known = {i.uid for i in est.items}
    standalone = [profile(i) for i in est.items if not i.uid.startswith("R")]
    for resource in est.resources:
        if "item" not in resource:
            continue
        item = Item.from_json(resource["item"])
        inside = profile(item)
        named = [s for s in wanted if code_link(s, inside) == 2]
        if not named or item.uid in known:
            continue
        twins = [e for e in standalone if any(code_link(s, e) == 2 for s in named)]
        if not twins:
            est.items.append(item)
            continue
        for twin in twins:
            flag = {"level": "check", "code": "double",
                    "text": f"Тот же материал записан ещё и внутри расценки на работу (смета, строка {resource['row']}): "
                            "проверьте, не учтён ли он дважды."}
            if flag not in twin.item.flags:
                twin.item.flags.append(flag)


def group_id(spec_uids, est_uids) -> str:
    return "+".join(sorted(spec_uids)) + "|" + "+".join(sorted(est_uids))


def _sum(values):
    values = list(values)
    return None if any(v is None for v in values) else dec(sum(values, Decimal(0)))


def _design(item: Item):
    return item.reserve_base if item.reserve_base is not None else item.qty


def _qty(value, unit) -> str:
    return f"{fmt(value)} {unit}".strip() if value is not None else "не прочитано"


def _place_text(kind: str, value: str) -> str:
    if value == "распределительный":
        return "распределительный щит"
    return f"{kind} {value}" if re.search(r"\d|^[А-ЯA-Z]$", value) else value.lower()


def _places(profiles: list) -> str:
    """Подпись «этаж 1», если вся группа относится к одному месту."""
    out = []
    for kind in PLACE_KINDS:
        values = {p.places[kind] for p in profiles if kind in p.places}
        if len(values) == 1:
            out.append(_place_text(kind, values.pop()))
    return ", ".join(out)


def _title(spec: list, est: list) -> str:
    item = (spec or est)[0].item
    if not item.mark or mkey(item.mark) in mkey(item.name):
        title = item.name
    else:
        title = f"{item.name}, {item.mark}" if spec else f"{item.mark} — {item.name}"
    where = _places(spec + est)
    return f"{title} · {where}" if where and mkey(where) not in mkey(title) else title


class Findings(list):
    def add(self, level: str, code: str, text: str) -> None:
        if not any(f["text"] == text for f in self):
            self.append({"level": level, "code": code, "text": text})


def evaluate(spec: list, est: list, context: dict, partial: bool = False) -> dict:
    found = Findings()
    table: list = []
    kind = _kind(*(spec + est))
    unit = (spec or est)[0].item.unit
    qty_spec = _sum(p.item.qty for p in spec) if spec else None
    qty_est = _sum(p.item.qty for p in est) if est else None
    delta, reserve_used = None, False

    for p in spec + est:
        for issue in p.item.issues:
            found.add("block", "unread", issue)
        for flag in p.item.flags:
            found.add(flag["level"], flag["code"], flag["text"])

    if spec and not est:
        found.add("diff", "only_spec", "Есть только в спецификации. В смете такой позиции не найдено.")
        _elsewhere(spec, context["est"], "смете", found)
        for p in spec:
            for resource in context["resources"]:
                if any(len(mkey(c)) >= 5 and mkey(c) in mkey(resource["name"]) for c in p.codes):
                    found.add("check", "resource",
                              f"Похожий материал есть внутри расценки на работу: смета, строка {resource['row']}.")
                    break
    elif est and not spec:
        pages = context["unread_pages"]
        if pages:
            found.add("block", "unread_page", "В прочитанной части спецификации позиция не найдена. Она может быть "
                      f"на непрочитанных страницах: {', '.join(map(str, pages))}.")
        elif all(eom.looks_like_work(p.item.name) for p in est):
            found.add("check", "work", "Похоже на строку работ, а не на материал: в спецификации такой позиции нет. "
                      "Проверьте, нужно ли её искать.")
        else:
            found.add("diff", "only_est", "Есть только в смете. В спецификации такой позиции не найдено.")
        _elsewhere(est, context["spec"], "спецификации", found)
    else:
        unit, qty_spec, qty_est, delta, reserve_used = _compare_quantity(spec, est, context, found)
        if len(spec) > 1 or len(est) > 1:
            found.add("info", "sum", f"Количество суммировано: строк спецификации {len(spec)}, строк сметы {len(est)}.")
        if partial:
            found.add("check", "partial_places", "Разбивка по щитам, этажам или зонам указана не во всех строках: "
                      "общий итог может скрыть расхождение по отдельным местам.")
        _check_candidates(spec, est, found)
        _evidence(spec, est, found)

    _compare_attributes(spec, est, kind, found, table)
    _remarks(spec, est, found)
    if spec and est and not any(f["level"] != "info" for f in found):
        _unexplained(spec, est, kind, found)

    group = {
        "id": group_id([p.item.uid for p in spec], [p.item.uid for p in est]),
        "status": "match", "origin": "rules", "category": kind, "title": _title(spec, est),
        "spec": [p.item.uid for p in spec], "est": [p.item.uid for p in est], "unit": unit,
        "qty_spec": _qty(qty_spec, unit) if spec else "", "qty_est": _qty(qty_est, unit) if est else "",
        "qty_note": "", "delta": None if delta is None else str(delta), "reserve": reserve_used,
        "findings": found, "attrs": table, "agent": None, "proposal": None, "decision": None,
    }
    _restatus(group)
    if est and any(p.item.reserve_base is not None for p in est):
        design = _sum(_design(p.item) for p in est)
        group["qty_note"] = f"без запаса {_qty(design, unit)}"
    return group


def _elsewhere(side: list, others: list, where: str, found) -> None:
    """Та же марка есть в другом документе, но для другого щита, этажа или зоны."""
    for p in side:
        for other in others:
            apart = [k for k in p.places if k in other.places and p.places[k] != other.places[k]]
            if not apart:
                continue
            spec, est = (p, other) if p.item.doc == "spec" else (other, p)
            if code_link(spec, est) == 2:
                found.add("info", "elsewhere", f"Эта марка есть в {where} для другого места "
                          f"({_place_text(apart[0], other.places[apart[0]])}): {other.item.place}.")
                return


def _compare_quantity(spec, est, context, found):
    units = {p.item.unit for p in spec + est}
    qty_spec, qty_est = _sum(p.item.qty for p in spec), _sum(p.item.qty for p in est)
    unit = spec[0].item.unit
    if len(units) > 1:
        pieces = (all(p.item.unit == "м" for p in spec)
                  and all(p.item.unit == "шт" and p.attrs.get("piece_mm") and p.item.qty is not None for p in est))
        if not pieces:
            est_unit = est[0].item.unit
            said = [", ".join(f"«{u}»" for u in dict.fromkeys(p.item.unit_raw for p in side)) for side in (est, spec)]
            found.add("block", "units", f"Разные единицы измерения: в смете {said[0]}, в спецификации "
                      f"{said[1]}. Пересчитать без дополнительных данных нельзя.")
            mixed = any(len({p.item.unit for p in side}) > 1 for side in (spec, est))   # суммы разных единиц нет смысла
            if qty_spec != qty_est and not mixed:
                found.add("check", "units_qty", f"Числа тоже различаются: в смете {_qty(qty_est, est_unit)}, "
                          f"в спецификации {_qty(qty_spec, unit)}.")
            return unit, None if mixed else qty_spec, None if mixed else qty_est, None, False
        converted = _sum(p.item.qty * dec(p.attrs["piece_mm"]) / 1000 for p in est)
        detail = "; ".join(f"{fmt(p.item.qty)} шт по {p.attrs['piece_mm']} мм" for p in est)
        found.add("block", "convert", f"В смете штуки, в спецификации метры. По длине куска из наименования: "
                  f"{detail} = {_qty(converted, 'м')}. Подтвердите, что это то же изделие.")
        qty_est = converted
    if qty_spec is None or qty_est is None:
        return unit, qty_spec, qty_est, None, False
    if qty_spec < 0 or qty_est < 0:
        found.add("check", "negative", "В документе отрицательное количество: проверьте, что это значит.")
    unknown = [p for p in est if p.item.reserve_unknown]
    said = "; ".join(f"«{p.item.reserve_unknown}» (строка {p.item.ref.get('row')})" for p in unknown)
    if qty_spec == qty_est:
        if unknown:
            found.add("check", "reserve_unknown", f"В смете сказано про запас, но расчёта нет: {said}. "
                      "Числа равны, поэтому проверьте, входит ли запас в проектный объём.")
        return unit, qty_spec, qty_est, None, False
    reserved = [p for p in est if p.item.reserve_base is not None] if len(units) == 1 else []
    design = _sum(_design(p.item) for p in est) if reserved else qty_est
    if reserved and qty_spec == design:
        steps = "; ".join(f"{fmt(p.item.reserve_base)} × {fmt(p.item.reserve_k)} = {_qty(p.item.qty, unit)}"
                          for p in reserved)
        found.add("info", "reserve", f"Количество совпадает с учётом коэффициента из формулы сметы: {steps}.")
        return unit, qty_spec, qty_est, None, True
    if unknown and qty_spec < qty_est:
        found.add("check", "reserve_unknown", f"В спецификации {_qty(qty_spec, unit)}, в смете {_qty(qty_est, unit)}. "
                  f"Смета говорит о запасе без расчёта: {said}. Определить, запас это или расхождение, нельзя.")
        return unit, qty_spec, qty_est, None, False
    plain = [p for p in est if p.item.plain_raw is not None]
    if plain and qty_spec == _sum(p.item.plain_raw * p.item.factor if p.item.plain_raw is not None else p.item.qty
                                  for p in est):
        found.add("check", "coefficient", f"Спецификация ({_qty(qty_spec, unit)}) равна объёму сметы до коэффициента "
                  f"из графы «Коэфф.», а с коэффициентом в смете {_qty(qty_est, unit)}. Формулы запаса нет: решите, "
                  "запас ли это.")
        return unit, qty_spec, qty_est, None, False
    unread_formula = [p for p in est if any(f["code"] == "formula" for f in p.item.flags)]
    if unread_formula:
        found.add("check", "formula_qty", f"В спецификации {_qty(qty_spec, unit)}, в смете {_qty(qty_est, unit)}, "
                  f"но формулу объёма «{unread_formula[0].item.formula}» программа не разобрала: проверьте вручную.")
        return unit, qty_spec, qty_est, None, False
    delta = dec(qty_spec - design)
    basis = f"{_qty(design, unit)} без запаса ({_qty(qty_est, unit)} с коэффициентом)" if reserved else _qty(qty_est, unit)
    text = (f"В спецификации на {_qty(abs(delta), unit)} {'больше' if delta > 0 else 'меньше'}, "
            f"чем в смете: в смете {basis}, в спецификации {_qty(qty_spec, unit)}.")
    if delta < 0 and context["unread_pages"]:
        found.add("check", "unread_page_qty", text + " Часть спецификации не прочитана (страницы "
                  f"{', '.join(map(str, context['unread_pages']))}): недостающее может быть там.")
        return unit, qty_spec, qty_est, None, False
    found.add("diff", "qty", text)
    return unit, qty_spec, qty_est, delta, False


def _check_candidates(spec, est, found):
    kind = _kind(*(spec + est))
    keys = tuple(dict.fromkeys(eom.IDENTITY.get(kind, ()) + eom.CRITICAL.get(kind, ()) + eom.GENERIC))

    def describe(p):
        model = p.mark_key if p.item.doc == "spec" or kind in eom.MODEL_CATEGORIES else ""
        return _signature(p, keys) + (model,)

    for side, other, label in ((spec, est, "спецификации"), (est, spec, "смете")):
        if len(side) < 2 or len({describe(p) for p in side}) < 2:
            continue
        # Объединение допустимо, только если вторая сторона сама показывает слагаемые в формуле
        if len(other) == 1 and other[0].item.parts:
            quantities = sorted(p.item.qty for p in side if p.item.qty is not None)
            if len(quantities) == len(side) and sorted(other[0].item.parts) == quantities:
                found.add("info", "combined",
                          f"Смета объединяет несколько строк в одну, это видно из формулы «{other[0].item.formula}».")
                continue
        found.add("block", "ambiguous", f"Подходит несколько разных строк в {label} ({len(side)}). "
                  "Программа не может сама решить, как их распределить.")


def _evidence(spec, est, found):
    """Насколько надёжно, что это одно и то же изделие. Любое сомнение — ручная проверка."""
    kinds = {p.category for p in spec + est} - {"other"}
    links = {(s.item.uid, e.item.uid): code_link(s, e) for s in spec for e in est}
    designated = any(s.designation and s.designation == e.designation or _same_cabinet(s, e)
                     for s in spec for e in est)
    if len(kinds) > 1:
        found.add("check", "type", f"Тип изделия в названиях разный: в смете «{est[0].item.name}», "
                  f"в спецификации «{spec[0].item.name}». Проверьте, что это одно изделие.")
    for e in est:
        if not e.models or any(links[s.item.uid, e.item.uid] == 2 for s in spec):
            continue
        if any(s.codes for s in spec) and not any(_find(s, m) == 2 for s in spec for m in e.models):
            ours = ", ".join(dict.fromkeys(c for s in spec for c in s.codes))
            found.add("check", "mark", f"Марки различаются: в смете «{', '.join(dict.fromkeys(e.models))}», "
                      f"в спецификации «{ours}». Возможно, это замена: подтвердите.")
    values = set(links.values())
    if 1 in values and 2 not in values:
        found.add("check", "mark", "Марка совпадает только частью обозначения: возможно, это другая модификация.")
    kind = _kind(*(spec + est))
    if not values - {0} and not designated and kind in eom.MODEL_CATEGORIES and kind != "plastron":
        if any(eom.core_words(s.item.name) != eom.core_words(e.item.name) and not _same_type(s, e)
               for s in spec for e in est):
            found.add("check", "weak", "Пара найдена только по похожим названиям, общей марки нет: подтвердите.")
    if 2 not in values:
        _other_differences(spec, est, kind, found)
    if kind != "cable":
        _other_product(spec, est, kind, found)
    for key in eom.SPECIAL:
        if any(key in p.attrs for p in spec) != any(key in p.attrs for p in est) and 2 not in values:
            found.add("check", "nodata", f"Недостаточно данных. {eom.LABELS[key]} названо только в одном документе.")


def _other_product(spec, est, kind, found):
    """Марка в смете совпала, а ресурс расценки называет другое изделие («колодки винтовые» вместо клеммы)."""
    for e in est:
        mark = e.item.mark
        if not mark or find_code(e.item.name, mark) == 2:
            continue
        for s in spec:
            if (code_link(s, e) == 2 and not _same_cabinet(s, e)          # «Корпус» и «Щит» одного типа
                    and not wording.same_subject(s.item.name, e.item.name, kind)):
                found.add("check", "words", f"Марка «{mark}» совпадает, но в смете изделие названо иначе: "
                          f"«{e.item.name[:90]}», а в спецификации «{s.item.name[:90]}». Проверьте, что это одно и то же.")
                return


def _other_differences(spec, est, kind, found):
    """Без общей марки названия не должны расходиться в обозначениях и числах, даже если признак незнаком."""
    def collect(side, read):
        return [read(f"{p.item.name} {p.item.mark if p.item.doc == 'spec' else ''}") for p in side]

    ours, theirs = (set().union(*collect(side, eom.model_tokens)) for side in (spec, est))
    ours -= {p.designation for p in spec}
    theirs -= {p.designation for p in est}
    if ours and theirs and not ours & theirs:
        found.add("check", "mark", "В названиях разные обозначения моделей: возможно, это разные изделия.")
    if kind == "cable":
        return                                  # в названии ресурса расценки свои числа, марка кабеля разобрана
    first, second = collect(spec, eom.unit_numbers), collect(est, eom.unit_numbers)
    for unit in sorted({u for d in first for u in d} & {u for d in second for u in d}):
        mine = set().union(*[d.get(unit, set()) for d in first])
        other = set().union(*[d.get(unit, set()) for d in second])
        if not mine & other:
            found.add("check", "numbers", f"В названиях разные значения в «{unit}»: в смете "
                      f"{', '.join(sorted(other))}, в спецификации {', '.join(sorted(mine))}.")


def _unexplained(spec, est, kind, found):
    """Последняя страховка перед «Совпадает»: без общей марки изделия различия в словах и числах названий
    должны быть объяснены сравненными характеристиками."""
    context = _series(spec, est)
    own = all(any(code_link(s, e) == 2 and not all(mkey(c) in context for c in s.codes) for e in est) for s in spec)
    parsed = kind == "cable" and all("family" in p.attrs and "section" in p.attrs for p in spec + est)
    if own and not parsed:
        return
    shared = [(key, value) for p in spec for key, value in p.attrs.items()
              if any(key in e.attrs and compatible(key, value, e.attrs[key]) for e in est)]
    shared += [(key, e.attrs[key]) for e in est for key in e.attrs if any(key == k for k, _ in shared)]
    only_spec, only_est = wording.leftovers(kind, [(p.item.name, p.item.mark) for p in spec],
                                            [(p.item.name, p.item.mark) for p in est], shared)
    if not any("volts" in p.attrs for p in spec):
        usual = set().union(*[wording.catalogue_numbers(p.attrs) for p in est])
        only_est = [w for w in only_est if w not in usual and not w.startswith("напряжен")]
    if parsed:          # у кабеля с разобранной маркой названия расценок длинные: важны только отличающие слова
        only_spec = [w for w in only_spec if wording.colour_or_build(w)]
        only_est = [w for w in only_est if wording.colour_or_build(w)]
        other_head = False
    else:
        other_head = not all(wording.same_subject(s.item.name, e.item.name, kind) for s in spec for e in est)
    telling = bool(only_est) if parsed else any(wording.telling(w) for w in only_est)
    if not only_spec and not telling and not (other_head and only_est):
        if only_est:
            found.add("info", "detail", f"В смете названо подробнее: {', '.join(only_est[:8])}.")
        return
    parts = []
    if only_spec:
        parts.append(f"только в спецификации — {', '.join(only_spec[:8])}")
    if only_est:
        parts.append(f"только в смете — {', '.join(only_est[:8])}")
    found.add("check", "words", f"В названиях есть различия, которые программа не умеет проверить сама: {'; '.join(parts)}.")


def _several(side) -> list:
    """Мощности, названные только как входная, выходная и тому подобные."""
    return sorted({v for p in side for v in p.attrs.get("power_many", "").split("; ") if v})


def _compare_attributes(spec, est, kind, found, table):
    order = list(eom.IDENTITY.get(kind, ())) + list(eom.CRITICAL.get(kind, ()))
    order += [k for p in spec + est for k in p.attrs if k in eom.LABELS and k not in eom.SPECIAL]
    order += ["power" for p in spec + est if "power_many" in p.attrs]
    wanted = (set(eom.significant(kind)) | set(eom.IDENTITY.get(kind, ())) | {"config", "ratio"}) - set(OPTIONAL)
    for key in dict.fromkeys(order):
        ours = sorted({p.attrs[key] for p in spec if key in p.attrs})
        theirs = sorted({p.attrs[key] for p in est if key in p.attrs})
        if not ours and not theirs or key == "portable" and "да" not in ours + theirs:
            continue
        if key == "fire" and set(ours + theirs) == {"без пометки"}:
            continue
        if key == "power":
            mine, other = _several(spec), _several(est)
            if (mine or other) and (ours or mine) and (theirs or other):
                a, b = set(ours or mine), set(theirs or other)
                fits = a == b if (not ours and not theirs) else (a <= b if not theirs else b <= a)
                row = {"label": eom.LABELS[key], "spec": ", ".join(sorted(a)), "est": ", ".join(sorted(b)),
                       "state": "same" if fits else "unclear"}
                table.append(row)
                if not fits:
                    found.add("check", "nodata", f"Недостаточно данных. Мощность, Вт: в смете {row['est']}, в "
                              f"спецификации {row['spec']}; не ясно, какое значение относится к изделию.")
                continue
            ours, theirs = ours or mine, theirs or other
        label = eom.LABELS.get(key, key)
        row = {"label": label, "spec": ", ".join(ours) or "не указано", "est": ", ".join(theirs) or "не указано"}
        table.append(row)
        if not (spec and est):
            row["state"] = "one"
        elif ours and theirs:
            same = (all(any(compatible(key, a, b) for b in theirs) for a in ours)
                    and all(any(compatible(key, a, b) for a in ours) for b in theirs))
            if not same and key == "duration" and theirs[0].startswith("не менее"):
                minimum = int(theirs[0].split()[2])
                same = all(a.split()[0].isdigit() and int(a.split()[0]) <= minimum for a in ours)
                if not same:
                    row["state"] = "unclear"
                    found.add("check", "nodata", f"Недостаточно данных. {label}: спецификация требует {row['spec']}, "
                              f"в смете сказано только «{row['est']}».")
                    continue
            if not same and key == "color" and "цветной" in theirs:
                row["state"] = "unclear"
                found.add("check", "nodata", f"Недостаточно данных. Цвет: в спецификации {row['spec']}, "
                          "в смете указано только «цветной».")
                continue
            row["state"] = "same" if same else "differ"
            if not same:
                found.add("diff", "attr", f"{label}: в смете {row['est']}, в спецификации {row['spec']}.")
        else:
            row["state"] = "no_est" if ours else "no_spec"
            # «нг» и протяжка у рукава: проект требует, а смета молчит — на проверку; обратное не мешает
            demanded = kind == "hose" and key in ("ng", "pull") and bool(ours)
            if key not in wanted and not demanded:
                continue
            if ours:
                found.add("check", "nodata",
                          f"Недостаточно данных. {label}: в спецификации {row['spec']}, в смете не указано.")
            else:
                found.add("check", "nodata",
                          f"Недостаточно данных. {label}: в смете {row['est']}, в спецификации не указано.")


def _remarks(spec, est, found):
    for p in est:
        for key, marked, described in p.conflicts:
            label = eom.LABELS.get(key, key)
            if p.category == "cable" and key != "family":
                found.add("info", "catalog", f"Для расценки взят ресурс с другим наименованием. {label}: "
                          f"в марке позиции {marked}, в наименовании ресурса {described}.")
            else:
                found.add("check", "selfconflict", f"В самой смете марка и наименование расходятся. {label}: "
                          f"в марке {marked}, в наименовании {described}.")
        if p.item.note and not p.item.reserve_unknown:
            serious = any(word in soft(p.item.note) for word in SERIOUS_NOTE)
            found.add("check" if serious else "info", "note", f"Примечание в смете: «{p.item.note}».")
    for p in spec:
        if re.search(r"учтен\w*\s+в\s+(?:друг\w+\s+)?(?:раздел|смет)|в объем\w* не (?:входит|включ)", soft(p.item.name)):
            found.add("check", "note", f"В спецификации сказано, что позиция учтена в другом месте: «{p.item.name}». "
                      "Проверьте, не посчитана ли она в смете дважды.")
        note = soft(p.item.note)
        if note:
            serious = any(word in note for word in SERIOUS_NOTE) or ("учтен" in note and "раздел" in note)
            found.add("check" if serious else "info", "note", f"Примечание в спецификации: «{p.item.note}».")
        if not est:
            continue
        everything = mkey(" ".join(e.text for e in est))
        for label, value in (("Марка", p.item.mark), ("Артикул", p.item.article), ("Изготовитель", p.item.maker)):
            if value and mkey(value) and mkey(value) not in everything:
                found.add("info", "brand", f"{label} «{value}» в смете не указан{'а' if label == 'Марка' else ''}.")


# Почему позиция ушла на ручную проверку: по этим группам таблицу можно фильтровать
_REASONS = (
    ("unread", {"unread", "unread_page", "unread_page_qty", "units_qty", "formula_qty", "page", "units", "convert",
                "column"}),
    ("doc", {"doc", "sheet"}),
    ("pairing", {"analog", "ambiguous", "mark", "type", "weak", "partial_places", "words", "numbers",
                 "selfconflict", "work", "resource"}),
    ("agent", {"agent", "agent_missing"}),
)


def reason(codes: set) -> str:
    if codes == {"nodata"}:
        return "nodata"
    return next((name for name, members in _REASONS if codes & members), "other")


def summarize(group: dict) -> None:
    """Короткая подпись и одно предложение для таблицы."""
    found = group["findings"]
    codes = {f["code"] for f in found if f["level"] != "info"}
    if group["status"] == "manual":
        short = "не хватает данных" if codes == {"nodata"} else "нужна проверка"
    elif group["status"] == "match":
        short = "с запасом из сметы" if group["reserve"] else ""
    elif "only_spec" in codes:
        short = "нет в смете"
    elif "only_est" in codes:
        short = "нет в спецификации"
    elif group["delta"] is not None:
        short = f"{signed(Decimal(group['delta']))} {group['unit']}"
    else:
        differing = [a for a in group["attrs"] if a.get("state") == "differ"]
        short = "; ".join(f"{a['est']} → {a['spec']}" for a in differing[:2]) or "расхождение"
    group["short"] = short
    group["reason"] = reason(codes) if group["status"] == "manual" else ""
    if group["origin"] == "user" and group["status"] == "match":
        text = "Совпадение подтверждено пользователем."
    else:
        text = next((f["text"] for level in ("block", "diff", "check") for f in found if f["level"] == level), None)
        text = text or next((f["text"] for f in found if f["code"] == "reserve"), "Наименование, характеристики и количество совпадают.")
    group["summary"] = text


def _valid(decision: dict, items: dict) -> bool:
    return all(uid in items and items[uid].fingerprint == fp for uid, fp in decision.get("fp", {}).items())


def _item_key(item: Item) -> str:
    return mkey(f"{item.name} {item.mark}")


def run(spec: Document, est: Document, decisions=(), agent: dict | None = None,
        replacements=(), project: str = "") -> list:
    est = copy.deepcopy(est)
    prepare(spec, est)
    items = {i.uid: copy.deepcopy(i) for i in spec.items + est.items}
    for item in items.values():
        if item.pack and item.unit == "упак":       # размер упаковки назван в самом документе
            before = item.qty
            item.factor, item.unit = item.factor * item.pack, "шт"
            if before is not None:
                item.flags.append({"level": "info", "code": "pack", "text": "Упаковки пересчитаны в штуки по "
                                   f"документу: {fmt(before)} × {fmt(item.pack)} = {fmt(item.qty)} шт."})
    active = [d for d in decisions if _valid(d, items)]
    stale = [d for d in decisions if not _valid(d, items)]
    for d in active:
        if d["type"] == "qty":
            item = items[d["uid"]]
            item.qty_raw = dec(d["value"]) / item.factor
            item.issues = [t for t in item.issues if "оличеств" not in t]
            item.by_hand = True

    profiles = {uid: profile(item) for uid, item in items.items()}
    forced: list = []                       # (множество uid, решение)
    for d in active:
        if d["type"] not in ("link", "split"):
            continue
        uids = set(d["spec"]) | set(d["est"])
        forced = [(g - uids, other) for g, other in forced if g - uids]
        if d["type"] == "link":
            forced.append((uids, d))
        else:
            forced += [({uid}, d) for uid in uids]

    taken = set().union(*[g for g, _ in forced]) if forced else set()
    free = [p for uid, p in profiles.items() if uid not in taken]
    pairs = match([p for p in free if p.item.doc == "spec"], [p for p in free if p.item.doc == "est"])
    pairs = [(s, e, None, partial) for s, e, partial in pairs]
    for uids, d in forced:
        members = [profiles[u] for u in sorted(uids)]
        pairs.append(([p for p in members if p.item.doc == "spec"], [p for p in members if p.item.doc == "est"],
                      d, False))

    seen = {d.get("doc") for d in active if d["type"] == "ack"}
    unread = [p["page"] for p in spec.problems if "column" not in p and f"page:{p['page']}" not in seen]
    context = {"resources": est.resources, "unread_pages": unread,
               "spec": [p for p in profiles.values() if p.item.doc == "spec"],
               "est": [p for p in profiles.values() if p.item.doc == "est"]}
    groups = []
    for ours, theirs, decision, partial in pairs:
        ours.sort(key=lambda p: (p.item.ref.get("page", 0), p.item.uid))
        theirs.sort(key=lambda p: p.item.ref.get("row", 0))
        group = evaluate(ours, theirs, context, partial)
        if decision and decision["type"] == "link":
            group["origin"], group["decision"] = "user", decision["id"]
            for f in group["findings"]:
                if f["code"] in MATCHING_DOUBTS and f["level"] != "info":
                    f["level"], f["text"] = "info", "Сопоставление подтверждено пользователем. " + f["text"]
            group["findings"].add("info", "linked", "Позиции связаны пользователем"
                                  + (f": {decision['reason']}" if decision.get("reason") else "."))
            _restatus(group)
        elif decision:                      # пользователь разделил позиции
            group["origin"], group["decision"] = "user", decision["id"]
        groups.append(group)

    _apply_agent(groups, agent)
    _apply_replacements(groups, profiles, replacements, project)
    _hints(groups, profiles)

    for d in active:
        if d["type"] not in ("confirm", "reject"):
            continue
        target = group_id(d["spec"], d["est"])
        for group in groups:
            if group["id"] != target:
                continue
            group["origin"], group["decision"], group["proposal"] = "user", d["id"], None
            if d["type"] == "confirm":
                if any(f["code"] == "unread" and f["level"] == "block" for f in group["findings"]):
                    continue                # без количества подтверждать нечего
                for f in group["findings"]:
                    if f["level"] != "info":
                        f["level"], f["text"] = "info", "Принято пользователем: " + f["text"]
                group["findings"].add("info", "confirmed", f"Подтверждено пользователем. Причина: {d.get('reason') or 'не указана'}.")
                group["status"] = "match"
            else:
                group["findings"].add("diff", "rejected", "Пользователь отметил как расхождение"
                                      + (f": {d['reason']}" if d.get("reason") else "."))
                group["status"] = "diff"

    for d in stale:
        touched = set(d.get("fp", {}))
        for group in groups:
            if touched & set(group["spec"] + group["est"]):
                group["findings"].add("check", "stale", "Ранее принятое решение не применено: исходная строка изменилась.")
                _restatus(group)
    for uid, item in items.items():
        if item.by_hand:
            for group in groups:
                if uid in group["spec"] + group["est"]:
                    group["findings"].add("info", "by_hand", f"Количество вписано вручную: {_qty(item.qty, item.unit)}.")
                    group["origin"] = "user"
                    if not group["decision"]:
                        group["decision"] = next((d["id"] for d in reversed(active)
                                                  if d["type"] == "qty" and d["uid"] == uid), None)
    for problem in spec.problems:
        groups.append(_page_group(problem, active))
    for problem in est.problems:
        groups.append(_sheet_group(problem, active))
    groups += _document_groups(spec, est, active)
    for group in groups:
        summarize(group)
    order = {"diff": 0, "manual": 1, "match": 2}
    groups.sort(key=lambda g: order[g["status"]])
    return groups


def _restatus(group: dict) -> None:
    levels = {f["level"] for f in group["findings"]}
    group["status"] = "manual" if "block" in levels else "diff" if "diff" in levels else "manual" if "check" in levels else "match"


def _document_groups(spec: Document, est: Document, decisions: list) -> list:
    """Объект и редакция сравниваются, только если оба документа называют их прямо."""
    result = []
    for key, title, what in (("object", "Документы по разным объектам", "объект"),
                             ("revision", "Разные редакции документов", "редакция")):
        ours, theirs = spec.meta.get(key), est.meta.get(key)
        if not ours or not theirs or mkey(ours) == mkey(theirs):
            continue
        mark = f"{key}:{mkey(ours)}:{mkey(theirs)}"
        found = Findings()
        text = (f"{title}: в смете {what} «{theirs}», в спецификации — «{ours}». "
                "Убедитесь, что выбраны нужные файлы.")
        accepted = next((d for d in decisions if d["type"] == "ack" and d.get("doc") == mark), None)
        if accepted:
            found.add("info", "confirmed",
                      f"Подтверждено пользователем. Причина: {accepted.get('reason') or 'не указана'}. {text}")
        else:
            found.add("block", "doc", text)
        group = _service_group(f"doc-{key}|", "doc", f"{title}: {theirs} и {ours}", found)
        group["doc"] = mark
        if accepted:
            group.update(status="match", origin="user", decision=accepted["id"])
        result.append(group)
    return result


def _sheet_group(problem: dict, decisions: list) -> dict:
    mark = f"sheet:{problem['sheet']}"
    found = Findings()
    accepted = next((d for d in decisions if d["type"] == "ack" and d.get("doc") == mark), None)
    if accepted:
        found.add("info", "confirmed", f"Подтверждено пользователем. Причина: {accepted.get('reason') or 'не указана'}. "
                  f"{problem['text']}")
    else:
        found.add("block", "sheet", problem["text"])
    group = _service_group(f"sheet-{problem['sheet']}|", "sheet", f"Скрытый лист сметы «{problem['sheet']}»", found)
    group["doc"] = mark
    if accepted:
        group.update(status="match", origin="user", decision=accepted["id"])
    return group


def _service_group(identifier: str, category: str, title: str, found) -> dict:
    """Строка отчёта не о позиции: о странице или о документах целиком."""
    return {"id": identifier, "status": "manual", "origin": "rules", "category": category, "title": title,
            "spec": [], "est": [], "unit": "", "qty_spec": "", "qty_est": "", "qty_note": "", "delta": None,
            "reserve": False, "findings": found, "attrs": [], "agent": None, "proposal": None, "decision": None}


def _page_group(problem: dict, decisions: list) -> dict:
    number, column = problem["page"], problem.get("column")
    mark = f"column:{number}:{mkey(column)}" if column else f"page:{number}"
    category = "column" if column else "page"
    found = Findings()
    accepted = next((d for d in decisions if d["type"] == "ack" and d.get("doc") == mark), None)
    if accepted:
        found.add("info", "confirmed", f"Подтверждено пользователем. Причина: {accepted.get('reason') or 'не указана'}. "
                  f"{problem['text']}")
    else:
        found.add("block", category, problem["text"])
    title = (f"Страница {number} спецификации: не распознан столбец «{column}»" if column
             else f"Страница {number} спецификации: нужна ручная проверка")
    group = _service_group(f"{category}{number}|{mkey(column or '')}", category, title, found)
    group.update(page=number, doc=mark)
    if accepted:
        group.update(status="match", origin="user", decision=accepted["id"])
    return group


def _apply_agent(groups: list, agent: dict | None) -> None:
    if not agent:
        return
    verdicts = agent.get("groups", {})
    for group in groups:
        verdict = verdicts.get(group["id"])
        if verdict:
            group["agent"] = verdict
            if verdict["verdict"] == "check" and group["status"] == "match":
                group["findings"].add("check", "agent", "Агент советует проверить: " + verdict["explanation"])
                _restatus(group)
        elif group["id"] in agent.get("expected", []) and group["status"] == "match":
            group["findings"].add("check", "agent_missing", "Агент не дал заключение по этой позиции.")
            _restatus(group)
    for suggestion in agent.get("suggestions", []):
        uids = set(suggestion["spec"]) | set(suggestion["est"])
        involved = [g for g in groups if uids & set(g["spec"] + g["est"])]
        # предложение действует, только пока эти позиции не нашли себе пару
        if not involved or any(g["spec"] and g["est"] for g in involved):
            continue
        if set().union(*[set(g["spec"] + g["est"]) for g in involved]) != uids:
            continue
        for group in involved:
            group["proposal"] = suggestion
            group["findings"].add("block", "analog", "Возможно, это одна и та же позиция. " + suggestion["reason"])
            _restatus(group)


def _apply_replacements(groups: list, profiles: dict, replacements, project: str) -> None:
    for known in replacements:
        if known.get("project") == project:
            continue
        spec_hits = [u for u, p in profiles.items() if p.item.doc == "spec" and _item_key(p.item) == known["spec_key"]]
        est_hits = [u for u, p in profiles.items() if p.item.doc == "est" and _item_key(p.item) == known["est_key"]]
        if not spec_hits or not est_hits:
            continue
        spec_uid, est_uid = spec_hits[0], est_hits[0]
        reason = (f"Такая замена уже подтверждалась в проекте «{known.get('project', '')}» "
                  f"(причина: {known.get('reason') or 'не указана'}). Для этого проекта проверьте повторно.")
        for group in groups:
            if spec_uid in group["spec"] and est_uid in group["est"]:
                group["findings"].add("info", "known", reason)
            elif (spec_uid in group["spec"] and not group["est"]) or (est_uid in group["est"] and not group["spec"]):
                group["proposal"] = group["proposal"] or {"spec": [spec_uid], "est": [est_uid], "reason": reason}
                group["findings"].add("block", "analog", reason)
                _restatus(group)


# Характеристики, равенство которых говорит, что две строки без пары могут быть одним изделием
_CLUE_KEYS = ("va", "capacity", "volts", "current", "power", "temp", "dims", "diameter", "poles", "section")


def _clues(spec: Profile, est: Profile) -> tuple | None:
    """(вес, чем похожи) для двух строк, которые правила не связали. None — предлагать нечего."""
    if spec.item.unit != est.item.unit:
        return None
    if any(spec.places[k] != est.places[k] for k in spec.places if k in est.places):
        return None
    if spec.designation and est.designation and spec.designation != est.designation:
        return None
    kind = _kind(spec, est)
    if _differences(spec, est, eom.IDENTITY.get(kind, ()) + eom.CRITICAL.get(kind, ()) + eom.GENERIC):
        return None

    def read(p):
        text = f"{p.item.name} {p.item.mark}"
        marks = eom.type_marks(text) | eom.model_tokens(text) | {mkey(c) for c in p.codes + p.models}
        plain = re.sub(r"(?<![a-zа-я])ip\s*\d\d", " ", re.sub(r"(?<=\d)\.(?=\d)", ",", eom.strip_prefix(text)))
        return ({m for m in marks if len(m) >= 3 and not m.startswith("ip")}, set(re.findall(r"\d+(?:,\d+)?", plain)),
                eom.core_words(text))

    (marks_a, numbers_a, words_a), (marks_b, numbers_b, words_b) = read(spec), read(est)
    marks = marks_a & marks_b
    if marks_a and marks_b and not marks:
        return None                                       # у изделий разные обозначения
    if not marks and eom.is_accessory(spec.item.name) != eom.is_accessory(est.item.name):
        return None                                       # изделие и принадлежность к нему
    if spec.category != est.category and "other" not in (spec.category, est.category) and not marks:
        return None
    words = sorted({a for a in words_a for b in words_b if a == b or len(a) >= 5 and a[:5] == b[:5]})
    numbers = sorted(numbers_a & numbers_b)
    equal = [k for k in _CLUE_KEYS if k in spec.attrs and spec.attrs.get(k) == est.attrs.get(k)]
    same_qty = spec.item.qty is not None and spec.item.qty == est.item.qty
    facts = max(len(numbers), len(equal)) + same_qty
    if not (marks and (words or facts) or words and facts >= 2 or len(words) >= 2 and facts):
        return None
    said = []
    if marks:
        said.append("обозначение")
    if words:
        said.append("слова в названии")
    if numbers or equal:
        said.append("значения " + ", ".join(numbers[:5]) if numbers else "характеристики")
    if same_qty:
        said.append("количество")
    return 10 * len(marks) + 2 * len(words) + facts, ", ".join(said)


def _hints(groups: list, profiles: dict) -> None:
    """Две строки «только в одном документе», которые явно похожи, не должны выглядеть как две пропажи.

    Связывает их только человек; здесь обе строки получают подсказку и уходят на проверку.
    """
    def alone(side, other):
        return [(g, profiles[g[side][0]]) for g in groups
                if len(g[side]) == 1 and not g[other] and not g["proposal"] and g["origin"] != "user"]

    found = {}
    for gs, spec in alone("spec", "est"):
        for ge, est in alone("est", "spec"):
            clue = _clues(spec, est)
            if clue:
                found[spec.item.uid, est.item.uid] = (clue[0], clue[1], gs, ge)

    def best(position, uid):
        options = sorted(((v[0], k) for k, v in found.items() if k[position] == uid), reverse=True)
        return options[0][1] if options and (len(options) == 1 or options[0][0] > options[1][0]) else None

    for key, (_, reason, gs, ge) in list(found.items()):
        if best(0, key[0]) != key or best(1, key[1]) != key:
            continue
        proposal = {"spec": [key[0]], "est": [key[1]],
                    "reason": f"Совпадают: {reason}. Программа не уверена и сама их не связала."}
        for group in (gs, ge):
            group["proposal"] = proposal
            group["findings"].add("block", "analog", "Возможно, это одна и та же позиция. " + proposal["reason"])
            _restatus(group)


def counts(groups: list) -> dict:
    result = {"diff": 0, "manual": 0, "match": 0, "all": len(groups)}
    for group in groups:
        result[group["status"]] += 1
    return result
