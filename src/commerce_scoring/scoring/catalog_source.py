"""Bridge from the catalog entity model to scoring subjects.

``CatalogSubjectSource`` freezes a PRE snapshot (default policy SOURCE_ONLY) and a
POST snapshot (default EFFECTIVE; use CANDIDATE to score PROPOSED enrichment
before review) of each item, persists both through the repository and turns
each into a ``ScoringSubject``. The snapshot id and content hash travel with
the subject so every score row can point back at the exact data it was
computed from.

Snapshot ids are content-addressed, so re-snapshotting unchanged data (for
example the PRE snapshot an enrichment run already recorded) yields the same
id — no duplicate snapshots.

This module and ``sinks.CatalogScoreSink`` are the only places in
``commerce_scoring.scoring`` that import ``commerce_scoring.model``.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, List, Optional, Sequence, Tuple

from ..model import (
    EFFECTIVE,
    SOURCE_ONLY,
    CatalogRepository,
    EnrichmentSnapshot,
    SnapshotPhase,
    ViewPolicy,
    take_snapshot,
)
from .subject import (
    Phase,
    ScoringSubject,
    SubjectMedia,
    SubjectPair,
    SubjectSection,
    build_dimensions,
)


@dataclass(frozen=True)
class ScoringProfile:
    """How entity data maps onto scoring inputs. Tenant- or vertical-specific."""
    title_field: str = "NAME"
    description_field: str = "LONG_DESCRIPTION"
    exclude_attributes: Tuple[str, ...] = ()
    taxonomy_id: Optional[str] = None           # None = primary classification
    alt_text_key: str = "IMAGE ALT-TEXTS"

    @classmethod
    def from_dict(cls, doc: Optional[dict]) -> "ScoringProfile":
        doc = dict(doc or {})
        if "exclude_attributes" in doc:
            doc["exclude_attributes"] = tuple(doc["exclude_attributes"])
        return cls(**doc)


def _label(external_key: Optional[str], fallback: str) -> str:
    if not external_key:
        return fallback
    tail = external_key.rstrip("/").rsplit("/", 1)[-1]
    return tail.rsplit(".", 1)[0] if "." in tail else tail


def subject_from_snapshot(snap: EnrichmentSnapshot, phase: Phase,
                          profile: ScoringProfile = ScoringProfile()) -> ScoringSubject:
    v = snap.view
    codes: List[str] = []
    for a in v.attributes:
        if a.code not in codes:
            codes.append(a.code)
    attrs = tuple((c, v.attribute_text(c)) for c in codes)

    path: Tuple[str, ...] = v.category_path
    if profile.taxonomy_id:
        path = next((c.path for c in v.classifications if c.taxonomy_id == profile.taxonomy_id),
                    path)

    off = v.offerings[0] if v.offerings else None
    subj = ScoringSubject(
        subject_id=v.item_id, phase=phase, title=v.text(profile.title_field),
        description=v.text(profile.description_field) if profile.description_field else "",
        brand=v.brand or "", label=_label(v.external_key, v.item_id),
        attributes=attrs, category_path=path,
        sections=tuple(SubjectSection(b.section_code, b.heading, b.body_text, b.layer.value)
                       for b in v.content),
        media=tuple(SubjectMedia(m.url, m.role, m.alt_text) for m in v.media),
        price=off.price if off else None, currency=off.price_currency if off else None,
        sale_price=off.discount_price if off else None,
        quantity=off.quantity if off else None,
        snapshot_id=snap.snapshot_id, content_hash=snap.content_hash,
        meta={"tenant_id": v.tenant_id, "policy": snap.policy,
              "enrichment_state": snap.enrichment_state.value,
              "activity_ids": list(snap.activity_ids), "layer_counts": v.layer_counts()})
    dims = build_dimensions(subj, exclude_attributes=profile.exclude_attributes,
                            alt_text_key=profile.alt_text_key)
    return ScoringSubject(**{**subj.__dict__, "dimensions": dims})


class CatalogSubjectSource:
    def __init__(self, repo: CatalogRepository, *, profile: ScoringProfile = ScoringProfile(),
                 pre_policy: ViewPolicy = SOURCE_ONLY, post_policy: ViewPolicy = EFFECTIVE,
                 persist_snapshots: bool = True):
        self.repo = repo
        self.profile = profile
        self.pre_policy = pre_policy
        self.post_policy = post_policy
        self.persist_snapshots = persist_snapshots

    def _snap(self, item, policy: ViewPolicy, phase: SnapshotPhase) -> EnrichmentSnapshot:
        snap = take_snapshot(item, self.repo.dictionary, policy, phase)
        if self.persist_snapshots:
            existing = self.repo.get_snapshot(snap.snapshot_id)
            if existing is not None:
                return existing
            self.repo.put_snapshot(snap)
        return snap

    def pairs(self, phases: Sequence[Phase],
              item_ids: Optional[Iterable[str]] = None) -> List[SubjectPair]:
        want = set(phases)
        out = []
        for item in self.repo.items(item_ids):
            pre = post = None
            if Phase.PRE in want:
                pre = subject_from_snapshot(
                    self._snap(item, self.pre_policy, SnapshotPhase.PRE), Phase.PRE, self.profile)
            if Phase.POST in want:
                post = subject_from_snapshot(
                    self._snap(item, self.post_policy, SnapshotPhase.POST), Phase.POST,
                    self.profile)
            out.append(SubjectPair(item.item_id, pre, post))
        return out

    def describe(self) -> dict:
        return {"source": "catalog", "pre_policy": self.pre_policy.name,
                "post_policy": self.post_policy.name}
