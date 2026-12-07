"""Hand-built catalog items for the tests (synthetic data only)."""
from decimal import Decimal

from commerce_scoring.model import (
    AttributeDictionary,
    BusinessAttribute,
    CatalogItem,
    CatalogItemHeader,
    ClassificationAssignment,
    ClassificationSource,
    ContentBlock,
    ContentFact,
    DataType,
    InMemoryCatalogRepository,
    ItemText,
    Layer,
    MediaAltText,
    MediaAsset,
    Offering,
    Origin,
    Ownership,
    ReviewState,
    TextField,
    TextValue,
)

TAX = "site"


def dictionary() -> AttributeDictionary:
    d = AttributeDictionary()
    d.add(BusinessAttribute("a-color", "color", DataType.TEXT, ownership=Ownership.CUSTOMER_OWNED))
    d.add(BusinessAttribute("a-material", "material", DataType.TEXT, ownership=Ownership.CONTESTED))
    d.add(BusinessAttribute("a-size", "size", DataType.TEXT, ownership=Ownership.CUSTOMER_OWNED,
                                      max_cardinality=None))
    return d


def make_item(n: int = 1, *, enriched: bool = True, activity: str = "run-1",
              state: ReviewState = ReviewState.PROPOSED, category=("Women", "Bags", "Totes"),
              name: str = "Everyday Tote") -> CatalogItem:
    iid = f"item-{n}"
    it = CatalogItem(CatalogItemHeader(iid, "t1", external_key=f"https://x/{iid}.html",
                                                 brand="ACME"))
    it.texts.append(ItemText(f"{iid}-name", TextField.NAME, f"{name} {n}"))
    it.set_source_value(f"{iid}-c", "a-color", TextValue("Black"))
    it.set_source_value(f"{iid}-s0", "a-size", TextValue("S"), sequence=0)
    it.set_source_value(f"{iid}-s1", "a-size", TextValue("M"), sequence=1)
    it.classifications.append(ClassificationAssignment(f"{iid}-cl", TAX, "bags", ("Women", "Bags")))
    it.media.append(MediaAsset(f"{iid}-m0", f"https://img/{iid}_a0", "HERO"))
    it.offerings.append(Offering(f"{iid}-o", iid, price=Decimal("295.00"), price_currency="USD",
                                           quantity=3, origin=Origin.CUSTOMER))
    if enriched:
        kw = dict(activity_id=activity, review_state=state)
        it.propose_value(f"{iid}-c-e", "a-color", TextValue("Jet Black"), **kw)
        it.propose_value(f"{iid}-m-e", "a-material", TextValue("Polished pebble leather"), **kw)
        it.classifications.append(ClassificationAssignment(
            f"{iid}-cl-e", TAX, "totes", tuple(category), Layer.ENRICHED,
            ClassificationSource.ML, confidence=0.93, **kw))
        it.media_alt_texts.append(MediaAltText(f"{iid}-alt", "Black pebble leather tote, front view",
                                                         f"{iid}-m0", "HERO", **kw))
        it.content_blocks.append(ContentBlock(
            f"{iid}-b1", "material_construction", "MATERIAL & CONSTRUCTION",
            (ContentFact("leather", f"Full-grain pebble leather with suede lining {n}"),
             ContentFact("hardware", "Polished brass turnlock")), **kw))
        it.content_blocks.append(ContentBlock(
            f"{iid}-b2", "faq_conversational_q_a", "FAQ & CONVERSATIONAL Q&A",
            (ContentFact("faq_laptop", f"Fits a 13 inch laptop and daily essentials {n}"),), **kw))
    return it


def make_repo(n_items: int = 3, **kw) -> InMemoryCatalogRepository:
    repo = InMemoryCatalogRepository(dictionary())
    for i in range(1, n_items + 1):
        repo.put_item(make_item(i, **kw))
    return repo
