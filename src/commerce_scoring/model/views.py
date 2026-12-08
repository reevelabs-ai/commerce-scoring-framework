"""Layer-resolved, read-only views of an item and frozen enrichment snapshots.

``resolve_view(item, dictionary, policy)`` applies layer precedence once, for
every layered facet, so consumers (search, export, *scoring*) never re-implement
it. The rule:

* SOURCE rows are always visible.
* An ENRICHED row is visible iff the policy includes enrichment, its review
  state is in ``policy.accepted_states`` and its activity passes the policy's
  activity filter.
* A visible ENRICHED row supersedes the SOURCE row for the same slot
  (attribute+locale+channel+sequence, text field, taxonomy, media alt text,
  content section) — **except** CUSTOMER_OWNED attributes, where a SOURCE value
  always wins (``respect_ownership``).

``take_snapshot`` freezes a view with a content hash so a score can always be
traced to the exact data it was computed on.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
from dataclasses import dataclass, field, replace
from decimal import Decimal
from enum import Enum
from typing import Dict, FrozenSet, List, Optional, Tuple

from .dictionary import AttributeDictionary
from .item import CatalogItem, ContentFact, Offering
from .layers import EnrichmentState, Layer, Ownership, ReviewState
from .provenance import new_id
from .values import AttributeValue, as_text, value_to_dict


# --------------------------------------------------------------------------- policy
@dataclass(frozen=True)
class ViewPolicy:
    name: str
    include_enriched: bool = True
    accepted_states: FrozenSet[ReviewState] = frozenset({ReviewState.ACCEPTED})
    activity_ids: Optional[FrozenSet[str]] = None           # only these runs
    exclude_activity_ids: FrozenSet[str] = frozenset()      # never these runs
    respect_ownership: bool = True
    locale: str = "*"

    def only_activities(self, *ids: str) -> "ViewPolicy":
        return replace(self, name=f"{self.name}[{','.join(ids)}]", activity_ids=frozenset(ids))

    def excluding(self, *ids: str) -> "ViewPolicy":
        return replace(self, name=f"{self.name}-[{','.join(ids)}]",
                       exclude_activity_ids=self.exclude_activity_ids | frozenset(ids))

    def admits(self, layer: Layer, review_state: ReviewState,
               activity_id: Optional[str]) -> bool:
        if layer is Layer.SOURCE:
            return True
        if not self.include_enriched or review_state not in self.accepted_states:
            return False
        if activity_id in self.exclude_activity_ids:
            return False
        return self.activity_ids is None or activity_id in self.activity_ids


#: Unenriched view — what the customer sent.
SOURCE_ONLY = ViewPolicy("source", include_enriched=False)
#: Effective view — accepted enrichment applied (same rule as v_attribute_value_effective).
EFFECTIVE = ViewPolicy("effective")
#: Candidate view — also shows PROPOSED enrichment, for scoring before review.
CANDIDATE = ViewPolicy("candidate",
                       accepted_states=frozenset({ReviewState.ACCEPTED, ReviewState.PROPOSED}))


# --------------------------------------------------------------------------- view rows
@dataclass(frozen=True)
class ResolvedAttribute:
    code: str
    attribute_id: str
    value: AttributeValue
    layer: Layer
    sequence: int = 0
    provenance_id: Optional[str] = None


@dataclass(frozen=True)
class ResolvedClassification:
    taxonomy_id: str
    code: str
    path: Tuple[str, ...]
    is_primary: bool
    layer: Layer


@dataclass(frozen=True)
class ResolvedMedia:
    media_id: Optional[str]
    url: Optional[str]
    role: str
    layer: Layer                    # layer of the asset (None url = unbound alt text)
    alt_text: Optional[str] = None
    alt_layer: Optional[Layer] = None


@dataclass(frozen=True)
class ResolvedBlock:
    section_code: str
    heading: str
    facts: Tuple[ContentFact, ...]
    layer: Layer

    @property
    def body_text(self) -> str:
        return " ".join(f.value for f in self.facts if f.value)


@dataclass(frozen=True)
class ItemView:
    item_id: str
    tenant_id: str
    policy: str
    external_key: Optional[str]
    brand: Optional[str]
    texts: Tuple[Tuple[str, str, Layer], ...]          # (field, value, layer)
    attributes: Tuple[ResolvedAttribute, ...]
    classifications: Tuple[ResolvedClassification, ...]
    media: Tuple[ResolvedMedia, ...]
    content: Tuple[ResolvedBlock, ...]
    offerings: Tuple[Offering, ...]
    activity_ids: Tuple[str, ...]                        # runs that contributed rows

    # ---- convenience accessors ------------------------------------------
    def text(self, field_name: str) -> str:
        for f, v, _ in self.texts:
            if f == field_name:
                return v
        return ""

    def attribute_text(self, code: str, sep: str = ", ") -> str:
        vals = [a for a in self.attributes if a.code == code]
        return sep.join(as_text(a.value) for a in sorted(vals, key=lambda a: a.sequence))

    @property
    def category_path(self) -> Tuple[str, ...]:
        """Primary classification path — the header's projected Domain/Sub-Domains."""
        for c in self.classifications:
            if c.is_primary:
                return c.path
        return self.classifications[0].path if self.classifications else ()

    def layer_counts(self) -> Dict[str, int]:
        rows = ([t[2] for t in self.texts] + [a.layer for a in self.attributes]
                + [c.layer for c in self.classifications] + [b.layer for b in self.content]
                + [m.alt_layer for m in self.media if m.alt_layer])
        return {layer.value: sum(1 for r in rows if r is layer) for layer in Layer}

    def to_dict(self) -> dict:
        return {
            "item_id": self.item_id, "tenant_id": self.tenant_id, "policy": self.policy,
            "external_key": self.external_key, "brand": self.brand,
            "texts": [[f, v, layer.value] for f, v, layer in self.texts],
            "attributes": [[a.code, a.sequence, value_to_dict(a.value), a.layer.value]
                           for a in self.attributes],
            "classifications": [[c.taxonomy_id, c.code, list(c.path), c.is_primary, c.layer.value]
                                for c in self.classifications],
            "media": [[m.url, m.role, m.layer.value, m.alt_text,
                       m.alt_layer.value if m.alt_layer else None] for m in self.media],
            "content": [[b.section_code, b.heading,
                         [[f.key, f.value, [list(e) for e in f.extras]] for f in b.facts],
                         b.layer.value] for b in self.content],
            "offerings": [_offering_dict(o) for o in self.offerings],
            "activity_ids": list(self.activity_ids),
        }

    def content_hash(self) -> str:
        """sha256 of the canonical data (policy name excluded: equal data, equal hash)."""
        d = self.to_dict()
        d.pop("policy")
        blob = json.dumps(d, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _offering_dict(o: Offering) -> dict:
    def s(v):
        return str(v) if isinstance(v, Decimal) else (v.value if isinstance(v, Enum) else v)
    return {k: s(v) for k, v in o.__dict__.items() if k != "prices"}


# --------------------------------------------------------------------------- resolution
def resolve_view(item: CatalogItem, dictionary: AttributeDictionary,
                 policy: ViewPolicy = EFFECTIVE) -> ItemView:
    used: set = set()

    def admit(row) -> bool:
        ok = policy.admits(row.layer, row.review_state, row.activity_id)
        if ok and row.layer is Layer.ENRICHED and row.activity_id:
            used.add(row.activity_id)
        return ok

    def locale_ok(loc: str) -> bool:
        return loc in ("*", policy.locale)

    # texts: one winner per (field, channel). Rank: ENRICHED over SOURCE, then exact
    # locale over the '*' fallback, then latest write.
    text_slots: Dict[tuple, tuple] = {}
    for i, t in enumerate(item.texts):
        if not locale_ok(t.locale) or not admit(t):
            continue
        slot = (t.field.value, t.channel)
        rank = (t.layer is Layer.ENRICHED, t.locale != "*", i)
        if slot not in text_slots or rank > text_slots[slot][0]:
            text_slots[slot] = (rank, t)
    texts = tuple((t.field.value, t.value, t.layer) for _, t in text_slots.values())

    # attributes: per BAV, source vs enriched under ownership + review rules
    attrs: List[ResolvedAttribute] = []
    for v in item.attribute_values:
        if not locale_ok(v.locale):
            continue
        ba = dictionary.attributes.get(v.attribute_id)
        code = ba.code if ba else v.attribute_id
        use_enriched = (
            v.enriched_value is not None
            and policy.admits(Layer.ENRICHED, v.review_state, v.activity_id)
            and not (policy.respect_ownership and ba is not None
                     and ba.ownership is Ownership.CUSTOMER_OWNED
                     and v.source_value is not None))
        if use_enriched:
            if v.activity_id:
                used.add(v.activity_id)
            attrs.append(ResolvedAttribute(code, v.attribute_id, v.enriched_value,
                                           Layer.ENRICHED, v.sequence, v.enriched_provenance_id))
        elif v.source_value is not None:
            attrs.append(ResolvedAttribute(code, v.attribute_id, v.source_value,
                                           Layer.SOURCE, v.sequence, v.source_provenance_id))
    attrs.sort(key=lambda a: (a.code, a.sequence))

    # classifications: per taxonomy, a visible ENRICHED assignment supersedes SOURCE
    by_tax: Dict[str, list] = {}
    for c in item.classifications:
        if admit(c):
            by_tax.setdefault(c.taxonomy_id, []).append(c)
    classes: List[ResolvedClassification] = []
    for tax, rows in by_tax.items():
        enr = [r for r in rows if r.layer is Layer.ENRICHED]
        for r in (enr or rows):
            classes.append(ResolvedClassification(tax, r.code, r.path, r.is_primary, r.layer))
    classes.sort(key=lambda c: (not c.is_primary, c.taxonomy_id))

    # media + alt texts
    alts: Dict[Optional[str], object] = {}
    unbound: List[object] = []
    for a in item.media_alt_texts:
        if not locale_ok(a.locale) or not admit(a):
            continue
        if a.media_id is None:
            unbound.append(a)
            continue
        cur = alts.get(a.media_id)
        if cur is None or a.layer is Layer.ENRICHED:
            alts[a.media_id] = a
    media: List[ResolvedMedia] = []
    for m in sorted(item.media, key=lambda m: m.sequence):
        if not admit(m):
            continue
        alt = alts.get(m.media_id)
        media.append(ResolvedMedia(m.media_id, m.url, m.role, m.layer,
                                   alt.text if alt else None, alt.layer if alt else None))
    for a in unbound:
        media.append(ResolvedMedia(None, None, a.role_hint or "UNBOUND", a.layer,
                                   a.text, a.layer))

    # content blocks: one per section_code; ENRICHED supersedes SOURCE, latest wins
    blocks: Dict[str, object] = {}
    for b in sorted(item.content_blocks, key=lambda b: b.sequence):
        if not locale_ok(b.locale) or not admit(b):
            continue
        cur = blocks.get(b.section_code)
        if cur is None or b.layer is Layer.ENRICHED:
            blocks[b.section_code] = b
    content = tuple(ResolvedBlock(b.section_code, b.heading, b.facts, b.layer)
                    for b in sorted(blocks.values(), key=lambda b: b.sequence))

    h = item.header
    return ItemView(
        item_id=h.item_id, tenant_id=h.tenant_id, policy=policy.name,
        external_key=h.external_key, brand=h.brand, texts=texts,
        attributes=tuple(attrs), classifications=tuple(classes), media=tuple(media),
        content=content, offerings=tuple(item.offerings),
        activity_ids=tuple(sorted(used)))


# --------------------------------------------------------------------------- snapshots
class SnapshotPhase(str, Enum):
    PRE = "PRE"                     # before enrichment (usually SOURCE_ONLY)
    POST = "POST"                   # after enrichment (EFFECTIVE or CANDIDATE)


@dataclass(frozen=True)
class EnrichmentSnapshot:
    """A frozen, hashed view of one item at one phase.

    Identical data yields an identical ``content_hash`` regardless of policy, so
    "POST == PRE" (nothing accepted yet) is detectable without re-scoring.
    """
    snapshot_id: str
    item_id: str
    tenant_id: str
    phase: SnapshotPhase
    policy: str
    content_hash: str
    activity_ids: Tuple[str, ...]
    enrichment_state: EnrichmentState
    taken_at: str
    view: ItemView = field(compare=False, repr=False)

    def to_dict(self, include_view: bool = False) -> dict:
        d = {"snapshot_id": self.snapshot_id, "item_id": self.item_id,
             "tenant_id": self.tenant_id, "phase": self.phase.value, "policy": self.policy,
             "content_hash": self.content_hash, "activity_ids": list(self.activity_ids),
             "enrichment_state": self.enrichment_state.value, "taken_at": self.taken_at,
             "layer_counts": self.view.layer_counts()}
        if include_view:
            d["view"] = self.view.to_dict()
        return d


def take_snapshot(item: CatalogItem, dictionary: AttributeDictionary,
                  policy: ViewPolicy, phase: SnapshotPhase,
                  *, taken_at: Optional[str] = None) -> EnrichmentSnapshot:
    view = resolve_view(item, dictionary, policy)
    digest = view.content_hash()
    return EnrichmentSnapshot(
        snapshot_id=new_id("snapshot", item.item_id, phase.value, policy.name, digest),
        item_id=item.item_id, tenant_id=item.header.tenant_id, phase=phase,
        policy=policy.name, content_hash=digest, activity_ids=view.activity_ids,
        enrichment_state=item.enrichment_state(),
        taken_at=taken_at or _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
        view=view)
