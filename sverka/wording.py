"""Страховка от тихого «Совпадает»: что в двух названиях осталось непроверенным.

Характеристики, которые программа умеет разбирать, сравниваются в engine. Здесь собирается
всё остальное: слова и числа, которые есть в названии только одной стороны и не объяснены
сравненной характеристикой. Неизвестное различие — повод для проверки, а не для «Совпадает».
"""
from __future__ import annotations

import re

from .eom import ZONE_PREFIX, _head, stem, strip_prefix

# Разные записи одного и того же
_SAME = (
    (r"(?<![a-zа-я])led(?![a-zа-я])", "светодиодный"),
    (r"гофротруб\w*", "труба гофрированная"),
    (r"панел\w+ светодиодн\w+|светодиодн\w+ панел\w+", "светильник светодиодный"),
    (r"рукав\w* металлическ\w+|металлическ\w+ рукав\w*", "металлорукав"),
    (r"(?:держател\w*|крепеж\w*)[- ]клипс\w*", "клипса"),
    (r"кабельн\w+ короб\w*|короб\w* кабельн\w+|кабельн\w+ канал\w*|канал\w* кабельн\w+|кабель-канал\w*|миниканал\w*|"
     r"(?<![а-я])короб(?:а|ы)?(?![а-я])", "канал"),
    (r"монтаж[ае]?(?![а-я])|проводк[иуа](?![а-я])|прокладк[иуа](?![а-я])", "установки"),
    (r"с\s*/\s*з(?![а-я])|с заземляющ\w+ контакт\w*", "с заземлением"),
    (r"с зондом", "с протяжкой"),
    (r"х-к[аи]", "характеристика"),
    (r"водогазопроводн\w*", "вгп"),
    (r"(?<![а-я])пкс(?![а-я])", "отключающая способность"),
    (r"устройств\w* защитн\w* отключени\w*|выключател\w* дифференциальн\w+ тока(?:\s*\(\s*(?:узо|вдт)\s*\))?", "узо"),
    (r"(?:автоматическ\w+ выключател\w* дифференциальн\w+ тока(?:\s*\(\s*авдт\s*\))?|дифференциальн\w+ автомат\w*|"
     r"диф\.\s?автомат\w*)", "авдт"),
    (r"(?<![а-я])автомат(?:ы)?(?![а-я])", "автоматический выключатель"),
    (r"желто\s*-\s*зелен|(?<![а-я])ж\s*/\s*з(?![а-я])", "желтозелен"),
)
_BOX_SAME = (r"распаечн\w+|распаячн\w+|ответвительн\w+|распределительн\w+|разветвительн\w+", "распаячная")
_FILLER = ("для", "или", "под", "при", "без", "не", "менее", "более", "марка", "марки", "маркой", "исполнение",
           "исполнения", "исполнении", "серия", "серии", "электрический", "металлический", "пластмассовый",
           "пластиковый", "модульный", "силовой", "медный", "жилами", "цоколь", "установки", "установка",
           "изделие", "кабельный", "тип", "типа", "штепсельный", "гибкий", "размеры", "размером", "мм", "шт", "квт", "ква",
           "число", "количество", "номинальный", "степень", "стационарный")
_BRANDS = ("атлас", "atlas", "iek", "иэк", "ekf", "legrand", "schneider", "electric", "systeme", "abb", "dkc", "дкс",
           "werkel", "вессен", "tdm", "keaz", "кэаз", "chint", "navigator", "gauss", "dekraft", "энергомера",
           "промэко", "световые", "технологии")
# Стандарты, климатическое исполнение и внутренний диаметр ничего не говорят о замене изделия
_NOISE = (r"гост\s*(?:р\s*)?(?:iec\s*|мэк\s*)?[\d.\-]+|(?<![а-я])ту\s*\d[\d.\-]*|(?<![а-я])(?:ухл|ух л|хл|у)\s?[1-5](?:\.\d)?"
          r"(?![\dа-я])|внутренн\w+ диаметр\w*[^\d]{0,12}\d+(?:[,.]\d+)?(?:\s*мм)?")
# «Автоматический выключатель — освещение»: после тире у аппаратов пишут назначение линии, а не изделие
_PURPOSE_AFTER_DASH = ("breaker", "diffbreaker", "contactor", "meter")
# Слова, которые описывают характеристику: объяснены, только если она сравнена в обоих названиях
_EXPLAINS = {
    "ip": "защит оболочк ip", "current": "ток сила", "curve": "характеристик кривая",
    "ka": "отключающ способност предельн коммутационн", "poles": "полюс полюсов однополюсн двухполюсн трехполюсн "
    "четырехполюсн", "leakage": "утечк дифференциальн ток", "device": "авдт узо вдт дифференциальн устройств "
    "защитн отключени автоматическ выключател ток", "mounting": "скрыт открыт внутренн наружн",
    "gang": "одноместн двухместн трехместн четырехместн одинарн двойн тройн пост мест местная постов",
    "keys": "клавиш клавиша клавишн одноклавишн двухклавишн трехклавишн",
    "ground": "заземлени заземл заземляющ контакт защитн", "color": "цвет белая белый алюминий алюмини кремовый "
    "серый черный желтозелен зеленый синий красный", "power": "мощност вт", "temp": "цветовая температура",
    "dims": "габарит", "diameter": "диаметр наружн внутренн", "pipe_material": "пвх пнд поливинилхлорид "
    "поливинилхлоридн полиэтилен из полипропилен стальной", "pull": "протяжк протяжкой",
    "perforated": "перфорированн неперфорированн", "cover": "крышк крышкой", "shutter": "шторк шторок защитн",
    "indicator": "индикатор индикатором подсветк подсветкой", "duration": "время работы режиме аварийном час часа "
    "часов мин", "volts": "напряжение напряжением переменного переменный", "posts": "одноместн двухместн трехместн "
    "пост постов модуль модуля модулей", "holes": "отверстий отверстия контактов соединений крепежные",
    "config": "pe ре схема полюс", "va": "полная мощност ва", "capacity": "емкость емкостью",
}
# То, что чаще всего и отличает одно изделие от другого: заметно, даже если названо только в смете
_TELLING = ("проходн перекрестн аварийн взрывозащ огнестойк селективн подсветк индикатор датчик таймер влагозащ "
            "морозостойк уличн переносн двустенн гладк жестк лестничн проволочн перфорированн неперфорированн "
            "усиленн тяжел бронирован экранирован поворотн внутренн внешн левый правый герметичн "
            "антивандальн заземл шторк диммир регулир")
_UNITS = r"(?<=\d)\s*(?:мм2|мм²|мм|см|квт|вт|ква|ва|ка|ма|ач|лм|мин|шт|м|а|в|к|ч)(?![a-zа-я0-9])"


def _stems(text: str) -> set:
    return {stem(w) for w in text.split()}


_FILLER_STEMS = {stem(w) for w in _FILLER} | set(_BRANDS)
_EXPLAIN_STEMS = {key: _stems(value) | set(value.split()) for key, value in _EXPLAINS.items()}
_TELLING_STEMS = _stems(_TELLING) | set(_TELLING.split())


def _normal(name: str, kind: str) -> str:
    name = ZONE_PREFIX.sub("", name or "")
    if kind in _PURPOSE_AFTER_DASH:
        name = re.sub(r"\s+[—–]\s+([^\d,;]+)(?=[,;]|$)", _purpose, name)
    t = re.sub(_NOISE, " ", strip_prefix(name))
    t = re.sub(r"(?<=\d)\.(?=\d)", ",", t)
    for pattern, value in _SAME + ((_BOX_SAME,) if kind == "box" else ()):
        t = re.sub(pattern, value, t)
    return t


def _purpose(match) -> str:
    """Назначение линии выбрасывается, только если в нём нет слов, отличающих изделие."""
    words = {stem(w) for w in re.findall(r"[a-zа-я]{3,}", match.group(1).lower())}
    return match.group(0) if words & _TELLING_STEMS else ""


def _read(text: str, kind: str) -> tuple:
    """({основа: слово как в тексте}, числа) одного названия или марки."""
    t = _normal(text, kind)
    t = re.sub(r"(?<![a-z])ip\s*[-х]?\s*(?=\d\d)", " ip ", t)
    extra = set(re.findall(r"(?<![a-zа-я])(?:i{1,3}|iv|vi{0,3}|n|pe|s|a|c)(?![a-zа-я])(?=\s*\+)|(?<=\+)\s*"
                           r"(?:i{1,3}|iv|vi{0,3}|n|pe)(?![a-zа-я])|(?<=класс )(?:i{1,3}|iv)(?![a-zа-я])", t))
    words = {w: w for w in re.findall(r"\(\s*(мк|ок)\s*\)", t)}
    t = re.sub(_UNITS, " ", t)
    numbers = set()
    for value, suffix in re.findall(r"(\d+(?:,\d+)?)([se](?![a-zа-я]))?", t):
        value = value.rstrip("0").rstrip(",") if "," in value else value
        numbers.add(value + suffix)
    for word in re.findall(r"(?<![a-zа-я])[a-zа-я]{3,}(?![a-zа-я])", t):
        words.setdefault(stem(word), word)
    for word in extra:
        words.setdefault(word.strip(), word.strip())
    return {key: value for key, value in words.items() if key not in _FILLER_STEMS}, numbers


def _explained(attrs: list) -> tuple:
    """Слова и числа характеристик, которые названы и совпали в обоих названиях."""
    words, numbers = set(), set()
    for key, value in attrs:
        words |= _EXPLAIN_STEMS.get(key, set())
        found = re.findall(r"\d+(?:,\d+)?", re.sub(r"(?<=\d)\s(?=\d{3}(?!\d))", "", value))
        numbers |= set(found)
        if key in ("power", "va"):                      # «3 кВА» и «3000 ВА»
            numbers |= {f"{int(v) / 1000:g}".replace(".", ",") for v in found if v.isdigit() and int(v) % 100 == 0}
        if key == "voltage":
            numbers |= {{"0,66": "660", "1": "1000"}.get(v, v) for v in found}
        if key == "duration":
            numbers |= {str(int(v) // 60) for v in found if int(v) % 60 == 0}
    return words, numbers


def leftovers(kind: str, spec: list, est: list, shared: list) -> tuple:
    """spec, est — [(название, марка)]; shared — [(характеристика, значение)], совпавшие в обеих сторонах.

    Ищется то, что есть в названии одной стороны и чего нет ни в названии, ни в марке другой.
    Возвращает (что названо только в спецификации, что только в смете).
    """
    def collect(side, marks):
        words, numbers = {}, set()
        for name, mark in side:
            w, n = _read(name, kind)
            words.update(w)
            numbers |= n
            w, n = _read(mark, kind)
            if marks:
                words.update(w)
                numbers |= n
            else:                           # в марке спецификации часто дописывают исполнение
                words.update({key: value for key, value in w.items() if key in _TELLING_STEMS})
        return words, numbers

    known_words, known_numbers = _explained(shared)
    result = []
    for mine, other in ((spec, est), (est, spec)):
        words, numbers = collect(mine, False)
        all_words, all_numbers = collect(other, True)
        unseen = sorted(_SHOWN.get(words[key], words[key]) for key in set(words) - set(all_words) - known_words)
        result.append(unseen + sorted(numbers - all_numbers - known_numbers))
    return result[0], result[1]


_SHOWN = {"желтозелен": "желто-зеленый", "желтозеленый": "желто-зеленый"}


def telling(item: str) -> bool:
    return item[:1].isdigit() or _stem_of(item) in _TELLING_STEMS or item in ("мк", "ок")


def _stem_of(word: str) -> str:
    return stem(word.replace("-", ""))


def same_subject(first: str, second: str, kind: str) -> bool:
    """Главное слово каждого названия есть в другом. «Крышка лотка» и «Лоток» — разные изделия."""
    def read(name):
        text = _normal(name, kind)
        return stem(_head(text)), {stem(w) for w in re.findall(r"[a-zа-я]{3,}", text)}

    (head_a, words_a), (head_b, words_b) = read(first), read(second)
    return head_a in words_b and head_b in words_a


def catalogue_numbers(attrs: dict) -> set:
    """Напряжение сети сметные названия приписывают почти ко всему."""
    return set(re.findall(r"\d+", attrs.get("volts", "")))


_CABLE_TELLING = _stems("экранированный бронированный огнестойкий плоский гибкий белый синий черный желтозелен "
                        "зеленый красный голубой коричневый серый")


def colour_or_build(word: str) -> bool:
    return _stem_of(word) in _CABLE_TELLING - {stem("гибкий")}
