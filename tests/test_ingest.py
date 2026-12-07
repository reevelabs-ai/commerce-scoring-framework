"""Generic, config-driven ingestion: schema, tabular mapping, markdown, documents."""
import csv
import os

import pytest

from commerce_scoring import (
    CANDIDATE,
    EFFECTIVE,
    SOURCE_ONLY,
    CatalogSchema,
    DocumentLoader,
    IngestProfile,
    InMemoryCatalogRepository,
    MarkdownMapping,
    ReviewState,
    TabularMapping,
    load_catalog_files,
    resolve_view,
)
from commerce_scoring.ingest.markdown import parse_enriched_markdown
from commerce_scoring.model import BooleanValue, EnumValue, NumberValue, TextValue

DATA = os.path.join(os.path.dirname(__file__), "data")
MD = os.path.join(DATA, "enriched_example.md")

SCHEMA = {"tenant_id": "acme", "taxonomy_id": "site",
          "attributes": {"color": {"ownership": "CUSTOMER_OWNED"},
                         "size": {"multi_valued": True},
                         "material": "TEXT",
                         "gender": {"data_type": "ENUM"},
                         "on_sale": {"data_type": "BOOLEAN"},
                         "pieces": {"data_type": "NUMBER"}}}

TABULAR = {"key": "url", "external_id": "id", "name": "title", "brand": "brand",
           "category": {"column": "crumbs", "separator": ">"},
           "attributes": {"color": "color", "size": {"column": "size", "per_row": True}},
           "identifiers": {"SKU": {"column": "sku", "per_row": True}},
           "media": [{"column": "image", "role": "HERO"},
                     {"column": "more", "role": "ADDITIONAL", "split": "urls"}],
           "offer": {"price": "price", "quantity": {"column": "qty", "aggregate": "sum"}},
           "varies_by": ["size"]}

ROWS = [
    {"url": "https://shop.example/p/tote-1", "id": "1", "title": "Everyday Tote",
     "brand": "ACME", "crumbs": "Women > Bags", "color": "Black", "size": "S", "sku": "T1-S",
     "image": "https://img.example/tote-1/hero.jpg",
     "more": "https://img.example/a.jpg?x=1,2,https://img.example/b.jpg",
     "price": "95.00 USD", "qty": "2"},
    {"url": "https://shop.example/p/tote-1", "id": "1", "title": "Everyday Tote",
     "brand": "ACME", "crumbs": "Women > Bags", "color": "Black", "size": "M", "sku": "T1-M",
     "image": "", "more": "", "price": "95.00 USD", "qty": "3"},
    {"url": "https://shop.example/p/mug-2", "id": "2", "title": "Ceramic Mug", "brand": "N/A",
     "crumbs": "Home > Kitchen", "color": "White", "size": "", "sku": "M2", "image": "",
     "more": "", "price": "12", "qty": "0"},
]


def test_schema_typed_values_and_nulls():
    s = CatalogSchema.from_dict(SCHEMA)
    assert s.value("on_sale", "TRUE") == BooleanValue(True)
    assert s.value("gender", "Female") == EnumValue(("female",), "gender")
    assert s.value("pieces", "3") == NumberValue(3)
    assert s.value("pieces", "three") == TextValue("three")       # falls back, never raises
    assert not s.is_filled("N/A") and s.is_filled("x")
    assert CatalogSchema.from_dict(s.to_dict()).to_dict() == s.to_dict()


def test_tabular_groups_rows_into_items():
    docs = TabularMapping.from_dict(TABULAR).documents(ROWS)
    assert [d["key"] for d in docs] == ["https://shop.example/p/tote-1",
                                        "https://shop.example/p/mug-2"]
    tote = docs[0]
    assert tote["attributes"]["size"] == ["S", "M"]
    assert tote["identifiers"]["SKU"] == ["T1-S", "T1-M"]
    assert tote["offer"]["quantity"] == "5"
    assert tote["category"] == ["Women", "Bags"] and tote["varies_by"] == ["size"]
    assert [m["url"] for m in tote["media"]][1:] == ["https://img.example/a.jpg?x=1,2",
                                                    "https://img.example/b.jpg"]
    assert "varies_by" not in docs[1]
    assert len(TabularMapping.from_dict(TABULAR).documents(ROWS, limit=1)) == 1


def test_tabular_requires_key():
    with pytest.raises(ValueError):
        TabularMapping.from_dict({"name": "title"})


def test_markdown_parser():
    with open(MD) as f:
        fm, sections = parse_enriched_markdown(f.read())
    assert fm["tags"] == ["commute", "leather"] and fm["url"].endswith("tote-1")
    mat = sections["Material & Construction"]
    assert mat[0].key == "Leather" and mat[0].extras == (("grade", "A"),)
    dims = sections["Dimensions"]
    assert [f.key for f in dims] == ["Width", "Height"]            # header row skipped
    assert sections["Story"][0].key == "_text"


def test_markdown_mapping_document():
    doc = MarkdownMapping(attribute_fields=("material",)).read(MD)
    assert doc["key"] == "https://shop.example/p/tote-1" and doc["model"] == "example-llm-v1"
    assert doc["category"] == ["Women", "Bags", "Totes"]
    assert doc["attributes"] == {"material": "Pebble leather"}
    assert [a["role"] for a in doc["alt_texts"]] == ["HERO"]      # audit score ignored
    assert [s["code"] for s in doc["sections"]] == ["material_construction", "dimensions",
                                                    "story"]
    skip = MarkdownMapping(skip_sections=("story",)).read(MD)
    assert "story" not in [s["code"] for s in skip["sections"]]


def _loaded(review=None):
    repo = InMemoryCatalogRepository()
    loader = DocumentLoader(repo, CatalogSchema.from_dict(SCHEMA))
    loader.load_items(TabularMapping.from_dict(TABULAR).documents(ROWS))
    stats = loader.apply_enrichments([MarkdownMapping(attribute_fields=("material",)).read(MD)])
    if review:
        for it in repo.items():
            it.review(review)
    return repo, stats


def test_documents_build_layered_items():
    repo, stats = _loaded()
    assert stats == {"applied": 1, "no_item": 0, "already_applied": 0}
    tote = repo.find_by_external_key("https://shop.example/p/tote-1")
    src = resolve_view(tote, repo.dictionary, SOURCE_ONLY)
    assert src.attribute_text("size") == "S, M" and src.text("NAME") == "Everyday Tote"
    assert src.layer_counts()["ENRICHED"] == 0
    cand = resolve_view(tote, repo.dictionary, CANDIDATE)
    assert cand.attribute_text("material") == "Pebble leather"
    assert cand.category_path == ("Women", "Bags", "Totes")
    hero = [m for m in cand.media if m.role == "HERO"][0]
    assert hero.alt_text == "Black tote, front view"      # bound via normalised URL
    assert len([m for m in cand.media]) == 3              # no duplicate media created
    assert repo.snapshots_for(tote.item_id)               # PRE frozen before enrichment
    mug = repo.find_by_external_key("https://shop.example/p/mug-2")
    assert mug.header.brand is None                       # "N/A" is a null token
    assert mug.offerings[0].availability == "OutOfStock"


def test_enrichment_is_idempotent_and_reports_unknown_items():
    repo, _ = _loaded()
    loader = DocumentLoader(repo, CatalogSchema.from_dict(SCHEMA))
    again = loader.apply_enrichments([MarkdownMapping().read(MD), {"key": "nope"}])
    assert again == {"applied": 0, "no_item": 1, "already_applied": 1}


def test_undeclared_attributes_are_added_to_the_schema():
    repo = InMemoryCatalogRepository()
    schema = CatalogSchema()
    loader = DocumentLoader(repo, schema)
    loader.load_items([{"key": "k1", "name": "Thing", "attributes": {"finish": "Matte"}}])
    loader.apply_enrichments([{"key": "k1", "attributes": {"care": "Wipe clean"}}],
                             review_state=ReviewState.ACCEPTED)
    assert {a.code for a in schema.attributes} == {"finish", "care"}
    view = resolve_view(repo.find_by_external_key("k1"), repo.dictionary, EFFECTIVE)
    assert view.attribute_text("care") == "Wipe clean"


def test_profile_round_trip_from_files(tmp_path):
    feed = tmp_path / "feed.csv"
    with open(feed, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(ROWS[0]))
        w.writeheader()
        w.writerows(ROWS)
    md_dir = tmp_path / "md"
    md_dir.mkdir()
    (md_dir / "tote.md").write_text(open(MD).read())
    profile = IngestProfile.from_dict({"schema": SCHEMA, "tabular": TABULAR,
                                       "markdown": {"attribute_fields": ["material"]}})
    repo = InMemoryCatalogRepository()
    stats = load_catalog_files(repo, profile, csv_path=str(feed), markdown_dir=str(md_dir),
                               require_enriched=True)
    assert stats["items"] == 1 and stats["applied"] == 1
