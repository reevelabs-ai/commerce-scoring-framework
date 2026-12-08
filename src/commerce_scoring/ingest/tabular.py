"""Tabular feeds (CSV, spreadsheet exports, SQL rows) -> item documents.

The mapping is pure data. Rows that share the ``key`` column are grouped into
one item (e.g. one row per size of a product); a column ref marked
``per_row`` collects the distinct values of all rows of the group, otherwise
the first row's value is used. Example::

    {"key": "url",
     "external_id": "id", "name": "title", "brand": "brand",
     "description": "body",
     "category": {"column": "breadcrumbs", "separator": ">"},
     "attributes": {"color": "color", "size": {"column": "size", "per_row": true}},
     "identifiers": {"SKU": {"column": "sku", "per_row": true}},
     "media": [{"column": "image", "role": "HERO"},
               {"column": "more_images", "role": "ADDITIONAL", "split": "urls"}],
     "offer": {"price": "price", "sale_price": "sale_price", "currency": "currency",
               "quantity": {"column": "qty", "aggregate": "sum"}},
     "varies_by": ["size"]}

A column ref is either a column name or ``{"column": ..., "per_row": bool,
"split": "urls" | "<separator>", "aggregate": "sum" | "first"}``.
"""
from __future__ import annotations

import csv
import re
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence

_URL_SPLIT = re.compile(r",(?=\s*https?://)")


@dataclass(frozen=True)
class ColumnRef:
    column: str
    per_row: bool = False
    split: Optional[str] = None          # "urls" or a literal separator
    aggregate: str = "first"             # "first" | "sum"
    separator: str = ">"                 # category paths

    @classmethod
    def parse(cls, raw: Any) -> Optional["ColumnRef"]:
        if raw is None:
            return None
        if isinstance(raw, str):
            return cls(raw)
        return cls(column=raw["column"], per_row=bool(raw.get("per_row", False)),
                   split=raw.get("split"), aggregate=raw.get("aggregate", "first"),
                   separator=raw.get("separator", ">"))

    def _split(self, value: str) -> List[str]:
        if not self.split:
            return [value]
        parts = _URL_SPLIT.split(value) if self.split == "urls" else value.split(self.split)
        return [p.strip() for p in parts if p.strip()]

    def values(self, rows: Sequence[dict]) -> List[str]:
        src = rows if self.per_row else rows[:1]
        out: "OrderedDict[str, None]" = OrderedDict()
        for r in src:
            v = r.get(self.column)
            if v is None:
                continue
            for part in self._split(str(v).strip()):
                if part:
                    out[part] = None
        return list(out)

    def scalar(self, rows: Sequence[dict]) -> Optional[str]:
        if self.aggregate == "sum":
            total, seen = 0, False
            for r in rows:
                raw = str(r.get(self.column) or "").strip()
                if raw.lstrip("-").isdigit():
                    total += int(raw)
                    seen = True
            return str(total) if seen else None
        vals = self.values(rows)
        return vals[0] if vals else None


@dataclass
class TabularMapping:
    key: str
    fields: Dict[str, ColumnRef] = field(default_factory=dict)      # name/brand/...
    category: Optional[ColumnRef] = None
    attributes: Dict[str, ColumnRef] = field(default_factory=dict)
    identifiers: Dict[str, ColumnRef] = field(default_factory=dict)
    media: List[tuple] = field(default_factory=list)                 # (ColumnRef, role)
    offer: Dict[str, ColumnRef] = field(default_factory=dict)
    varies_by: tuple = ()
    delimiter: str = ","

    _SCALARS = ("external_id", "name", "brand", "description")

    @classmethod
    def from_dict(cls, doc: dict) -> "TabularMapping":
        if not doc.get("key"):
            raise ValueError("tabular mapping needs a 'key' column")
        return cls(
            key=doc["key"],
            fields={k: ColumnRef.parse(doc[k]) for k in cls._SCALARS if doc.get(k)},
            category=ColumnRef.parse(doc.get("category")),
            attributes={c: ColumnRef.parse(r) for c, r in (doc.get("attributes") or {}).items()},
            identifiers={s: ColumnRef.parse(r)
                         for s, r in (doc.get("identifiers") or {}).items()},
            media=[(ColumnRef.parse(m), str(m.get("role", "ADDITIONAL")).upper())
                   for m in doc.get("media") or ()],
            offer={k: ColumnRef.parse(r) for k, r in (doc.get("offer") or {}).items() if r},
            varies_by=tuple(doc.get("varies_by") or ()),
            delimiter=doc.get("delimiter", ","))

    # ------------------------------------------------------------------ rows -> docs
    def documents(self, rows: Iterable[dict], *, keys: Optional[Iterable[str]] = None,
                  limit: Optional[int] = None) -> List[dict]:
        wanted = set(keys) if keys is not None else None
        groups: "OrderedDict[str, List[dict]]" = OrderedDict()
        for row in rows:
            k = (row.get(self.key) or "").strip()
            if not k or (wanted is not None and k not in wanted):
                continue
            if k not in groups and limit is not None and len(groups) >= limit:
                continue
            groups.setdefault(k, []).append(row)
        return [self._doc(k, rs) for k, rs in groups.items()]

    def _doc(self, key: str, rows: List[dict]) -> dict:
        doc: Dict[str, Any] = {"key": key}
        for name, ref in self.fields.items():
            doc[name] = ref.scalar(rows)
        if self.category is not None:
            raw = self.category.scalar(rows)
            doc["category"] = ([p.strip() for p in raw.split(self.category.separator)
                                if p.strip()] if raw else [])
        doc["attributes"] = {c: (r.values(rows) if r.per_row else r.scalar(rows))
                             for c, r in self.attributes.items()}
        doc["identifiers"] = {s: r.values(rows) for s, r in self.identifiers.items()}
        doc["media"] = [{"url": u, "role": role} for ref, role in self.media
                        for u in ref.values(rows)]
        if self.offer:
            doc["offer"] = {k: r.scalar(rows) for k, r in self.offer.items()}
        if len(rows) > 1 and self.varies_by:
            doc["varies_by"] = list(self.varies_by)
        return doc

    def read_csv(self, path: str, **kw) -> List[dict]:
        with open(path, encoding="utf-8", newline="") as f:
            return self.documents(csv.DictReader(f, delimiter=self.delimiter), **kw)
