"""Item and enrichment *documents* -> catalog entities.

Documents are plain JSON-able dicts, so every channel (Python, CLI, REST)
feeds the model the same way. All keys except ``key`` are optional.

Item document (SOURCE layer)::

    {"key": "https://shop.example/p/123",        # external key: round-trip identity
     "external_id": "123", "brand": "ACME",
     "name": "Classic Tote", "description": "...",
     "category": ["Women", "Bags"],              # or "Women > Bags"
     "attributes": {"color": "Black", "size": ["S", "M"]},
     "identifiers": {"SKU": ["T-1-S", "T-1-M"]},
     "media": [{"url": "https://.../hero.jpg", "role": "HERO"}],
     "offer": {"price": "95.00", "currency": "USD", "sale_price": null,
               "quantity": 7, "seller_sku": "T-1"},
     "varies_by": ["size"]}

Enrichment document (ENRICHED layer, one per item per enrichment run)::

    {"key": "https://shop.example/p/123",
     "model": "my-llm-v2", "enriched_at": "2026-01-01T00:00:00Z",
     "name": "Classic Pebble-Leather Tote",
     "category": "Women > Bags > Totes",
     "attributes": {"material": "Pebble leather"},
     "sections": [{"heading": "Material & Construction",
                   "facts": [{"key": "Leather", "value": "Full-grain pebble"}]},
                  {"heading": "Story", "text": "Designed for the daily commute."}],
     "alt_texts": [{"role": "HERO", "text": "Black tote, front view",
                    "image_url": "https://.../hero.jpg"}]}

Enrichment rows are written PROPOSED by default; nothing becomes visible in the
EFFECTIVE view until reviewed. A PRE snapshot of each item is frozen *before*
its enrichment is applied, so POST scores trace back to the exact unenriched
data the run saw.
"""
from __future__ import annotations

from collections import OrderedDict
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from ..model import (
    SOURCE_ONLY,
    ActivityKind,
    CatalogItem,
    CatalogItemHeader,
    CatalogRepository,
    ClassificationAssignment,
    ClassificationSource,
    ContentBlock,
    ContentFact,
    ContentSectionType,
    EnrichmentActivity,
    IngestionRecord,
    ItemIdentifier,
    ItemText,
    Layer,
    MediaAltText,
    MediaAsset,
    Offering,
    Origin,
    Provenance,
    ReviewState,
    SnapshotPhase,
    TextField,
    new_id,
    section_code,
    take_snapshot,
)
from .schema import AttributeSpec, CatalogSchema


def norm_url(url: str) -> str:
    """Identity of a media URL: query string dropped, case-folded."""
    return url.split("?", 1)[0].strip().lower()


def parse_path(raw: Any, separator: str = ">") -> Tuple[str, ...]:
    if raw is None:
        return ()
    parts = raw if isinstance(raw, (list, tuple)) else str(raw).split(separator)
    return tuple(str(p).strip() for p in parts if str(p).strip())


def parse_money(raw: Any) -> Tuple[Optional[Decimal], Optional[str]]:
    """``'95.00 USD'`` -> ``(Decimal('95.00'), 'USD')``; numbers pass through."""
    if raw is None or raw == "":
        return None, None
    if isinstance(raw, (int, float, Decimal)):
        return Decimal(str(raw)), None
    parts = str(raw).split()
    try:
        amt = Decimal(parts[0].replace(",", "").lstrip("$€£"))
    except (InvalidOperation, IndexError):
        return None, None
    return amt, (parts[1] if len(parts) > 1 else None)


def _as_list(raw: Any) -> List[Any]:
    if raw is None:
        return []
    return list(raw) if isinstance(raw, (list, tuple)) else [raw]


def _source_name(item: CatalogItem) -> str:
    for t in item.texts:
        if t.field is TextField.NAME and t.layer is Layer.SOURCE:
            return t.value
    return ""


class DocumentLoader:
    """Writes documents into a ``CatalogRepository`` under a ``CatalogSchema``.

    Attributes a document uses but the schema does not declare are added to the
    schema (and dictionary) as TEXT / CONTESTED / single-valued.
    """

    def __init__(self, repo: CatalogRepository, schema: CatalogSchema):
        self.repo = repo
        self.schema = schema
        schema.register(repo.dictionary)

    # ================================================================== SOURCE
    def load_items(self, docs: Iterable[dict], *, source_format: str = "JSON",
                   batch_id: Optional[str] = None) -> List[str]:
        """Create one ``CatalogItem`` per document (SOURCE layer only). Returns item ids.

        A document whose ``key`` already exists is skipped (SOURCE is immutable;
        re-ingesting changed data is a new item version, out of scope here).
        """
        docs = [d for d in docs if d.get("key")]
        sch = self.schema
        ingestion = IngestionRecord(
            new_id("ingestion", sch.tenant_id, batch_id or sch.external_source,
                   *(d["key"] for d in docs[:1])),
            sch.tenant_id, sch.external_source, source_format, record_count=len(docs))
        self.repo.put_ingestion(ingestion)
        prov = Provenance(new_id("prov", ingestion.ingestion_id), Origin.CUSTOMER,
                          agent=sch.external_source)
        self.repo.put_provenance(prov)

        ids = []
        for doc in docs:
            if self.repo.find_by_external_key(doc["key"]) is not None:
                continue
            item = self._item(doc, ingestion.ingestion_id, prov.provenance_id)
            self.repo.put_item(item)
            ids.append(item.item_id)
        return ids

    def _item(self, doc: dict, ingestion_id: str, pid: str) -> CatalogItem:
        sch = self.schema
        iid = new_id("item", sch.tenant_id, doc["key"])
        brand = doc.get("brand")
        item = CatalogItem(CatalogItemHeader(
            item_id=iid, tenant_id=sch.tenant_id,
            external_product_id=(str(doc["external_id"]) if doc.get("external_id") else None),
            external_key=doc["key"], external_source=sch.external_source,
            brand=str(brand).strip() if sch.is_filled(brand) else None,
            varies_by=tuple(doc.get("varies_by") or ()), ingestion_id=ingestion_id))

        if doc.get("external_id"):
            item.identifiers.append(ItemIdentifier("CUSTOMER", str(doc["external_id"])))
        idents = doc.get("identifiers") or {}
        if isinstance(idents, list):           # [{"type": "SKU", "value": "..."}] form
            grouped: "OrderedDict[str, list]" = OrderedDict()
            for i in idents:
                grouped.setdefault(i.get("type") or "OTHER", []).append(i.get("value"))
            idents = grouped
        for scheme, values in idents.items():
            for v in OrderedDict.fromkeys(str(x).strip() for x in _as_list(values)):
                if sch.is_filled(v):
                    item.identifiers.append(ItemIdentifier(str(scheme), v))

        for fld, key in ((TextField.NAME, "name"), (TextField.LONG_DESCRIPTION, "description")):
            if sch.is_filled(doc.get(key)):
                item.texts.append(ItemText(new_id(iid, "text", fld.value, "SOURCE"), fld,
                                           str(doc[key]).strip(), provenance_id=pid))

        for code, raw in (doc.get("attributes") or {}).items():
            values = [v for v in _as_list(raw) if sch.is_filled(v)]
            spec = sch.spec(code)
            if spec is not None and not spec.multi_valued:
                values = values[:1]
            if values and spec is None:        # undeclared attribute: TEXT, CONTESTED
                sch.attributes.append(AttributeSpec(code))
                sch.register(self.repo.dictionary)
            for seq, v in enumerate(OrderedDict.fromkeys(str(v).strip() for v in values)):
                item.set_source_value(new_id(iid, "av", code, seq), sch.attribute_id(code),
                                      sch.value(code, v), sequence=seq, provenance_id=pid)

        path = parse_path(doc.get("category"))
        if path:
            item.classifications.append(ClassificationAssignment(
                new_id(iid, "class", sch.taxonomy_id, "SOURCE"), sch.taxonomy_id,
                section_code(" ".join(path)), path, provenance_id=pid))

        seen = set()
        for m in doc.get("media") or ():
            url = (m.get("url") or "").strip()
            if not url or norm_url(url) in seen:
                continue
            seen.add(norm_url(url))
            item.media.append(MediaAsset(new_id(iid, "media", norm_url(url)), url,
                                         str(m.get("role") or "ADDITIONAL").upper(),
                                         len(item.media), provenance_id=pid))

        offer = doc.get("offer")
        if offer:
            price, cur = parse_money(offer.get("price"))
            sale, _ = parse_money(offer.get("sale_price"))
            qty = offer.get("quantity")
            qty = int(qty) if qty not in (None, "") else None
            item.offerings.append(Offering(
                new_id(iid, "offering"), iid, seller_sku=offer.get("seller_sku"), price=price,
                price_currency=offer.get("currency") or cur, discount_price=sale, quantity=qty,
                availability=offer.get("availability") or (
                    None if qty is None else ("InStock" if qty > 0 else "OutOfStock")),
                origin=Origin.DEFAULTED, provenance_id=pid))
        return item

    # ================================================================== ENRICHED
    def apply_enrichments(self, docs: Iterable[dict], *,
                          review_state: ReviewState = ReviewState.PROPOSED,
                          snapshot_before: bool = True,
                          batch_label: str = "enrichment") -> Dict[str, int]:
        """Apply enrichment documents to existing items as ENRICHED rows.

        One ``EnrichmentActivity`` per (batch, model). Returns counters:
        ``applied``, ``no_item`` (unknown key), ``already_applied``.
        """
        d = self.repo.dictionary
        stats = {"applied": 0, "no_item": 0, "already_applied": 0}
        for doc in docs:
            item = self.repo.find_by_external_key(doc.get("key") or "")
            if item is None:
                stats["no_item"] += 1
                continue
            model = doc.get("model") or "unknown-model"
            aid = doc.get("activity_id") or new_id("activity", item.header.tenant_id,
                                                    batch_label, model)
            act = self.repo.get_activity(aid)
            if act is None:
                act = EnrichmentActivity(aid, item.header.tenant_id,
                                         ActivityKind.LLM_ENRICHMENT, agent=model)
                self.repo.put_activity(act)
            if aid in item.activity_ids():
                stats["already_applied"] += 1
                continue
            if snapshot_before:
                pre = take_snapshot(item, d, SOURCE_ONLY, SnapshotPhase.PRE)
                if self.repo.get_snapshot(pre.snapshot_id) is None:
                    self.repo.put_snapshot(pre)
                act.input_snapshot_ids[item.item_id] = pre.snapshot_id
            at = doc.get("enriched_at")
            if at and (act.started_at is None or at < act.started_at):
                act.started_at = at
            if at and (act.completed_at is None or at > act.completed_at):
                act.completed_at = at
            prov = Provenance(new_id("prov", item.item_id, aid), Origin.ENRICHED, aid,
                              agent=model, at=at, derived_from=(item.header.ingestion_id or "",))
            self.repo.put_provenance(prov)
            self._enrich(item, doc, aid, prov.provenance_id, review_state)
            act.item_ids.add(item.item_id)
            stats["applied"] += 1
        return stats

    def _enrich(self, item: CatalogItem, doc: dict, aid: str, pid: str,
                rs: ReviewState) -> None:
        sch, iid = self.schema, item.item_id
        kw = dict(activity_id=aid, provenance_id=pid, review_state=rs)

        for code, raw in (doc.get("attributes") or {}).items():
            values = [v for v in _as_list(raw) if sch.is_filled(v)]
            spec = sch.spec(code)
            if spec is not None and not spec.multi_valued:
                values = values[:1]
            if values and spec is None:        # undeclared attribute: TEXT, CONTESTED
                sch.attributes.append(AttributeSpec(code))
                sch.register(self.repo.dictionary)
            for seq, v in enumerate(values):
                item.propose_value(new_id(iid, "av", code, seq, aid), sch.attribute_id(code),
                                   sch.value(code, v), sequence=seq, **kw)

        for fld, key in ((TextField.NAME, "name"), (TextField.LONG_DESCRIPTION, "description")):
            val = doc.get(key)
            if isinstance(val, str) and val.strip() and not (
                    fld is TextField.NAME and val.strip() == _source_name(item)):
                item.texts.append(ItemText(new_id(iid, "text", fld.value, aid), fld,
                                           val.strip(), Layer.ENRICHED, **kw))

        path = parse_path(doc.get("category"))
        if path:
            item.classifications.append(ClassificationAssignment(
                new_id(iid, "class", sch.taxonomy_id, aid), sch.taxonomy_id,
                section_code(" ".join(path)), path, Layer.ENRICHED, ClassificationSource.ML,
                **kw))

        self._alt_texts(item, doc.get("alt_texts") or (), kw)

        seq = len(item.content_blocks)
        for sec in doc.get("sections") or ():
            heading = (sec.get("heading") or "").strip()
            if not heading:
                continue
            facts = _facts(sec)
            if not facts:
                continue
            code = sec.get("code") or section_code(heading)
            self.repo.dictionary.add_section_type(ContentSectionType(code, heading))
            item.content_blocks.append(ContentBlock(
                new_id(iid, "block", code, aid), code, heading, facts, Layer.ENRICHED,
                sequence=seq, **kw))
            seq += 1

    def _alt_texts(self, item: CatalogItem, alts: Sequence[dict], kw: dict) -> None:
        iid = item.item_id
        by_url = {norm_url(m.url): m for m in item.media}
        hero = next((m for m in item.media if m.role == "HERO"), None)
        for i, a in enumerate(alts):
            text = (a.get("text") or "").strip()
            if not text:
                continue
            role = str(a.get("role") or "ADDITIONAL").upper()
            url = a.get("image_url")
            media = by_url.get(norm_url(url)) if url else None
            if media is None and url:      # enrichment referenced an image we did not have
                media = MediaAsset(new_id(iid, "media", norm_url(url)), url, role,
                                   len(item.media), Layer.ENRICHED, **kw)
                item.media.append(media)
                by_url[norm_url(url)] = media
            if media is None and role == "HERO" and hero is not None:
                media = hero
            item.media_alt_texts.append(MediaAltText(
                new_id(iid, "alt", a.get("id") or f"{role}-{i}", kw["activity_id"]), text,
                media.media_id if media else None, role_hint=role, **kw))


def _facts(sec: dict) -> Tuple[ContentFact, ...]:
    out: List[ContentFact] = []
    for f in sec.get("facts") or ():
        if isinstance(f, ContentFact):
            out.append(f)
            continue
        extras = f.get("extras") or {}
        extras = tuple(extras.items()) if isinstance(extras, dict) else tuple(map(tuple, extras))
        out.append(ContentFact(str(f.get("key", "_text")), str(f.get("value", "")), extras))
    text = sec.get("text")
    if isinstance(text, str):
        out.extend(ContentFact("_text", ln.strip()) for ln in text.splitlines() if ln.strip())
    return tuple(out)


def load_documents(repo: CatalogRepository, schema: CatalogSchema, items: Iterable[dict],
                   enrichments: Iterable[dict] = (), *,
                   review_state: ReviewState = ReviewState.PROPOSED,
                   batch_label: str = "enrichment") -> dict:
    """Convenience: load item documents then apply enrichment documents."""
    loader = DocumentLoader(repo, schema)
    ids = loader.load_items(items)
    stats = loader.apply_enrichments(enrichments, review_state=review_state,
                                     batch_label=batch_label)
    return {"items": len(ids), "item_ids": ids, **stats}
