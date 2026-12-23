"""Приведение текста, чисел и единиц измерения к общему виду."""
from __future__ import annotations

import ast
import operator
import re
from decimal import Decimal, InvalidOperation

# Латинские буквы, неотличимые на глаз от русских: в сметах они постоянно перемешаны.
_LOOKALIKE = str.maketrans("ABCEHKMOPTXaceopxy", "АВСЕНКМОРТХасеорху")
_STEP = Decimal("0.000001")


def soft(text: str) -> str:
    """Нижний регистр и единые знаки размеров; латинские обозначения (HF, IP) сохраняются."""
    text = (text or "").lower().replace("ё", "е").replace("×", "х").replace("*", "х")
    text = re.sub(r"(?<=\d)\s*x\s*(?=\d)", "х", text)
    text = text.replace("нf", "hf").replace("–", "-").replace("—", "-")
    return re.sub(r"\s+", " ", text).strip()


def mkey(text: str) -> str:
    """Ключ для сравнения марок: без пробелов, дефисов и различий латиница/кириллица."""
    text = (text or "").replace("×", "х").replace("*", "х").translate(_LOOKALIKE).lower().replace("ё", "е")
    return re.sub(r"[^0-9a-zа-я]", "", text)


def dec(value) -> Decimal | None:
    """Число из ячейки или строки; десятичная запятая допустима."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, float):
        value = repr(value)
    text = str(value).replace("\xa0", "").replace(" ", "").replace(",", ".")
    try:
        number = Decimal(text)
        if not number.is_finite():
            return None
        number = number.quantize(_STEP).normalize()
        if number.as_tuple().exponent > 0:          # 4E+2 -> 400
            number = number.quantize(Decimal(1))
    except InvalidOperation:                        # не число или оно неправдоподобно велико
        return None
    return number if number != 0 else Decimal(0)


def fmt(number: Decimal | None) -> str:
    if number is None:
        return "не прочитано"
    text = f"{number.normalize():,f}".replace(",", " ").replace(".", ",")
    return text.replace("-", "−")


def signed(number: Decimal) -> str:
    return ("+" if number > 0 else "") + fmt(number)


_UNITS = {
    "м": ("м", 1), "пм": ("м", 1), "мп": ("м", 1), "погм": ("м", 1), "км": ("м", 1000), "тысм": ("м", 1000),
    "шт": ("шт", 1), "штук": ("шт", 1), "штука": ("шт", 1), "тысшт": ("шт", 1000),
    "упак": ("упак", 1), "уп": ("упак", 1), "упаковка": ("упак", 1), "упаковки": ("упак", 1), "упаковок": ("упак", 1),
    "компл": ("компл", 1), "комплект": ("компл", 1), "к-т": ("компл", 1),
    "кг": ("кг", 1), "т": ("кг", 1000),
}


def parse_unit(raw: str) -> tuple[str, Decimal, bool]:
    """«100 м» -> ("м", 100, True). Третье значение False, если единица незнакома."""
    text = soft(raw).replace(".", "").strip()
    match = re.match(r"^(\d+)?\s*(.*)$", text)
    multiplier = Decimal(match.group(1) or 1)
    word = match.group(2).replace(" ", "")
    if word in _UNITS:
        base, scale = _UNITS[word]
        return base, multiplier * scale, True
    return word or "?", multiplier, False


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}


def _value(node) -> Decimal:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return Decimal(str(node.value))
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_value(node.left), _value(node.right))
    raise ValueError("недопустимое выражение")


def _terms(node) -> list:
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _terms(node.left) + _terms(node.right)
    return [dec(_value(node))]


def parse_formula(formula: str, factor: Decimal) -> dict | None:
    """Разбирает «Объем=(400*1,02) / 1000».

    Возвращает значение формулы, слагаемые и, если формула явно содержит
    коэффициент запаса от 1 до 1,1, объём без запаса. Выражение не исполняется,
    а разбирается по дереву: допускаются только числа и четыре действия.
    """
    expr = (formula or "").split("=", 1)[-1].replace(",", ".").strip()
    if not expr or len(expr) > 300:
        return None
    try:
        tree = ast.parse(expr, mode="eval").body
        result = dec(_value(tree))
        node = tree
        divided = False
        if (factor > 1 and isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div)
                and _value(node.right) == factor):
            node, divided = node.left, True
        base = k = None
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mult):
            for coefficient, rest in ((node.right, node.left), (node.left, node.right)):
                if isinstance(coefficient, ast.Constant):
                    value = _value(coefficient)
                    if Decimal(1) < value <= Decimal("1.1"):
                        k, node, base = dec(value), rest, dec(_value(rest))
                        break
        return {"result": result, "parts": _terms(node), "base": base, "k": k, "divided": divided}
    except (SyntaxError, ValueError, ZeroDivisionError, InvalidOperation, RecursionError):
        return None


# ---------- марки ----------
def _marked(text: str) -> str:
    """Тот же вид, что у mkey, но разделители сохраняются: по ним видны границы обозначения."""
    return (text or "").replace("×", "х").replace("*", "х").translate(_LOOKALIKE).lower().replace("ё", "е")


def looks_like_code(text: str) -> bool:
    """Марка или артикул, а не размеры и не описание словами."""
    text = (text or "").strip()
    if len(mkey(text)) < 2 or len(text) > 60 or text[0] in "øØ⌀":
        return False
    if re.match(r"^\d+(?:[.,]\d+)?\s*[xх×*]", text):        # «100×100×50 мм»
        return False
    if re.search(r"(?<![А-Яа-яЁё-])[а-яё]{4,}", text):         # «рамка на 3 модуля», «с протяжкой»
        return False
    return bool(re.search(r"[A-Za-zА-ЯЁ]", text))


def find_code(text: str, code: str) -> int:
    """Ищет марку в тексте с учётом границ.

    0 — марки нет; 2 — стоит отдельным обозначением; 1 — только как часть более
    длинного обозначения («AB-C16» внутри «AB-C16-2»). «LX-03» внутри «LX-036» не находится.
    """
    parts = re.findall(r"[a-zа-я]+|\d+", _marked(code))
    if not parts:
        return 0
    pattern = re.escape(parts[0])
    for before, after in zip(parts, parts[1:]):
        between = r"[\s\-_.,/()]{0,3}" if before.isdigit() and after.isdigit() else r"[\s\-_./()]{0,3}"
        pattern += between + re.escape(after)
    haystack = _marked(text)
    best = 0
    for match in re.finditer(rf"(?<![0-9a-zа-я]){pattern}(?![0-9a-zа-я])", haystack):
        longer = (re.match(r"[-/][0-9a-zа-я]", haystack[match.end():])
                  or re.search(r"[0-9a-zа-я][-/]$", haystack[:match.start()]))
        if not longer:
            return 2
        best = 1
    return best


def read_meta(lines) -> dict:
    """Объект и редакция из шапки документа — только когда они записаны явно."""
    meta: dict = {}
    for line in lines:
        for found in re.finditer(r"(?i:объект\w*)\s*[:№«\"]?\s*([A-Za-zА-Яа-яЁё0-9]+-[A-Za-zА-Яа-яЁё0-9\-/]*[A-Za-zА-Яа-яЁё0-9])",
                                 line or ""):
            code = found.group(1)
            if re.search(r"\d", code) or len(code.split("-")[0]) > 1 and code.split("-")[0].isupper():
                meta.setdefault("object", code)
        for found in re.finditer(r"(?i:редакци[яию]|ревизи[яию]|\brev\.?)\s*:?\s*№?\s*(\d{1,3}|[A-ZА-ЯЁ])(?![0-9A-Za-zА-Яа-яЁё])",
                                 line or ""):
            meta.setdefault("revision", found.group(1))
    return meta


_TOTAL_COLUMN = ("всего", "общ", "итого")


def quantity_column(headers: dict) -> tuple:
    """headers — {номер столбца: подпись}. Из нескольких столбцов количества выбирается итоговый.

    Возвращает (номер столбца, подписи спорных столбцов): второе непусто, если выбрать нельзя.
    """
    if len(headers) == 1:
        return next(iter(headers)), []
    totals = [n for n, text in headers.items() if any(w in soft(text) for w in _TOTAL_COLUMN)]
    if len(totals) == 1:
        return totals[0], []
    return min(headers), [headers[n] for n in sorted(headers)]
