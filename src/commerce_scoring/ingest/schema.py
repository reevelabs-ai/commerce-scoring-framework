"""Catalog schema: tenant, taxonomy and attribute dictionary, declared as data."""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, List, Optional, Tuple

from ..model import (
    AttributeDictionary,
    BooleanValue,
    BusinessAttribute,
    DataType,
    DecimalValue,
    EnumValue,
    NumberValue,
    Ownership,
    TextValue,
    UrlValue,
    new_id,
)

#: Feed placeholders that mean "no value" (compared case-insensitively).
DEFAULT_NULL_TOKENS: Tuple[str, ...] = ("", "n/a", "na", "none", "null")


@dataclass(frozen=True)
class AttributeSpec:
    """One business attribute of the catalog.

    ``ownership`` decides who wins when both layers carry a value:
    ``CUSTOMER_OWNED`` (source always wins), ``CONTESTED`` (accepted enrichment
    wins) or ``ENRICHMENT_OWNED``.
    """
    code: str
    data_type: DataType = DataType.TEXT
    ownership: Ownership = Ownership.CONTESTED
    multi_valued: bool = False
    label: Optional[str] = None
    value_domain_id: Optional[str] = None

    @classmethod
    def from_dict(cls, code: str, doc: Any) -> "AttributeSpec":
        doc = {} if doc is None else ({"data_type": doc} if isinstance(doc, str) else dict(doc))
        return cls(code=code,
                   data_type=DataType(str(doc.get("data_type", "TEXT")).upper()),
                   ownership=Ownership(str(doc.get("ownership", "CONTESTED")).upper()),
                   multi_valued=bool(doc.get("multi_valued", False)),
                   label=doc.get("label"), value_domain_id=doc.get("value_domain_id"))

    def to_dict(self) -> dict:
        return {"data_type": self.data_type.value, "ownership": self.ownership.value,
                "multi_valued": self.multi_valued, "label": self.label,
                "value_domain_id": self.value_domain_id}


@dataclass
class CatalogSchema:
    tenant_id: str = "default"
    taxonomy_id: str = "site"
    external_source: str = "feed"
    attributes: List[AttributeSpec] = field(default_factory=list)
    null_tokens: Tuple[str, ...] = DEFAULT_NULL_TOKENS

    # ------------------------------------------------------------------ (de)serialisation
    @classmethod
    def from_dict(cls, doc: Optional[dict]) -> "CatalogSchema":
        doc = doc or {}
        attrs = doc.get("attributes", {})
        if isinstance(attrs, list):          # [{"code": ..., ...}] also accepted
            attrs = {a["code"]: {k: v for k, v in a.items() if k != "code"} for a in attrs}
        return cls(tenant_id=doc.get("tenant_id", "default"),
                   taxonomy_id=doc.get("taxonomy_id", "site"),
                   external_source=doc.get("external_source", "feed"),
                   attributes=[AttributeSpec.from_dict(c, a) for c, a in attrs.items()],
                   null_tokens=tuple(t.lower() for t in
                                     doc.get("null_tokens", DEFAULT_NULL_TOKENS)))

    def to_dict(self) -> dict:
        return {"tenant_id": self.tenant_id, "taxonomy_id": self.taxonomy_id,
                "external_source": self.external_source, "null_tokens": list(self.null_tokens),
                "attributes": {a.code: a.to_dict() for a in self.attributes}}

    # ------------------------------------------------------------------ helpers
    def spec(self, code: str) -> Optional[AttributeSpec]:
        return next((a for a in self.attributes if a.code == code), None)

    def attribute_id(self, code: str) -> str:
        return new_id("attr", self.tenant_id, code)

    def is_filled(self, raw: Any) -> bool:
        if raw is None:
            return False
        if isinstance(raw, (list, tuple)):
            return any(self.is_filled(r) for r in raw)
        return str(raw).strip().lower() not in self.null_tokens

    def value(self, code: str, raw: Any):
        """Typed value for a raw scalar; unparseable numbers fall back to text."""
        spec = self.spec(code) or AttributeSpec(code)
        text = str(raw).strip()
        dt = spec.data_type
        if dt is DataType.BOOLEAN:
            return BooleanValue(text.lower() in ("true", "yes", "y", "1"))
        if dt is DataType.ENUM:
            return EnumValue((text.lower(),), value_domain_id=spec.value_domain_id or code)
        if dt is DataType.URL:
            return UrlValue(text)
        try:
            if dt is DataType.NUMBER:
                return NumberValue(int(text))
            if dt is DataType.DECIMAL:
                return DecimalValue(Decimal(text), source_lexeme=text)
        except (ValueError, InvalidOperation):
            pass
        return TextValue(text)

    def register(self, dictionary: AttributeDictionary) -> AttributeDictionary:
        """Add every declared attribute to ``dictionary`` (idempotent)."""
        for a in self.attributes:
            if dictionary.by_code(a.code) is None:
                dictionary.add(BusinessAttribute(
                    attribute_id=self.attribute_id(a.code), code=a.code, data_type=a.data_type,
                    labels=(("en", a.label or a.code.replace("_", " ").title()),),
                    ownership=a.ownership, max_cardinality=None if a.multi_valued else 1,
                    value_domain_id=a.value_domain_id))
        return dictionary
