"""Структуры данных, общие для чтения документов и сверки."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from decimal import Decimal

from .normalize import dec, mkey


DECIMALS = ("factor", "qty_raw", "reserve_base", "reserve_k", "pack", "plain_raw")


@dataclass
class Item:
    """Одна строка исходного документа (позиция материала или оборудования)."""

    uid: str                      # стабильный идентификатор: E373, S1-3
    doc: str                      # "spec" | "est"
    pos: str                      # номер позиции в документе
    name: str                     # наименование
    mark: str = ""                # тип / марка
    maker: str = ""
    article: str = ""
    unit_raw: str = ""
    unit: str = ""                # базовая единица: м, шт, компл, кг
    factor: Decimal = Decimal(1)  # множитель единицы: «100 м» -> 100
    qty_raw: Decimal | None = None
    section: str = ""
    ref: dict = field(default_factory=dict)  # где лежит строка в файле
    formula: str = ""
    reserve_base: Decimal | None = None      # объём без запаса из формулы сметы
    reserve_k: Decimal | None = None
    parts: list = field(default_factory=list)  # слагаемые формулы объёма
    note: str = ""
    issues: list = field(default_factory=list)  # что не удалось прочитать
    by_hand: bool = False
    pack: Decimal | None = None   # штук в упаковке, если это прямо написано в документе
    reserve_unknown: str = ""     # запас упомянут словами, а расчёта нет
    plain_raw: Decimal | None = None         # количество до коэффициента из графы «Коэфф.», если нет формулы
    flags: list = field(default_factory=list)   # [{"level", "code", "text"}] — замечания, найденные при чтении

    @property
    def qty(self) -> Decimal | None:
        if self.qty_raw is None:
            return None
        return dec(self.qty_raw * self.factor)

    @property
    def fingerprint(self) -> str:
        """Меняется, если изменилась сама строка: тогда старое решение к ней не применяется."""
        return f"{mkey(self.name + self.mark)}:{self.qty_raw}:{mkey(self.unit_raw)}"

    @property
    def place(self) -> str:
        if self.doc == "est":
            return f"Смета, лист «{self.ref.get('sheet', '')}», строка {self.ref.get('row')}, поз. {self.pos or '—'}"
        return f"Спецификация, стр. {self.ref.get('page')}, поз. {self.pos or '—'}"

    def to_json(self) -> dict:
        data = asdict(self)
        for key in DECIMALS:
            data[key] = None if data[key] is None else str(data[key])
        data["parts"] = [str(p) for p in self.parts]
        return data

    @classmethod
    def from_json(cls, data: dict) -> "Item":
        data = dict(data)
        data.pop("zone", None)                      # поле из истории версии 1.0
        for key in DECIMALS:
            if key in data:                         # в старой истории новых полей нет
                data[key] = None if data[key] is None else Decimal(data[key])
        data["parts"] = [Decimal(p) for p in data["parts"]]
        return cls(**data)


@dataclass
class Document:
    kind: str                     # "spec" | "est"
    path: str
    items: list = field(default_factory=list)
    problems: list = field(default_factory=list)   # [{"text": ..., "page": ...}]
    resources: list = field(default_factory=list)  # материалы внутри расценок (только смета)
    stats: dict = field(default_factory=dict)
    title: str = ""
    meta: dict = field(default_factory=dict)     # объект и редакция, если они прямо указаны

    def to_json(self) -> dict:
        return {
            "kind": self.kind, "path": self.path, "items": [i.to_json() for i in self.items],
            "problems": self.problems, "resources": self.resources, "stats": self.stats, "title": self.title,
            "meta": self.meta,
        }

    @classmethod
    def from_json(cls, data: dict) -> "Document":
        data = dict(data)
        data["items"] = [Item.from_json(i) for i in data["items"]]
        return cls(**data)


class ReadError(Exception):
    """Документ нельзя прочитать; текст показывается пользователю."""
