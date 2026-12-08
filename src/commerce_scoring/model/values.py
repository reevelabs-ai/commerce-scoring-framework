"""Typed attribute values — the 14 value kinds of the catalog model.

Every value is an immutable dataclass with a ``type`` (DataType) and ``as_text()``, the plain
rendering used by search and scoring. Prices are NOT values: they live on
``OfferingPrice``; ``CurrencyValue`` is for non-price money facts.
"""
from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum
from typing import Any, Mapping, Optional, Tuple, Union


class DataType(str, Enum):
    TEXT = "TEXT"
    NUMBER = "NUMBER"
    DECIMAL = "DECIMAL"
    DATE = "DATE"
    CURRENCY = "CURRENCY"
    URL = "URL"
    BLOB = "BLOB"
    EXTERNAL_REF = "EXTERNAL_REF"
    BOOLEAN = "BOOLEAN"
    QUANTITY = "QUANTITY"
    RANGE = "RANGE"
    ENUM = "ENUM"
    ITEM_REF = "ITEM_REF"
    COMPOSITE = "COMPOSITE"


class DatePrecision(str, Enum):
    DAY = "DAY"
    MONTH = "MONTH"
    YEAR = "YEAR"


def _num(d: Decimal) -> str:
    return format(d.normalize(), "f") if d == d.to_integral() else str(d)


@dataclass(frozen=True)
class TextValue:
    value: str
    type = DataType.TEXT

    def as_text(self) -> str:
        return self.value


@dataclass(frozen=True)
class NumberValue:
    value: int
    type = DataType.NUMBER

    def as_text(self) -> str:
        return str(self.value)


@dataclass(frozen=True)
class DecimalValue:
    value: Decimal
    source_lexeme: Optional[str] = None     # keep "4.50" for round-trip (R1, R2)
    type = DataType.DECIMAL

    def as_text(self) -> str:
        return self.source_lexeme or str(self.value)


@dataclass(frozen=True)
class DateValue:
    value: _dt.date
    precision: DatePrecision = DatePrecision.DAY
    type = DataType.DATE

    def as_text(self) -> str:
        if self.precision is DatePrecision.YEAR:
            return f"{self.value.year:04d}"
        if self.precision is DatePrecision.MONTH:
            return f"{self.value.year:04d}-{self.value.month:02d}"
        return self.value.isoformat()


@dataclass(frozen=True)
class CurrencyValue:
    amount: Decimal
    currency: str                           # ISO 4217
    type = DataType.CURRENCY

    def as_text(self) -> str:
        return f"{self.amount} {self.currency}"


@dataclass(frozen=True)
class UrlValue:
    url: str
    type = DataType.URL

    def as_text(self) -> str:
        return self.url


@dataclass(frozen=True)
class BlobValue:
    storage_key: str
    mime_type: str
    size: int
    sha256: str
    file_name: Optional[str] = None
    type = DataType.BLOB

    def as_text(self) -> str:
        return self.file_name or self.storage_key


@dataclass(frozen=True)
class ExternalRefValue:
    uri: str
    scheme: str = "https"
    fetch_policy: str = "ON_DEMAND"
    last_fetched_sha256: Optional[str] = None
    type = DataType.EXTERNAL_REF

    def as_text(self) -> str:
        return self.uri


@dataclass(frozen=True)
class BooleanValue:
    value: bool
    type = DataType.BOOLEAN

    def as_text(self) -> str:
        return "true" if self.value else "false"


@dataclass(frozen=True)
class QuantityValue:
    amount: Decimal
    unit: str                               # UN/ECE Rec 20 or UCUM code
    type = DataType.QUANTITY

    def as_text(self) -> str:
        return f"{_num(self.amount)} {self.unit}"


@dataclass(frozen=True)
class RangeValue:
    min: Optional[Decimal]
    max: Optional[Decimal]
    unit: Optional[str] = None
    type = DataType.RANGE

    def as_text(self) -> str:
        lo = "" if self.min is None else _num(self.min)
        hi = "" if self.max is None else _num(self.max)
        return f"{lo}–{hi}" + (f" {self.unit}" if self.unit else "")


@dataclass(frozen=True)
class EnumValue:
    codes: Tuple[str, ...]                  # code(s) from a ValueDomain
    value_domain_id: Optional[str] = None
    type = DataType.ENUM

    def as_text(self) -> str:
        return ", ".join(self.codes)


@dataclass(frozen=True)
class ItemRefValue:
    item_id: Optional[str] = None
    external_key: Optional[str] = None      # unresolved reference
    type = DataType.ITEM_REF

    def as_text(self) -> str:
        return self.item_id or self.external_key or ""


@dataclass(frozen=True)
class CompositeValue:
    """Ordered rows; each row is a tuple of (code, value) pairs, first = row key."""
    rows: Tuple[Tuple[Tuple[str, "AttributeValue"], ...], ...] = field(default=())
    type = DataType.COMPOSITE

    def as_text(self) -> str:
        return "; ".join(
            ", ".join(f"{c}: {v.as_text()}" for c, v in row) for row in self.rows)


AttributeValue = Union[
    TextValue, NumberValue, DecimalValue, DateValue, CurrencyValue, UrlValue,
    BlobValue, ExternalRefValue, BooleanValue, QuantityValue, RangeValue,
    EnumValue, ItemRefValue, CompositeValue,
]


def as_text(value: Optional[AttributeValue]) -> str:
    """Plain-text rendering; '' for None."""
    return "" if value is None else value.as_text()


def value_to_dict(value: Optional[AttributeValue]) -> Optional[Mapping[str, Any]]:
    """Canonical JSON-safe form (used for snapshot hashing and export)."""
    if value is None:
        return None
    if isinstance(value, CompositeValue):
        return {"type": value.type.value,
                "rows": [[[c, value_to_dict(v)] for c, v in row] for row in value.rows]}
    out: dict = {"type": value.type.value}
    for k, v in value.__dict__.items():
        if isinstance(v, Decimal):
            v = str(v)
        elif isinstance(v, (_dt.date, _dt.datetime)):
            v = v.isoformat()
        elif isinstance(v, Enum):
            v = v.value
        elif isinstance(v, tuple):
            v = list(v)
        out[k] = v
    return out
