"""The feed fixtures under ``tests/data/feeds/``, one property per test.

``test_eligibility.py`` pins the gate's rules. This module pins the *fixtures*
themselves against the table in ``tests/data/feeds/README``-style terms:

==================  ========  ===================================================
Fixture             Products  Purpose
==================  ========  ===================================================
valid/feed.xml      3         All eligible; catches false positives
invalid/feed.xml    18        All ineligible, exactly one rule each, id names it
mixed/feed.xml      48        6 ineligible (12.5 %) across six distinct rules;
                              the demo and benchmark baseline
mixed/feed.tsv      10        The first ten rows of mixed/feed.xml in delimited
                              form, over a narrower column set (TSV reader)
edge/feed.xml       5         All eligible; GTIN-8, GTIN-12, GTIN-14 packaging
                              indicator, separators inside identifiers, non-Latin
require-gtin/       1         Eligible by default, ineligible when a GTIN is
  feed.xml                    required; isolates the one conditional rule
==================  ========  ===================================================

Between them the fixtures cover every reason code the gate can emit; a test
below pins that, so a new rule cannot ship without a feed fixture.

It also carries the fixtures through Stage 1: only eligible products reach the
scoring engine, and they score under the current metric keys.
"""
from __future__ import annotations

import json
import os
import re

import pytest

from commerce_scoring import ScoringService
from commerce_scoring.channels.cli import main as cli_main
from commerce_scoring.eligibility import evaluate, evaluate_all, read

FEEDS = os.path.join(os.path.dirname(__file__), "data", "feeds")


def path(name: str, fname: str = "feed.xml") -> str:
    return os.path.join(FEEDS, name, fname)


def gate(name: str, fname: str = "feed.xml", **kw) -> dict:
    return evaluate_all(read(path(name, fname)), **kw)


def failing(summary: dict) -> dict:
    """id -> sorted reason codes, for ineligible products only."""
    return {p["id"]: sorted(f["code"] for f in p["findings"])
            for p in summary["products"] if not p["eligible"]}


# --------------------------------------------------------------------------
# The table itself
# --------------------------------------------------------------------------

@pytest.mark.parametrize("name,fname,total,ineligible", [
    ("valid", "feed.xml", 3, 0),
    ("invalid", "feed.xml", 18, 18),
    ("mixed", "feed.xml", 48, 6),
    ("mixed", "feed.tsv", 10, 1),
    ("edge", "feed.xml", 5, 0),
    ("require-gtin", "feed.xml", 1, 0),
])
def test_fixture_counts(name, fname, total, ineligible):
    s = gate(name, fname)
    assert (s["total"], s["ineligible"], s["eligible"]) == (total, ineligible, total - ineligible)


@pytest.mark.parametrize("name,fname", [("valid", "feed.xml"), ("invalid", "feed.xml"),
                                        ("mixed", "feed.xml"), ("mixed", "feed.tsv"),
                                        ("edge", "feed.xml"), ("require-gtin", "feed.xml")])
def test_product_ids_are_unique(name, fname):
    ids = [p["id"] for p in read(path(name, fname))]
    assert len(ids) == len(set(ids)) and all(ids)


# --------------------------------------------------------------------------
# valid — no false positives
# --------------------------------------------------------------------------

def test_valid_has_no_findings_of_any_severity():
    """Not only eligible: not even an informative warning may fire."""
    assert all(p["findings"] == [] for p in gate("valid")["products"])


def test_valid_stays_clean_when_gtin_is_required():
    assert gate("valid", require_gtin=True)["ineligible"] == 0


# --------------------------------------------------------------------------
# invalid — one rule per product, and the id names it
# --------------------------------------------------------------------------

INVALID_ID_TO_CODE = {
    "FAIL-MISSING-IMAGE": "REQUIRED_ATTRIBUTE_MISSING",
    "FAIL-CHECK-DIGIT": "GTIN_CHECK_DIGIT",
    "FAIL-PREFIX-02": "GTIN_RESTRICTED_PREFIX",
    "FAIL-PREFIX-2": "GTIN_RESTRICTED_PREFIX",
    "FAIL-PREFIX-99": "GTIN_COUPON_PREFIX",
    "FAIL-AVAILABILITY": "AVAILABILITY_INVALID",
    "FAIL-PRICE-CURRENCY": "PRICE_NO_CURRENCY",
    "FAIL-RELATIVE-URL": "URL_NOT_ABSOLUTE",
    "FAIL-TITLE-TOO-LONG": "TITLE_TOO_LONG",
    "FAIL-DESCRIPTION-TOO-LONG": "DESCRIPTION_TOO_LONG",
    "FAIL-GTIN-LENGTH": "GTIN_BAD_LENGTH",
    "FAIL-GTIN-NOT-NUMERIC": "GTIN_NOT_NUMERIC",
    "FAIL-PRICE-UNPARSEABLE": "PRICE_UNPARSEABLE",
    "FAIL-PRICE-ZERO": "PRICE_NOT_POSITIVE",
    "FAIL-PRICE-CURRENCY-CODE": "PRICE_CURRENCY_INVALID",
    "FAIL-PREFIX-04": "GTIN_RESTRICTED_PREFIX",
    "FAIL-PREFIX-05": "GTIN_COUPON_PREFIX",
    "FAIL-PREFIX-98": "GTIN_COUPON_PREFIX",
}

# The one rule that cannot be isolated in invalid/feed.xml, because the product
# it applies to is eligible until a GTIN is demanded.
CONDITIONAL_ID_TO_CODE = {"FAIL-GTIN-MISSING": "GTIN_MISSING"}

# Every reason code the gate can emit. Adding a rule means adding it here and
# adding a fixture that isolates it; test_every_rule_code_has_a_fixture fails
# otherwise. This is the guard that keeps docs/eligibility.md honest.
ALL_RULE_CODES = frozenset({
    "REQUIRED_ATTRIBUTE_MISSING", "AVAILABILITY_INVALID", "URL_NOT_ABSOLUTE",
    "TITLE_TOO_LONG", "DESCRIPTION_TOO_LONG",
    "PRICE_NO_CURRENCY", "PRICE_UNPARSEABLE", "PRICE_NOT_POSITIVE",
    "PRICE_CURRENCY_INVALID",
    "GTIN_MISSING", "GTIN_NOT_NUMERIC", "GTIN_BAD_LENGTH", "GTIN_CHECK_DIGIT",
    "GTIN_RESTRICTED_PREFIX", "GTIN_COUPON_PREFIX",
})


def test_every_rule_code_has_a_fixture():
    """docs/eligibility.md 3.5: one passing and one failing fixture per rule."""
    covered = set()
    for summary in (gate("invalid"), gate("require-gtin", require_gtin=True)):
        covered |= {f["code"] for p in summary["products"] for f in p["findings"]}
    assert covered == ALL_RULE_CODES


def test_conditional_rule_fires_only_when_a_gtin_is_required():
    assert gate("require-gtin")["ineligible"] == 0
    assert failing(gate("require-gtin", require_gtin=True)) == {
        k: [v] for k, v in CONDITIONAL_ID_TO_CODE.items()
    }


def test_invalid_each_id_isolates_the_rule_it_names():
    assert failing(gate("invalid")) == {k: [v] for k, v in INVALID_ID_TO_CODE.items()}


def test_invalid_ids_follow_the_naming_convention():
    assert all(re.fullmatch(r"FAIL-[A-Z0-9-]+", p["id"]) for p in read(path("invalid")))


@pytest.mark.parametrize("pid", sorted(INVALID_ID_TO_CODE))
def test_invalid_product_fails_alone(pid):
    """Per product, so a regression names the product, not just the feed."""
    prod = next(p for p in read(path("invalid")) if p["id"] == pid)
    result = evaluate(prod)
    assert not result["eligible"]
    assert [f["code"] for f in result["findings"]] == [INVALID_ID_TO_CODE[pid]]


# --------------------------------------------------------------------------
# mixed — the benchmark baseline
# --------------------------------------------------------------------------

MIXED_INELIGIBLE = {
    "SKU-0005": ["REQUIRED_ATTRIBUTE_MISSING"],
    "SKU-0012": ["GTIN_CHECK_DIGIT"],
    "SKU-0020": ["PRICE_NO_CURRENCY"],
    "SKU-0027": ["AVAILABILITY_INVALID"],
    "SKU-0034": ["URL_NOT_ABSOLUTE"],
    "SKU-0042": ["GTIN_RESTRICTED_PREFIX"],
}


def test_mixed_baseline_is_pinned_product_by_product():
    s = gate("mixed")
    assert failing(s) == MIXED_INELIGIBLE
    assert s["ineligible"] / s["total"] == pytest.approx(0.125)
    assert s["eligible_share"] == pytest.approx(0.875)


def test_mixed_six_rules_each_fire_once():
    s = gate("mixed")
    assert s["findings_by_code"] == {codes[0]: 1 for codes in MIXED_INELIGIBLE.values()}


def test_mixed_cli_reports_the_baseline(capsys):
    assert cli_main(["gate", path("mixed"), "--format", "json"]) == 4
    data = json.loads(capsys.readouterr().out)
    assert (data["total"], data["ineligible"], data["ineligible_pct"]) == (48, 6, 12.5)


# --------------------------------------------------------------------------
# mixed TSV — same catalog, delimited
# --------------------------------------------------------------------------

# The TSV is the first ten rows of the XML catalog, over a narrower column set
# (no brand / condition; both are optional for the gate, so their absence is
# itself coverage). Within those columns the two files agree cell for cell, so
# the gate must reach the same verdict on both. Any divergence is a fixture
# bug: keep this set empty.
TSV_COLUMNS = ["id", "title", "description", "link", "image_link",
               "availability", "price", "gtin"]
TSV_DIVERGENCE: set = set()


def _norm(v):
    return (v or "").strip()


def test_tsv_rows_are_the_xml_catalog():
    xml = {p["id"]: p for p in read(path("mixed"))}
    tsv = read(path("mixed", "feed.tsv"))
    assert [p["id"] for p in tsv] == [f"SKU-{i:04d}" for i in range(1, 11)]
    with open(path("mixed", "feed.tsv"), encoding="utf-8") as f:
        assert f.readline().rstrip("\r\n").split("\t") == TSV_COLUMNS
    diverging = set()
    for row in tsv:
        ref = xml[row["id"]]
        for k in TSV_COLUMNS:
            if _norm(row.get(k)) != _norm(ref.get(k)):
                diverging.add((row["id"], k))
    assert diverging == TSV_DIVERGENCE


def test_tsv_gate_agrees_with_xml_row_for_row():
    xml = {p["id"]: p for p in gate("mixed")["products"]}
    tsv = gate("mixed", "feed.tsv")
    assert failing(tsv) == {"SKU-0005": ["REQUIRED_ATTRIBUTE_MISSING"]}
    divergent_ids = {pid for pid, _ in TSV_DIVERGENCE}
    for p in tsv["products"]:
        if p["id"] not in divergent_ids:
            assert p["eligible"] == xml[p["id"]]["eligible"], p["id"]


# --------------------------------------------------------------------------
# edge — awkward but valid
# --------------------------------------------------------------------------

def _digits(gtin: str) -> str:
    return re.sub(r"[\s-]", "", gtin or "")


def test_edge_covers_every_gtin_form():
    prods = {p["id"]: p for p in read(path("edge"))}
    lengths = {pid: len(_digits(p.get("gtin"))) for pid, p in prods.items()}
    assert lengths["EDGE-GTIN8"] == 8
    assert lengths["EDGE-GTIN12"] == 12
    assert lengths["EDGE-GTIN14"] == 14
    assert re.search(r"[\s-]", prods["EDGE-SEPARATORS"]["gtin"])
    assert any(ord(ch) > 127 for v in prods["EDGE-UNICODE"].values() for ch in (v or ""))


def test_edge_passes_even_with_gtin_required():
    s = gate("edge", require_gtin=True)
    assert s["ineligible"] == 0 and all(p["findings"] == [] for p in s["products"])


# --------------------------------------------------------------------------
# Stage 0 -> Stage 1: only eligible products are scored, under the new keys
# --------------------------------------------------------------------------

def _to_item_document(p: dict) -> dict:
    amount, _, currency = (p.get("price") or "").partition(" ")
    doc = {"key": p["link"], "external_id": p["id"], "name": p["title"],
           "description": p["description"], "category": ["Catalog"],
           "media": [{"url": p["image_link"], "role": "HERO"}],
           "offer": {"price": amount, "currency": currency}}
    if p.get("brand"):
        doc["brand"] = p["brand"]
    return doc


def test_gate_then_score_mixed_feed():
    products = read(path("mixed"))
    summary = evaluate_all(products)
    eligible_ids = {p["id"] for p in summary["products"] if p["eligible"]}
    eligible = [p for p in products if p["id"] in eligible_ids]
    assert len(eligible) == 42

    report = ScoringService().score_documents({
        "items": [_to_item_document(p) for p in eligible],
        "request": {"metrics": ["rvi", "qai", "pcc", "evg"], "phases": ["PRE"]},
    })
    assert set(report["summary"]) == {"rvi", "qai", "pcc", "evg"}
    for key in ("rvi", "qai", "pcc", "evg"):
        assert report["summary"][key]["n"] == 42, key
    scored_keys = {row["subject_id"] for rows in report["scores"].values() for row in rows}
    assert len(scored_keys) == 42
