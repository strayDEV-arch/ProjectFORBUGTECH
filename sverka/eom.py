"""Правила раздела ЭОМ: какие бывают позиции и по каким характеристикам их сравнивать.

Для другого раздела (ОВ, ВК, СС) нужен такой же модуль с теми же именами:
LABELS, IDENTITY, CRITICAL, GENERIC, MODEL_CATEGORIES, category(), attributes(),
significant(), designation(), locations().
"""
from __future__ import annotations

import re

from .normalize import dec, fmt, mkey, soft

LABELS = {
    "family": "Тип кабеля", "section": "Жилы и сечение", "fire": "Пожарная маркировка", "flat": "Исполнение",
    "material": "Материал жил", "voltage": "Напряжение, кВ", "conductors": "Состав жил", "poles": "Число полюсов", "config": "Схема полюсов", "ratio": "Коэффициент трансформации",
    "current": "Номинальный ток, А", "leakage": "Ток утечки, мА", "curve": "Характеристика срабатывания",
    "ka": "Отключающая способность, кА", "portable": "Переносная", "gang": "Число мест", "mounting": "Монтаж",
    "ip": "Степень защиты", "color": "Цвет", "volts": "Напряжение, В", "keys": "Число клавиш",
    "posts": "Число постов", "dims": "Размеры, мм", "diameter": "Диаметр, мм", "width": "Ширина, мм",
    "thickness": "Толщина, мм", "power": "Мощность, Вт", "va": "Полная мощность, ВА", "capacity": "Ёмкость, А·ч",
    "temp": "Цветовая температура, К", "duration": "Время работы", "holes": "Число отверстий / контактов",
    "cover": "Крышка", "ground": "Заземление", "shutter": "Защитная шторка", "indicator": "Индикатор",
    "pull": "Протяжка", "install": "Способ установки", "fireproof": "Огнестойкое исполнение",
    "exproof": "Взрывозащищённое исполнение", "ng": "Не распространяет горение (нг)",
    "ngclass": "Категория нераспространения горения", "cold": "Холодостойкое исполнение (ХЛ)",
    "wire": "Тип жилы", "device": "Тип защитного аппарата", "rcd": "Тип по виду тока утечки",
    "pipe_material": "Материал", "duty": "Серия по прочности", "perforated": "Перфорация",
}

# Характеристики, различие в которых означает другую позицию
IDENTITY = {
    "cable": ("family", "section", "fire", "material", "ng"), "breaker": ("poles", "current"),
    "diffbreaker": ("poles", "current", "leakage", "device"), "socket": ("portable", "gang", "mounting", "current"),
    "switch": ("keys", "mounting"), "frame": ("posts",), "box": ("dims",), "pipe": ("diameter",),
    "hose": ("diameter",), "channel": ("dims",), "tape": ("width",), "clip": ("diameter",), "tray": ("dims",),
}
# Различие в этих характеристиках — расхождение
CRITICAL = {
    "cable": ("flat", "voltage", "conductors", "ngclass", "cold", "wire", "color"), "breaker": ("curve", "ka"),
    "diffbreaker": ("curve", "ka", "device", "rcd"),
    "socket": ("ip", "color", "volts"), "switch": ("current", "color", "ip"), "frame": ("color",),
    "box": ("ip",), "enclosure": ("dims", "ip"), "fixture": ("dims", "ip", "power", "volts", "temp"),
    "bap": ("duration",), "contactor": ("poles", "current", "volts"), "tape": ("thickness",),
    "bus": ("holes", "current"), "ups": ("power", "va", "volts"), "battery": ("capacity", "volts"),
}
# Числовые и явно противоположные признаки сравниваются у позиций любого типа
GENERIC = ("config", "ratio", "device", "rcd", "pipe_material", "duty", "perforated", "ng", "ngclass", "wire", "ip", "volts", "current", "leakage", "poles", "curve", "ka", "power", "va", "capacity", "temp",
           "dims", "diameter", "section", "holes", "width", "thickness", "material", "cover", "ground",
           "shutter", "indicator", "pull", "install")
# Значение есть только в одном документе — «Недостаточно данных»
REQUIRED = {
    "cable": ("voltage", "conductors", "section", "ng", "ngclass", "cold"), "breaker": ("curve", "ka", "poles", "current"),
    "diffbreaker": ("curve", "ka", "poles", "current", "leakage", "device", "rcd"), "socket": ("gang", "mounting", "current", "color"),
    "switch": ("current", "keys", "mounting", "color"), "frame": ("posts", "color"), "box": ("dims",),
    "pipe": ("diameter", "pipe_material"),
    "hose": ("diameter",), "channel": ("dims",), "clip": ("diameter",), "tape": ("width", "thickness"), "tray": ("dims", "perforated"),
    "enclosure": ("dims",), "fixture": ("dims", "power", "temp"), "bap": ("duration",),
    "contactor": ("poles", "current", "volts"), "ups": ("power", "va"), "battery": ("capacity", "volts"),
    "bus": ("holes",), "other": ("volts", "current", "power", "capacity", "va", "poles"),
}
# Позиции, которые определяются маркой, а не набором характеристик
MODEL_CATEGORIES = ("enclosure", "fixture", "bap", "terminal", "bus", "blank", "insulator", "ups",
                    "battery", "meter", "contactor", "plastron", "other")
# Исполнения, которые нельзя молча считать одинаковыми, если марки не совпали
SPECIAL = ("fireproof", "exproof")

ZONE_PREFIX = re.compile(r"^\s*распределительный щит\s*[—–-]\s*", re.I)
# «QF12. », «ЩР-1: » перед названием — обозначение, а не часть названия
_PREFIX = re.compile(r"^\s*[a-zа-я]{1,5}[- ]?\d{1,4}(?:[.\-]\d+)*\s*[.:]\s+")
_ADJECTIVE = re.compile(r"(ый|ий|ой|ая|яя|ое|ее|ые|ие|ого|его|ую|юю|ых|их)$")
_PANEL = r"(?<![а-яa-z])(щр|щро|що|щао|щс|щсу|щу|щм|щк|щэ|щв|щап|щавр|вру|грщ)\s*-?\s*(\d+(?:[.\-/]\d+)*)"
_PLACES = (
    ("этаж", r"(?:этаж\w{0,3}|\bэт\.)\s*№?\s*(-?\d+)(?!\d|[,.]\d|\s*х)"),
    ("этаж", r"(?<!\d)(?<!\d[,.])(?<![х])(-?\d+)\s*-?(?:й|м|ом|ого|ем)?\s*этаж[еау]?(?![а-я])"),
    ("этаж", r"(подвал|чердак|техподполь|кровл)"),
    ("зона", r"\bзон[аеуы]\s*№?\s*(\d+|[a-zа-я])(?![a-zа-я0-9])"),
    ("секция", r"(?:секци[яию]|подъезд[ае]?|корпус[ае]?)\s*№?\s*(\d+)(?!\d|[,.]\d|\s*х)"),
    ("помещение", r"(?:\bпом\.|помещени[еия])\s*№?\s*(\d+[a-zа-я]?)"),
    ("квартира", r"квартир[аеуы]?\s*№?\s*(\d+)(?!\d)"),
    ("отметка", r"\bотм\.?\s*([+\-±]?\s*\d+[.,]\d+)"),
)
_WORK_NOUNS = ("монтаж", "демонтаж", "прокладка", "установка", "подключение", "присоединение", "пусконаладочн",
               "пуско-наладочн", "наладка", "измерени", "испытани", "пробивк", "сверлени", "затягивани",
               "разделка", "заделка", "окраска")


# Сокращения проектных и сметных названий. Без них «Св-к» и «Светильник» стали бы двумя разными позициями.
_SHORT = tuple((re.compile(r"(?<![a-zа-я0-9])" + pattern), full) for pattern, full in (
    (r"(?:авт\.\s*выкл(?:ючатель|\.)|выкл(?:ючатель|\.)\s*авт\.|авт\.\s*выключатель)", "автоматический выключатель "),
    (r"выкл\.", "выключатель "),
    (r"каб\.", "кабель "),
    (r"св-(?:ник|к)(?:и|ов)?(?![а-я])\.?", "светильник "),
    (r"(?:светодиод\.|св/д(?![а-я]))", "светодиодный "),
    (r"гофр(?:а|ы)(?![а-я])", "труба гофрированная "),
    (r"гофр\.", "гофрированная "),
    (r"тр\.\s*(?=гофр|пвх|пнд|стальн)", "труба "),
    (r"(?:расп|распред)\.", "распаячная "),
    (r"кор\.", "коробка "),
    (r"неперф\.", "неперфорированный "),
    (r"перф\.", "перфорированный "),
    (r"скр\.", "скрытой "),
    (r"откр\.", "открытой "),
    (r"уст\.", "установки "),
    (r"з/к(?![а-я])", "заземляющим контактом"),
    (r"эл\.", "электрический "),
    (r"р3(?=-?ц)", "рз"),
    (r"изолент\w*", "лента изоляционная "),
    (r"подрозетник\w*", "коробка установочная "),
    (r"(?<![a-zа-я0-9])ибп(?![a-zа-я])", "источник бесперебойного питания "),
    (r"термоусадк\w*", "трубка термоусаживаемая "),
    (r"устройств\w* защиты от импульсных перенапряжений", "узип "),
    (r"стал[ьи] полосов\w+", "полоса стальная "),
    (r"стал[ьи] углов\w+(?:\s+равнополочн\w+)?", "уголок стальной "),
    (r"из (оцинкованн\w+ )?стали(?![а-я])", r"стальной \1"),
    (r"(шин[аы]\s+)n(?![a-zа-я0-9])", r"\1нулевая "),
    (r"прибор\w* уч[её]та(?!\s+(?:вод|тепл|газ))(?:\s+электр\w+(?:\s+энергии)?)?", "счетчик "),
    (r"(розетк\w*\s+)([1-4])-я(?![а-я])", r"\1\2-местная"),
))


def strip_prefix(text: str) -> str:
    t = _PREFIX.sub("", soft(ZONE_PREFIX.sub("", text or "")))
    for pattern, full in _SHORT:
        t = pattern.sub(full, t)
    return re.sub(r"\s+", " ", t).strip()


def _head(text: str) -> str:
    """Главное слово названия: прилагательные перед ним пропускаются."""
    for word in re.findall(r"[a-zа-я0-9\-]+", text):
        if any(c.isdigit() for c in word):
            continue
        if _ADJECTIVE.search(word) and not word.endswith(("ние", "тие", "вие", "лие")):
            continue
        return word
    return ""


# «Заглушка для кабель-канала», «шина для автоматических выключателей» — не канал и не автомат
_ACCESSORY = ("заглушк", "крышк", "перегородк", "угол", "углы", "уголок", "уголки", "поворот", "тройник", "муфт",
              "соединител", "отвод", "накладк", "разделител", "суппорт", "фиксатор", "переходник", "катушк",
              "приставк", "рукоятк", "привод", "ввод", "вводы", "комплект", "набор", "шин", "кронштейн", "консол",
              "стойк", "подвес", "кожух", "табличк", "наклейк", "ключ", "замок")


def is_accessory(name: str) -> bool:
    return _head(strip_prefix(name)).startswith(_ACCESSORY)


def category(text: str) -> str:
    t = strip_prefix(text)
    head = _head(t)
    part = head.startswith(_ACCESSORY)
    main = re.split(r"(?<![а-я])для(?![а-я])", t)[0]      # то, что после «для», называет не само изделие

    def has(*parts):
        return not part and any(word in main for word in parts)

    rules = (
        ("plastron", has("пластрон")),
        ("bap", t.startswith("бап") or has("блок аварийного")),
        ("clip", head.startswith(("клипс", "держател", "скоб")) or "клипс" in head),
        ("channel", has("кабель-канал", "кабельный короб", "короб кабельный", "кабельный канал", "канал кабельный",
                        "миниканал") or head == "короб"),
        ("hose", has("металлорукав") or head == "рукав" and has("металл")),
        ("pipe", head.startswith(("труб", "гофротруб")) and not has("термоусаж")),
        ("tray", head.startswith(("лоток", "лотк"))),
        ("box", head.startswith("коробк")),
        ("cable", head in ("кабель", "кабели", "провод", "провода")),
        ("diffbreaker", has("дифференциальн", "защитного отключения") or head.startswith("диф")
         or head in ("узо", "авдт", "вдт")),
        ("breaker", not part and bool(re.search(r"автоматическ\w* выключател|выключател\w* автоматическ", main))
         or head in ("автомат", "автоматы")),
        ("contactor", has("контактор")),
        ("meter", has("счетчик")),
        ("ups", has("бесперебойного")),
        ("battery", head.startswith("аккумулятор") or head.startswith("батаре") and has("аккумулятор")),
        ("fixture", head.startswith(("светильник", "прожектор"))
         or head.startswith("панел") and bool(re.search(r"светодиод|\bled\b|светильн|\d\s*вт\b", t))),
        ("socket", head.startswith("розетк")),
        ("switch", head.startswith(("выключател", "переключател"))),
        ("frame", head.startswith("рамк")),
        ("bus", head.startswith("шин")),
        ("insulator", has("изолятор")),
        ("blank", has("заглушк")),
        ("terminal", has("клемм", "блоки зажимов") or t.startswith("смк")),
        ("tape", has("перфорирован") and head.startswith(("лент", "полос"))),
        ("enclosure", head.startswith(("щит", "корпус", "шкаф", "бокс")) or "распределительный щит" in t),
    )
    found = next((name for name, hit in rules if hit), "other")
    if found == "other" and re.match(rf"(?:{'|'.join(_CABLES)})[а-яa-z()\-]*\s*\d+\s*[хx×]\s*\d", t):
        return "cable"
    return found


_DESCRIBING = (r"степен\w+ защит\w+|цветов\w+ температур\w+|номинальн\w+ (?:ток|напряжени)\w*|мощност\w+"
               r"|напряжени\w+|размер\w*|диаметр\w*|(?:одно|двух|трех|четырех)полюсн\w+")
_ENDING = re.compile(r"(?:ыми|ими|ами|ями|ого|его|ому|ему|ый|ий|ой|ая|яя|ое|ее|ые|ие|ым|им|ом|ем|ую|юю|ых|их|ов|ев|ей"
                     r"|ам|ям|ах|ях|ы|и|а|я|о|е|у|ю|ь)$")
# уточнения, не меняющие изделие
_PLAIN_WORDS = ("металлическ", "пластиков", "пластмассов", "электрическ", "кабельн", "цокол", "резьбов")
_FILLER = ("для", "или", "под", "при", "тип", "марк", "квт", "ква")


def stem(word: str) -> str:
    """Грубая основа слова, чтобы «лотки», «лоток» и «лотка» считались одним словом."""
    if len(word) > 3 and not re.search(r"(?:жим|ъем)$", word):    # «зажим», «разъем» — не окончание
        cut = _ENDING.sub("", word)
        word = cut if len(cut) >= 3 else word
    return re.sub(r"(?<=[а-я]{2})[ое]к$", "к", word)


def core_words(name: str) -> set:
    """О каком изделии речь: слова названия без чисел и без слов, которыми описывают характеристики."""
    t = re.sub(_DESCRIBING, " ", strip_prefix(name))
    t = re.sub(r"(?<![a-zа-я])led(?![a-zа-я])", "светодиодный", t)
    t = re.sub(r"[a-zа-я]*\d[a-zа-я0-9\-./]*", " ", t)             # обозначения и значения с цифрами
    words = {stem(w) for w in re.findall(r"[a-zа-я]{3,}", t) if w not in _FILLER}
    return {w for w in words if w not in _PLAIN_WORDS}


def type_marks(name: str) -> set:
    """Типовые обозначения внутри названия: буквы и составной номер."""
    t = strip_prefix(name)
    found = re.findall(r"(?<![a-zа-я0-9])(?!ip)([a-zа-я]{2,6}(?:-[a-zа-я]{1,4})*)(?:[ \-]?(\d{1,4}(?:[\-/]\d{1,4})+)|-(\d{1,4}))"
                       r"(?![a-zа-я0-9])", t)
    # «РН-111М», «У-731М»: буква на конце номера — часть обозначения
    suffixed = re.findall(r"(?<![a-zа-я0-9\-])([a-zа-я]{1,6})-(\d{3,4}[a-zа-я]{0,2})(?![a-zа-я0-9])", t)
    return ({mkey(letters + (several or one)) for letters, several, one in found}
            | {mkey(letters + number) for letters, number in suffixed})


def looks_like_work(name: str) -> bool:
    return _head(strip_prefix(name)).startswith(_WORK_NOUNS) or strip_prefix(name).startswith(_WORK_NOUNS)


def significant(kind: str) -> tuple:
    return tuple(dict.fromkeys(("ip",) + REQUIRED.get(kind, ())))


def designation(name: str, note: str = "") -> str:
    """Позиционное обозначение («QF12», «E-001»), общее для обоих документов."""
    for text in (soft(name), soft(note)):
        found = (re.match(r"\s*([a-zа-я]{1,5}[- ]?\d{1,4}(?:[.\-]\d+)*)\.(?:\s|$)", text)
                 or re.search(r"(?<![a-zа-я0-9\-])((?:qf|qs|qd|qfd|fu|km|kv|hl|el|sa|sb|xt|xs)\s?\d{1,3}(?:\.\d+)?)"
                              r"(?![a-zа-я0-9\-])", text)
                 or re.fullmatch(r"([a-zа-я]{1,3}-?\d{1,4}(?:\.\d+)?)\.?", text))
        if found:
            value = found.group(1)
            if value.startswith("ip") or re.match(_PANEL, value):
                continue
            return mkey(value)
    return ""


def locations(name: str, note: str = "", section: str = "") -> dict:
    """Щит, этаж, зона, секция, помещение, к которым относится строка.

    Источники по убыванию точности: наименование, примечание, заголовок раздела.
    """
    result: dict = {}
    for text in (soft(name), soft(note), soft(section)):
        panels = {f"{a}-{b}" for a, b in re.findall(_PANEL, text)}
        if len(panels) == 1:                           # два щита в строке — это трасса, а не место
            result.setdefault("щит", panels.pop().upper())
        for label, pattern in _PLACES:
            values = set(re.findall(pattern, text))
            if len(values) == 1:
                result.setdefault(label, values.pop().upper())
    if "щит" not in result and (ZONE_PREFIX.match(name or "")
                                or re.search(r"щит\w* распределител|распределител\w+ щит", soft(section))):
        result["щит"] = "распределительный"
    return result


_UNIT_NUMBER = r"(?<![\d,])(\d+(?:,\d+)?)\s*(мм2|мм²|мм|см|кг|квар|квт|вт|ква|ва|ка|ма|ач|лм|гц|м|л|а)(?![a-zа-я0-9²·./])"
_MODEL_TOKEN = r"(?<![a-zа-я0-9])(?=[a-zа-я\-/.]*\d)(?=[0-9\-/.]*[a-zа-я])[a-zа-я0-9]+(?:[\-/.][a-zа-я0-9]+)+(?![a-zа-я0-9])|(?<![a-zа-я0-9])[a-zа-я]{1,6}\d{2,}[a-zа-я0-9]*(?![a-zа-я0-9])"


def unit_numbers(text: str) -> dict:
    """{единица: числа} — чтобы заметить разные значения, даже если признак программе незнаком."""
    t = re.sub(r"(?<=\d)\.(?=\d)", ",", strip_prefix(text))
    t = re.sub(r"(?<![a-zа-я0-9])[a-zа-я]{1,6}-\d{3,4}[ма](?![a-zа-я0-9])", " ", t)   # «РН-111М» — не метры
    result: dict = {}
    for value, unit in re.findall(_UNIT_NUMBER, t):
        result.setdefault(unit.replace("²", "2"), set()).add(_number(value))
    return result


def model_tokens(text: str) -> set:
    """Обозначения моделей прямо в названии («ВА47-29», «S201»)."""
    result = set()
    for token in re.findall(_MODEL_TOKEN, strip_prefix(text)):
        if re.match(r"ip\d|\d+[xх]|\d+(?:[,.]\d+)?(?:мм|вт|квт|ка|ма|а|в|м|мин|ч|шт)\b|[bcdвс]\d{1,3}$", token):
            continue
        if re.search(r"\d(?:х)\d", token) or re.fullmatch(r"\d+[\-/]\d+(?:[\-/]\d+)*(?:в|а|вт|мм)?", token):
            continue
        result.add(mkey(token))
    return result


def pack_size(text: str) -> set:
    """Сколько штук в упаковке, если это прямо написано. Несколько разных значений — не доверяем."""
    t = soft(text)
    patterns = (
        r"(?:1\s*)?(?:упаковк\w*|упак\.?|уп\.)\s*(?:содержит|=|-|:|по)\s*(\d+)\s*шт",
        r"(?:по\s*)?(\d+)\s*шт\.?\s*в\s*(?:1\s*)?(?:упак|уп\.)",
        r"в\s*(?:1\s*)?(?:упаковке|упак\.?|уп\.)\s*(?:по\s*)?(\d+)\s*шт",
    )
    return {int(v) for p in patterns for v in re.findall(p, t) if int(v) > 0}


def _first(pattern: str, text: str) -> str | None:
    match = re.search(pattern, text)
    return match.group(1) if match else None


def _only(pattern: str, text: str) -> str | None:
    """Значение берётся, только если в тексте оно такое одно."""
    found = set(re.findall(pattern, text))
    return found.pop() if len(found) == 1 else None


def _number(value: str | None) -> str | None:
    number = dec(value) if value else None
    return None if number is None else fmt(number)


def _dims(text: str) -> tuple | None:
    match = re.search(r"(\d+(?:,\d+)?)\s*х\s*(\d+(?:,\d+)?)(?:\s*х\s*(\d+(?:,\d+)?))?", text)
    return tuple(_number(g) for g in match.groups() if g) if match else None


def _words(text: str, table: dict):
    found = {value for key, value in table.items() if key in text}
    return found.pop() if len(found) == 1 else None


_COUNT = {"одноместн": "1", "двухместн": "2", "двухмастн": "2", "трехместн": "3", "четырехместн": "4",
          "пятиместн": "5", "одинарн": "1", "двойн": "2", "тройн": "3"}
_POSTS = {"однопостов": "1", "двухпостов": "2", "трехпостов": "3", "четырехпостов": "4", "пятипостов": "5"}
_POLES = {"однополюсн": "1", "двухполюсн": "2", "трехполюсн": "3", "четырехполюсн": "4"}
# только с начала слова: иначе «белый» находится внутри слова «кабель»
_COLORS = ((r"бел(?:ый|ая|ое|ые|\.)", "белый"), (r"алюмини[йя](?![а-я])", "алюминий"), (r"кремов", "кремовый"),
           (r"сер(?:ый|ая|ое|ые)", "серый"), (r"черн", "чёрный"), (r"цветной", "цветной"),
           (r"желто-?\s?зелен", "жёлто-зелёный"), (r"красн", "красный"), (r"син(?:ий|яя|ее|ие)", "синий"),
           (r"голуб", "голубой"), (r"коричнев", "коричневый"), (r"бежев", "бежевый"))
_CABLES = ("авббшв", "вббшв", "авбшв", "вбшв", "ппгэ", "аввг", "кввгэ", "кввг", "пввг", "ввг", "ппг", "кгтп",
           "кгн", "кг", "апвпу", "пвпу", "пугв", "пув", "пвс", "шввп", "nym", "мкэш", "кпсэ")
# «с крышкой» / «без крышки»: признак сравнивается, только если он назван в обоих документах
_WITH = {"cover": r"крышк", "ground": r"заземл", "shutter": r"шторо?к", "indicator": r"(?:индикатор|подсветк)",
         "pull": r"(?:протяжк|зонд)"}


def _color(text: str) -> str | None:
    found = {value for pattern, value in _COLORS if re.search(rf"(?<![а-я]){pattern}", text)}
    return found.pop() if len(found) == 1 else None


def _cable(t: str, a: dict) -> None:
    match = re.search(r"(\d+)\s*[хg]\s*(\d+(?:,\d+)?)", t)
    if match:
        a["section"] = f"{match.group(1)}×{_number(match.group(2))}"
    plain = t.replace("fr hf", "frhf").replace("fr-hf", "frhf").replace("fr ls", "frls").replace("fr-ls", "frls")
    family = _first(rf"(?<![а-яa-z])({'|'.join(_CABLES)})(?![а-мо-я]{{3}})", plain)
    if family:
        a["family"] = family.upper()
        a["flat"] = "плоский (П)" if re.search(r"-пнг|ггп-?нг|ппг-?п-?нг|вг-?п(?![а-я])", plain) else "обычный"
        a["ng"] = "да" if re.search(r"нг(?![а-я])", plain) else "нет"
        a["cold"] = "да" if re.search(r"-\s?хл(?![а-я])", plain) else "нет"
    group = _first(r"нг\s*\(\s*([abcdавсд])\s*\)", plain)
    if group:
        a["ngclass"] = group.translate(str.maketrans("авсд", "abcd")).upper()
    fire = _first(r"((?:fr)?(?:ls|hf)(?:ltx|zh)?)(?![a-z])", plain)
    a["fire"] = fire.upper() if fire else "без пометки"
    volts = (_first(r"-\s*(0,66|0,38|0,45|660|1000)(?!\d)", t) or _first(r"(?<![\d,])(0,66|0,38|1)\s*кв(?![а-я])", t)
             or _first(r"\d\s*х\s*\d+(?:,\d+)?\s*(?:ок|мк|ож|мс)?\s*(?:\([^)]*\))?\s*-\s*(1)(?![\d,])", t))
    if volts:
        a["voltage"] = {"660": "0,66", "1000": "1"}.get(volts, volts)
    wires = _first(r"\((n(?:\s*,\s*pe)?)\)", t)
    if wires:
        a["conductors"] = wires.upper().replace(" ", "").replace(",", ", ")
    wire = _first(r"\d\s*\(?\s*(ок|мк|ож|мс)(?![а-я])", t)
    if wire:
        a["wire"] = {"ож": "ок", "мс": "мк"}.get(wire, wire)
    material = _words(t, {"медн": "медь", "алюминиев": "алюминий"})
    if material:
        a["material"] = material
    color = _color(t)
    if color:
        a["color"] = color


def _volts(raw: str) -> str | None:
    """Напряжения в вольтах. Читается по исходному тексту: «В» — единица, «в» — предлог."""
    text = raw.replace("ё", "е")
    found: list = []
    number = r"\d{1,4}(?:\s*[BВ]?\s*[-–/]\s*\d{1,4})*"
    for pattern in (rf"(?<![\d,.])({number})\s*(?:В|V|B)(?![A-Za-zА-Яа-я·])", r"(?<![\d,.])(\d{2,4})в(?![a-zа-я])"):
        for value in re.findall(pattern, text):
            found += re.findall(r"\d+", value)
    return "-".join(sorted(set(found), key=int)) if found else None


def _power(t: str, a: dict) -> None:
    """Мощность. «Входная», «выходная», «потребляемая» — не номинал изделия: такие значения
    складываются отдельно и не выдаются за мощность."""
    plain, qualified = [], []
    for match in re.finditer(r"(?<![\d,])(\d+(?:,\d+)?)\s*(к?)(?:вт|w)(?![a-zа-я·0-9])", t):
        if re.search(r"бап[\s\-]*$", t[:match.start()]):    # «без БАП-10W90» — мощность блока, а не светильника
            continue
        value = fmt(dec(match.group(1)) * (1000 if match.group(2) else 1))
        lead = re.split(r"[;()]|\d\s*(?:к?вт|w)", t[max(0, match.start() - 40):match.start()])[-1]
        (qualified if re.search(r"входн|выходн|потребляем|пусков", lead) else plain).append(value)
    if plain:
        a["power"] = plain[0]
    elif qualified:
        a["power_many"] = "; ".join(dict.fromkeys(qualified))


def attributes(kind: str, text: str) -> dict:
    """Характеристики из текста наименования. Отсутствующие значения в словарь не попадают."""
    raw = ZONE_PREFIX.sub("", text or "")
    t = re.sub(r"(?<=\d)\.(?=\d)", ",", strip_prefix(raw))
    a: dict = {}
    ip = _first(r"\bip\s*[-хx]?\s*(\d\d)(?!\d)", t)
    if ip:
        a["ip"] = "IP" + ip

    if kind == "cable":
        _cable(t, a)
    else:
        volts = _volts(re.sub(r"(?<=\d)\.(?=\d)", ",", raw))
        if volts:
            a["volts"] = volts

    if kind not in ("cable", "pipe", "hose", "clip", "channel", "tape", "frame"):
        pair = re.search(r"(\d+)\s*[аa]\s*/\s*(\d+)\s*[мm][аa]", t)
        if pair:
            a["current"], a["leakage"] = pair.group(1), pair.group(2)
        else:
            current = (_first(r"(?<![\d,])(\d+)\s*[аa](?![a-zа-я0-9·.])(?!/[a-zа-я0-9])", t)
                       or _first(r"(?<![\d,])(\d+)\s*[аa]\.(?!\s*ч)", t))
            if current:
                a["current"] = current
            leakage = _first(r"(?<![\d,])(\d+)\s*[мm][аa](?![a-zа-я·ч])", t)
            if leakage and kind == "diffbreaker":
                a["leakage"] = leakage
        _power(t, a)
        va = re.search(r"(?<![\d,])(\d+(?:,\d+)?)\s*(к?)(?:ва|ba|va)(?![a-zа-я])", t)
        if va:
            a["va"] = fmt(dec(va.group(1)) * (1000 if va.group(2) else 1))
        capacity = _first(r"(?<![\d,])(\d+(?:,\d+)?)\s*[аa]\s*[·х./]?\s*ч(?![a-zа-я])", t)
        if capacity:
            a["capacity"] = _number(capacity)

    if re.search(r"трансформатор\w*\s+(?:измерительн\w+\s+)?ток|(?<![a-zа-я])тт[иеш]", t):
        ratio = re.search(r"(?<![\d,/])(\d{2,5})\s*/\s*(1|5)(?![\d,/])", t)
        if ratio:                                       # «150/5» — не «ток 5 А»
            a["ratio"] = f"{ratio.group(1)}/{ratio.group(2)}"
            a.pop("current", None)
    if kind != "cable":
        config = re.search(r"(?<![\d,])([1-4])\s*[pр]((?:\s*\+\s*(?:pe|ре|n|н|e|е)(?![a-zа-я]))+)", t)
        if config:                                      # «3P+PE» и «3P+N+PE» — разные разъёмы
            extra = ["N" if part in ("n", "н") else "PE" for part in re.findall(r"pe|ре|n|н|e|е", config.group(2))]
            a["config"] = "+".join([config.group(1) + "P"] + sorted(extra))
    if kind in ("breaker", "diffbreaker", "contactor", "other"):
        poles = (_first(r"(?<![\d,])([1-4])\s*[pпр](?![a-zа-я])", t)
                 or _first(r"(?:число|количество|кол-во)\s*полюсов\s*[:\-]?\s*([1-4])(?!\d)", t)
                 or _first(r"(?<![\d,])([1-4])\s*-?\s*х?\s*пол(?:юс|\.)", t) or _words(t, _POLES))
        if poles:
            a["poles"] = poles
    if kind in ("breaker", "diffbreaker"):
        curve = (_first(r"(?:характеристик\w*|х-ка)\s*:?\s*([bcdвсд])(?![a-zа-я])", t)
                 or _first(r"(?:тип|кривая)\s*([bcd])(?![a-zа-я])", t) or _first(r"\(\s*([bcdвс])\s*\)", t)
                 or _first(r",\s*([bcdвс])\s*,", t) or _first(r"\d\s*ка[,\s]+([bcdвс])(?=\s*(?:ухл|,|$))", t) or _first(r"(?<![a-zа-я])([bcd])\s?\d{1,2}(?![\dа-яa-z])", t))
        if curve:
            a["curve"] = curve.translate(str.maketrans("всд", "bcd")).upper()
            if "current" not in a:                      # «C16» — характеристика и номинал сразу
                rated = _first(r"(?<![a-zа-я\-])[bcd]\s?(\d{1,3})(?![\dа-яa-z\-])", t)
                if rated:
                    a["current"] = rated
        ka = _first(r"(\d+(?:,\d+)?)\s*[кk][аa](?![a-zа-я])", t)
        if ka:
            a["ka"] = _number(ka)

    if kind == "diffbreaker":
        if re.search(r"(?<![а-я])авдт|дифференциальн\w* (?:автомат|выключатель автомат)|диф\.?\s?автомат"
                     r"|автоматическ\w* выключател\w* дифференциальн", t):
            a["device"] = "автомат с защитой от утечки (АВДТ)"
        elif re.search(r"(?<![а-я])(?:узо|вдт)(?![а-я])|выключател\w* дифференциальн|дифференциальн\w* выключател"
                       r"|защитного отключения", t):
            a["device"] = "выключатель дифференциального тока (УЗО)"
        rcd = _first(r"тип\s*(ac|ас|a|а)(?![a-zа-я])", t)
        if rcd:
            a["rcd"] = "AC" if len(rcd) == 2 else "A"
    if kind == "socket":
        a["portable"] = "да" if "переносн" in t else "нет"
        gang = _words(t, _COUNT) or _words(t, _POSTS) or _first(r"(?<![\d,])([1-6])\s*-?(?:х\s*)?\s*(?:пост|мест)", t)
        if gang:
            a["gang"] = gang
    if kind in ("socket", "switch", "box"):
        mounting = _words(t, {"открыт": "открытый", "скрыт": "скрытый"})
        if mounting:
            a["mounting"] = mounting
    if kind in ("socket", "switch", "frame"):
        color = _color(t)
        if color:
            a["color"] = color
    if kind == "switch":
        keys = (_words(t, {"одноклавишн": "1", "двухклавишн": "2", "трехклавишн": "3"})
                or _first(r"(?<![\d,])([1-3])\s*-?(?:х\s*)?\s*кл(?:авиш|\.)", t))
        if keys:
            a["keys"] = keys
    if kind == "frame":
        posts = (_words(t, _COUNT) or _words(t, _POSTS) or _first(r"(?<!\d)([1-6])\s*-?(?:х\s*)?\s*пост", t)
                 or _first(r"на\s*(\d)\s*модул", t)
                 or _first(r"(?<![\d,х.])([1-6])\s*м(?![а-яa-z0-9²])", t))      # «Рамка 3м»: на три модуля
        if posts:
            a["posts"] = posts

    if kind in ("box", "channel", "tray", "enclosure", "fixture", "other", "plastron", "blank"):
        dims = _dims(t)
        if dims:
            a["dims"] = "×".join(dims)
    if kind in ("pipe", "hose", "clip", "other"):
        diameter = (_first(r"[ø⌀]\s*(\d+)", t) or _first(r"рз-цх\w*?[\s\-]+(\d+)(?!\d|,\d)", t)
                    or _first(r"диаметр[^\d]{0,45}?(\d+)\s*мм", t))
        if not diameter and kind != "other":
            diameter = (_first(r"(?<![a-zа-я])(?:d|д|ду|dn)\s*=?\s*(\d+)(?![\d,])", t)
                        or _only(r"(?<![\d,х])(\d+)\s*мм(?![2²а-я])", t))
        if diameter:
            a["diameter"] = diameter
    if kind == "hose" and re.search(r"нг(?![а-я])", t):      # «РЗ-ЦХнг»: оболочка не распространяет горение
        a["ng"] = "да"
    if kind == "pipe":
        material = _words(t, {"пвх": "ПВХ", "пнд": "ПНД", "полипропил": "полипропилен", "стальн": "сталь"})
        if material:
            a["pipe_material"] = material
        duty = _words(t, {"легк": "лёгкая", "тяжел": "тяжёлая", "усиленн": "тяжёлая"})
        if duty:
            a["duty"] = duty
    if "перфорир" in t:
        a["perforated"] = "нет" if re.search(r"не\s?перфорир", t) else "да"
    elif kind == "other" and re.search(r"неперфорир|глух(?:ой|ая)", t):
        a["perforated"] = "нет"
    if kind == "tape":
        dims = _dims(t)
        if dims and len(dims) == 3:       # полоса: толщина × ширина × длина куска, мм
            a["thickness"], a["width"], a["piece_mm"] = dims[0], dims[1], dims[2].replace(" ", "")
        elif dims:                        # лента: ширина × толщина
            a["width"], a["thickness"] = dims[0], dims[1]
    if kind == "fixture":
        temp = _first(r"(?<!\d)([2-6]\d{3})\s*[kк](?![a-zа-я])", t)
        if temp:
            a["temp"] = temp
    if kind in ("bap", "fixture"):
        minutes = _first(r"(?<![\d,])(\d+)\s*мин", t)
        at_least = _first(r"не менее\s*(\d+)\s*ч", t)
        if minutes:
            a["duration"] = f"{minutes} мин"
        elif at_least:
            a["duration"] = f"не менее {int(at_least) * 60} мин"
    if kind in ("bus", "terminal", "other"):
        holes = (_first(r"(?<![\d,])(\d+)\s*(?:отверсти|контакт)", t) or _first(r"количество соединений\s*(\d+)", t))
        if holes:
            a["holes"] = holes

    for key, noun in _WITH.items():
        if re.search(noun, t) and not (key == "cover" and kind == "frame"):
            without = re.search(rf"\bбез\s+(?:\w+\s+)?{noun}", t)
            having = re.search(rf"(?:\bс|\bсо|\bи)\s+(?:\w+\s+)?{noun}", t)
            if without or having:
                a[key] = "нет" if without else "да"
    if kind in ("box", "enclosure", "fixture", "socket", "switch"):
        install = _words(t, {"наружной установки": "наружная", "накладн": "наружная", "встраиваем": "встраиваемая",
                             "внутренней установки": "встраиваемая", "встроенн": "встраиваемая"})
        if install:
            a["install"] = install
    if "огнестойк" in t:
        a["fireproof"] = "да"
    if "взрывозащ" in t:
        a["exproof"] = "да"
    return a
