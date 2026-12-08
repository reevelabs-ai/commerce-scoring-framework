"""The CatalogItem aggregate with layered facets.

What is layered (SOURCE vs ENRICHED) and what is not:

| Facet                       | Layered? | How                                         |
|-----------------------------|----------|---------------------------------------------|
| BusinessAttributeValue      | yes      | ``source_value`` + ``enriched_value``       |
| ItemText (name, descr.)     | yes      | one row per layer (``layer`` column)         |
| ClassificationAssignment    | yes      | one row per layer                            |
| MediaAsset / MediaAltText   | yes      | alt-text rows per layer                     |
| ContentBlock                | yes      | usually ENRICHED-only                       |
| CatalogItemHeader           | no       | identity + customer-owned scalars            |
| Offering / OfferingPrice    | no       | commercial, ``origin`` tag only       |

All rows are frozen; review transitions replace rows (``CatalogItem.review``).
SOURCE rows are always considered ACCEPTED — they are the customer's truth.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from decimal import Decimal
from enum import Enum
from typing import Callable, Iterator, List, Optional, Tuple

from .layers import EnrichmentState, Layer, Origin, ReviewState
from .values import AttributeValue

_SLUG = re.compile(r"[^a-z0-9]+")


def section_code(heading: str) -> str:
    """Stable slug for a section heading: 'MATERIAL & CONSTRUCTION' -> 'material_construction'."""
    return _SLUG.sub("_", heading.lower()).strip("_")


# --------------------------------------------------------------------------- header
class ItemType(str, Enum):
    PRODUCT = "PRODUCT"
    SERVICE = "SERVICE"
    BUNDLE = "BUNDLE"


@dataclass
class CatalogItemHeader:
    """Names and descriptions are localisable text -> ``ItemText`` rows.

    ``businessDomain``/``subDomain1..3`` are projected from the primary
    classification at view time (``ItemView.category_path``), not stored here.
    """
    item_id: str
    tenant_id: str
    item_type: ItemType = ItemType.PRODUCT
    external_product_id: Optional[str] = None
    external_key: Optional[str] = None          # round-trip identity
    external_source: Optional[str] = None
    brand: Optional[str] = None
    parent_item_id: Optional[str] = None
    is_sellable: bool = True
    varies_by: Tuple[str, ...] = ()
    attribute_family_id: Optional[str] = None
    lifecycle_status: str = "ACTIVE"
    version: int = 1
    ingestion_id: Optional[str] = None
    source_modified_at: Optional[str] = None


# --------------------------------------------------------------------------- layered facets
class TextField(str, Enum):
    NAME = "NAME"
    ALTERNATE_NAME = "ALTERNATE_NAME"
    SHORT_DESCRIPTION = "SHORT_DESCRIPTION"
    LONG_DESCRIPTION = "LONG_DESCRIPTION"


@dataclass(frozen=True)
class ItemText:
    text_id: str
    field: TextField
    value: str
    layer: Layer = Layer.SOURCE
    locale: str = "*"
    channel: str = "*"
    review_state: ReviewState = ReviewState.ACCEPTED
    provenance_id: Optional[str] = None
    activity_id: Optional[str] = None


@dataclass(frozen=True)
class BusinessAttributeValue:
    """two-layer value. ``source_value`` is immutable; review acts on enriched."""
    value_id: str
    attribute_id: str
    source_value: Optional[AttributeValue] = None
    enriched_value: Optional[AttributeValue] = None
    review_state: ReviewState = ReviewState.PROPOSED    # state of enriched_value
    locale: str = "*"
    channel: str = "*"
    sequence: int = 0
    source_provenance_id: Optional[str] = None
    enriched_provenance_id: Optional[str] = None
    activity_id: Optional[str] = None                   # activity that wrote enriched_value

    @property
    def has_enrichment(self) -> bool:
        return self.enriched_value is not None


@dataclass(frozen=True)
class ItemIdentifier:
    scheme: str                     # GTIN, SKU, MPN, CUSTOMER, VARIATION ...
    value: str
    packaging_level: Optional[str] = None


class ClassificationSource(str, Enum):
    CUSTOMER = "CUSTOMER"
    ML = "ML"
    RULE = "RULE"
    USER = "USER"


@dataclass(frozen=True)
class ClassificationAssignment:
    """Layered classification: an ENRICHED row is a proposal against the same taxonomy."""
    assignment_id: str
    taxonomy_id: str
    code: str
    path: Tuple[str, ...]
    layer: Layer = Layer.SOURCE
    source: ClassificationSource = ClassificationSource.CUSTOMER
    confidence: Optional[float] = None
    is_primary: bool = True
    version: Optional[str] = None
    review_state: ReviewState = ReviewState.ACCEPTED
    provenance_id: Optional[str] = None
    activity_id: Optional[str] = None


@dataclass(frozen=True)
class MediaAsset:
    """An image/video reference. ``layer`` says who supplied the asset itself."""
    media_id: str
    url: str
    role: str = "ADDITIONAL"        # HERO, ON_FIGURE, ADDITIONAL, DETAIL, VIDEO ...
    sequence: int = 0
    layer: Layer = Layer.SOURCE
    mime_type: Optional[str] = None
    review_state: ReviewState = ReviewState.ACCEPTED
    provenance_id: Optional[str] = None
    activity_id: Optional[str] = None


@dataclass(frozen=True)
class MediaAltText:
    """Alt text for a media asset. ``media_id`` is None when enrichment wrote alt
    text for an image role it could not bind to a known asset (``role_hint``)."""
    alt_id: str
    text: str
    media_id: Optional[str] = None
    role_hint: Optional[str] = None
    layer: Layer = Layer.ENRICHED
    locale: str = "*"
    review_state: ReviewState = ReviewState.PROPOSED
    provenance_id: Optional[str] = None
    activity_id: Optional[str] = None


@dataclass(frozen=True)
class ContentFact:
    key: str
    value: str
    extras: Tuple[Tuple[str, str], ...] = ()     # nested bullets, e.g. image_url


@dataclass(frozen=True)
class ContentBlock:
    """Enrichment-only narrative content, typed by a governed ContentSectionType."""
    block_id: str
    section_code: str
    heading: str
    facts: Tuple[ContentFact, ...] = ()
    layer: Layer = Layer.ENRICHED
    locale: str = "*"
    sequence: int = 0
    review_state: ReviewState = ReviewState.PROPOSED
    provenance_id: Optional[str] = None
    activity_id: Optional[str] = None

    @property
    def body_text(self) -> str:
        return " ".join(f.value for f in self.facts if f.value)


# --------------------------------------------------------------------------- offering (single layer)
@dataclass(frozen=True)
class OfferingPrice:
    price_type: str                 # ONE_TIME, RECURRING, USAGE, DISCOUNT ...
    amount: Decimal
    currency: str
    valid_from: Optional[str] = None
    valid_to: Optional[str] = None


@dataclass(frozen=True)
class Offering:
    """Commercial terms. Not layered: price/stock are customer-owned facts
    and appear identically in the PRE and POST views."""
    offering_id: str
    specification_id: str
    seller_sku: Optional[str] = None
    price: Optional[Decimal] = None
    price_currency: Optional[str] = None
    discount_price: Optional[Decimal] = None
    availability: Optional[str] = None      # schema.org ItemAvailability
    quantity: Optional[int] = None
    origin: Origin = Origin.DEFAULTED       # DEFAULT_FROM_FLAT_FEED -> DEFAULTED
    provenance_id: Optional[str] = None
    prices: Tuple[OfferingPrice, ...] = ()


# --------------------------------------------------------------------------- aggregate
_LAYERED = ("texts", "classifications", "media", "media_alt_texts", "content_blocks")


@dataclass
class CatalogItem:
    header: CatalogItemHeader
    identifiers: List[ItemIdentifier] = field(default_factory=list)
    texts: List[ItemText] = field(default_factory=list)
    attribute_values: List[BusinessAttributeValue] = field(default_factory=list)
    classifications: List[ClassificationAssignment] = field(default_factory=list)
    media: List[MediaAsset] = field(default_factory=list)
    media_alt_texts: List[MediaAltText] = field(default_factory=list)
    content_blocks: List[ContentBlock] = field(default_factory=list)
    offerings: List[Offering] = field(default_factory=list)

    @property
    def item_id(self) -> str:
        return self.header.item_id

    # ---- attribute helpers -------------------------------------------------
    def value_for(self, attribute_id: str, *, locale: str = "*", channel: str = "*",
                  sequence: int = 0) -> Optional[BusinessAttributeValue]:
        for v in self.attribute_values:
            if (v.attribute_id, v.locale, v.channel, v.sequence) == (
                    attribute_id, locale, channel, sequence):
                return v
        return None

    def set_source_value(self, value_id: str, attribute_id: str, value: AttributeValue,
                         *, sequence: int = 0, provenance_id: Optional[str] = None,
                         locale: str = "*", channel: str = "*") -> BusinessAttributeValue:
        if self.value_for(attribute_id, locale=locale, channel=channel, sequence=sequence):
            raise ValueError(f"source value already set for {attribute_id}[{sequence}]"
                             " — SOURCE is immutable; re-ingest creates a new item version")
        bav = BusinessAttributeValue(value_id, attribute_id, source_value=value,
                                     locale=locale, channel=channel, sequence=sequence,
                                     source_provenance_id=provenance_id)
        self.attribute_values.append(bav)
        return bav

    def propose_value(self, value_id: str, attribute_id: str, value: AttributeValue, *,
                      activity_id: str, provenance_id: Optional[str] = None,
                      sequence: int = 0, locale: str = "*", channel: str = "*",
                      review_state: ReviewState = ReviewState.PROPOSED) -> BusinessAttributeValue:
        """Write the ENRICHED layer of a value, keeping its SOURCE layer untouched."""
        cur = self.value_for(attribute_id, locale=locale, channel=channel, sequence=sequence)
        if cur is None:
            new = BusinessAttributeValue(value_id, attribute_id, enriched_value=value,
                                         review_state=review_state, locale=locale,
                                         channel=channel, sequence=sequence,
                                         enriched_provenance_id=provenance_id,
                                         activity_id=activity_id)
            self.attribute_values.append(new)
            return new
        new = replace(cur, enriched_value=value, review_state=review_state,
                      enriched_provenance_id=provenance_id, activity_id=activity_id)
        self.attribute_values[self.attribute_values.index(cur)] = new
        return new

    # ---- layered-row iteration and review ----------------------------------
    def enriched_rows(self) -> Iterator[object]:
        for v in self.attribute_values:
            if v.has_enrichment:
                yield v
        for name in _LAYERED:
            for row in getattr(self, name):
                if row.layer is Layer.ENRICHED:
                    yield row

    def review(self, state: ReviewState, *, activity_id: Optional[str] = None,
               where: Optional[Callable[[object], bool]] = None) -> int:
        """Move ENRICHED rows (optionally of one activity / matching ``where``) to
        ``state``. Returns the number of rows changed. SOURCE rows are untouched."""
        def eligible(row) -> bool:
            return ((activity_id is None or row.activity_id == activity_id)
                    and (where is None or where(row)) and row.review_state is not state)

        changed = 0
        for i, v in enumerate(self.attribute_values):
            if v.has_enrichment and eligible(v):
                self.attribute_values[i] = replace(v, review_state=state)
                changed += 1
        for name in _LAYERED:
            rows = getattr(self, name)
            for i, row in enumerate(rows):
                if row.layer is Layer.ENRICHED and eligible(row):
                    rows[i] = replace(row, review_state=state)
                    changed += 1
        return changed

    def enrichment_state(self) -> EnrichmentState:
        states = [r.review_state for r in self.enriched_rows()]
        if not states:
            return EnrichmentState.NOT_ENRICHED
        live = [s for s in states if s is not ReviewState.REJECTED]
        if not live:                    # everything rejected: nothing will ever surface
            return EnrichmentState.NOT_ENRICHED
        accepted = sum(1 for s in live if s is ReviewState.ACCEPTED)
        if accepted == len(live):
            return EnrichmentState.ACCEPTED
        if accepted:
            return EnrichmentState.PARTIALLY_ACCEPTED
        return EnrichmentState.PROPOSED

    def activity_ids(self) -> Tuple[str, ...]:
        return tuple(sorted({r.activity_id for r in self.enriched_rows() if r.activity_id}))
