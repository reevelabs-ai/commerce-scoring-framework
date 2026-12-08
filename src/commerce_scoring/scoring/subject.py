"""What a metric scores: a ``ScoringSubject`` — one item at one phase.

Subjects are deliberately model-agnostic: plain text and numbers, no model
types. A ``SubjectSource`` (e.g. ``CatalogSubjectSource``) builds them from frozen
snapshots, which keeps the scoring module independent of how the catalog is
stored and lets tests build subjects by hand.

``dimensions`` is the canonical ``(dimensionKey, dimensionValue)`` bag the
RVI/QAI/PCC backends consume. The PRE and POST subjects of an item use **one
key namespace** (``color`` is ``color`` in both), so the RVI frozen universe
sees shared keys as tier-1 and enrichment-only sections as tier-2.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum
from typing import Dict, List, Optional, Tuple


class Phase(str, Enum):
    PRE = "PRE"        # unenriched
    POST = "POST"      # enriched


@dataclass(frozen=True)
class SubjectSection:
    code: str
    heading: str
    text: str
    layer: str = "ENRICHED"


@dataclass(frozen=True)
class SubjectMedia:
    url: Optional[str]
    role: str
    alt_text: Optional[str] = None


@dataclass(frozen=True)
class ScoringSubject:
    subject_id: str
    phase: Phase
    title: str = ""
    description: str = ""
    brand: str = ""
    label: str = ""                                      # display id (variation, SKU)
    attributes: Tuple[Tuple[str, str], ...] = ()         # (code, text)
    category_path: Tuple[str, ...] = ()
    sections: Tuple[SubjectSection, ...] = ()
    media: Tuple[SubjectMedia, ...] = ()
    price: Optional[Decimal] = None
    currency: Optional[str] = None
    sale_price: Optional[Decimal] = None
    quantity: Optional[int] = None
    dimensions: Tuple[Tuple[str, str], ...] = ()         # canonical bag for the algorithms
    snapshot_id: Optional[str] = None
    content_hash: Optional[str] = None
    meta: Dict[str, object] = field(default_factory=dict, compare=False)

    def attribute(self, code: str) -> str:
        for c, v in self.attributes:
            if c == code:
                return v
        return ""

    @property
    def segment(self) -> str:
        return self.category_path[0].lower() if self.category_path else "default"

    def dimension_map(self) -> Dict[str, str]:
        return dict(self.dimensions)

    def payload(self) -> dict:
        """Wire shape: {"enrichmentTargetId", "dimensions": [{key, value}]}."""
        return {"enrichmentTargetId": self.subject_id,
                "dimensions": [{"dimensionKey": k, "dimensionValue": v}
                               for k, v in self.dimensions]}


def build_dimensions(subject: ScoringSubject, *,
                     exclude_attributes: Tuple[str, ...] = (),
                     alt_text_key: str = "IMAGE ALT-TEXTS") -> Tuple[Tuple[str, str], ...]:
    """Canonical dimension bag from a subject's structured fields."""
    dims: List[Tuple[str, str]] = []
    if subject.title:
        dims.append(("name", subject.title))
    if subject.description:
        dims.append(("description", subject.description))
    if subject.brand:
        dims.append(("brand", subject.brand))
    for code, text in subject.attributes:
        if text and code not in exclude_attributes:
            dims.append((code, text))
    if subject.category_path:
        dims.append(("breadcrumbs", " > ".join(subject.category_path)))
    if subject.price is not None:
        dims.append(("price", f"{subject.price} {subject.currency or ''}".strip()))
    alts = [m.alt_text for m in subject.media if m.alt_text]
    if alts:
        dims.append((alt_text_key, " ".join(alts)))
    for s in subject.sections:
        if s.text:
            dims.append((s.heading, s.text))
    return tuple(dims)


@dataclass(frozen=True)
class SubjectPair:
    """The PRE and POST subjects of one item. Either side may be missing."""
    subject_id: str
    pre: Optional[ScoringSubject] = None
    post: Optional[ScoringSubject] = None

    def get(self, phase: Phase) -> Optional[ScoringSubject]:
        return self.pre if phase is Phase.PRE else self.post

    @property
    def label(self) -> str:
        s = self.pre or self.post
        return (s.label or s.subject_id) if s else self.subject_id

    @property
    def unchanged(self) -> bool:
        """POST carries exactly the PRE data (nothing accepted yet)."""
        return (self.pre is not None and self.post is not None
                and self.pre.content_hash is not None
                and self.pre.content_hash == self.post.content_hash)
