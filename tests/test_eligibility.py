"""Stage 0 — the eligibility gate.

The fixtures under ``tests/data/feeds/`` are the contract. A change that alters
any assertion here is a rule change by definition, and needs a CHANGELOG entry
and a version bump per ``docs/conformance.md``.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from commerce_scoring.channels.cli import main as cli_main
from commerce_scoring.eligibility import (
    ALLOWED_AVAILABILITY,
    REQUIRED_ATTRIBUTES,
    compute_check_digit,
    evaluate,
    evaluate_all,
    read,
    validate,
)

FEEDS = os.path.join(os.path.dirname(__file__), "data", "feeds")


def feed(name: str, ext: str = "feed.xml") -> str:
    return os.path.join(FEEDS, name, ext)


def codes(gtin: str):
    return [f.code for f in validate(gtin)]


# --------------------------------------------------------------------------
# GTIN arithmetic
# --------------------------------------------------------------------------

def test_known_gs1_worked_example():
    assert compute_check_digit("400638133393") == 1


@pytest.mark.parametrize("body", ["400638133393", "03600029145", "506012345678"])
def test_computed_check_digit_round_trips(body):
    assert validate(body + str(compute_check_digit(body))) == []


def test_check_digit_rejects_non_digits():
    with pytest.raises(ValueError):
        compute_check_digit("40063813339X")


@pytest.mark.parametrize("gtin,expected", [
    ("", ["GTIN_MISSING"]),
    ("40063813339X1", ["GTIN_NOT_NUMERIC"]),
    ("07612345673", ["GTIN_BAD_LENGTH"]),
    ("4006381333932", ["GTIN_CHECK_DIGIT"]),
])
def test_malformed_gtins(gtin, expected):
    assert codes(gtin) == expected


@pytest.mark.parametrize("gtin", ["0212345678909", "0412345678903", "2012345678903"])
def test_restricted_prefixes_isolated(gtin):
    """Each has a valid check digit, so only the prefix rule may fire."""
    assert codes(gtin) == ["GTIN_RESTRICTED_PREFIX"]


@pytest.mark.parametrize("gtin", ["0512345678900", "9912345678909"])
def test_coupon_prefixes_isolated(gtin):
    assert codes(gtin) == ["GTIN_COUPON_PREFIX"]


def test_separators_are_stripped():
    assert codes("4-006 381 333931") == []


# --------------------------------------------------------------------------
# Product rules
# --------------------------------------------------------------------------

def product(**overrides):
    base = {
        "id": "SKU-1",
        "title": "A Product",
        "description": "A description of the product.",
        "link": "https://example.com/p/1",
        "image_link": "https://cdn.example.com/1.jpg",
        "availability": "in_stock",
        "price": "999.00 INR",
        "gtin": "4006381333931",
    }
    base.update(overrides)
    return base


def pcodes(prod):
    return [f["code"] for f in evaluate(prod)["findings"]]


def test_clean_product_passes():
    result = evaluate(product())
    assert result["eligible"] and result["findings"] == []


@pytest.mark.parametrize("attribute", REQUIRED_ATTRIBUTES)
def test_every_required_attribute_is_required(attribute):
    assert "REQUIRED_ATTRIBUTE_MISSING" in pcodes(product(**{attribute: ""}))


@pytest.mark.parametrize("value", ALLOWED_AVAILABILITY)
def test_allowed_availability_values_pass(value):
    assert pcodes(product(availability=value)) == []


def test_unknown_availability_fails():
    assert pcodes(product(availability="available")) == ["AVAILABILITY_INVALID"]


def test_price_needs_a_currency():
    assert pcodes(product(price="999.00")) == ["PRICE_NO_CURRENCY"]


def test_price_must_be_positive():
    assert "PRICE_NOT_POSITIVE" in pcodes(product(price="0.00 INR"))


def test_relative_url_rejected():
    assert pcodes(product(link="/p/1")) == ["URL_NOT_ABSOLUTE"]


def test_gtin_is_conditional_not_universal():
    assert pcodes(product(gtin="")) == []
    result = evaluate(product(gtin=""), require_gtin=True)
    assert [f["code"] for f in result["findings"]] == ["GTIN_MISSING"]


# --------------------------------------------------------------------------
# Fixtures — the contract
# --------------------------------------------------------------------------

def test_valid_fixture_fully_passes():
    summary = evaluate_all(read(feed("valid")))
    assert (summary["total"], summary["ineligible"]) == (3, 0)


def test_edge_fixture_fully_passes():
    """GTIN-8/12/14, separators inside identifiers, non-Latin text."""
    summary = evaluate_all(read(feed("edge")))
    assert summary["ineligible"] == 0, summary["findings_by_code"]


def test_invalid_fixture_isolates_exactly_one_rule_per_product():
    summary = evaluate_all(read(feed("invalid")))
    assert summary["ineligible"] == summary["total"]
    for prod in summary["products"]:
        assert len(prod["findings"]) == 1, (
            f"{prod['id']} should fail exactly one rule, got "
            f"{[f['code'] for f in prod['findings']]}"
        )


def test_mixed_fixture_shape_is_pinned():
    """The demo and benchmark baseline. Drift here is a rule change."""
    summary = evaluate_all(read(feed("mixed")))
    assert (summary["total"], summary["ineligible"]) == (48, 6)
    assert len(summary["findings_by_code"]) == 6
    assert set(summary["findings_by_code"].values()) == {1}


def test_plain_rss_spelling_is_read():
    """Merchant Center accepts <title> as well as <g:title>; so must the reader."""
    third = next(p for p in read(feed("valid")) if p["id"] == "SKU-0003")
    assert third["title"] and third["link"].startswith("https://")


def test_delimited_input_is_read():
    """The TSV carries no brand / condition column, so this also proves the
    reader tolerates a narrower column set than the XML feed."""
    summary = evaluate_all(read(feed("mixed", "feed.tsv")))
    assert summary["total"] == 10
    assert summary["findings_by_code"] == {"REQUIRED_ATTRIBUTE_MISSING": 1}


# --------------------------------------------------------------------------
# CLI contract — exit codes are the whole integration surface
# --------------------------------------------------------------------------

def test_cli_passes_on_clean_feed(capsys):
    assert cli_main(["gate", feed("valid"), "--quiet"]) == 0


def test_cli_returns_4_not_1_on_gate_failure(capsys):
    """4 means 'gate failed'. 1 is reserved for an unexpected error."""
    assert cli_main(["gate", feed("mixed"), "--quiet"]) == 4


def test_cli_missing_feed_is_invalid_input(capsys):
    assert cli_main(["gate", feed("valid", "nope.xml"), "--quiet"]) == 2


@pytest.mark.parametrize("threshold,expected", [("20", 0), ("12.5", 0), ("5", 4), ("0", 4)])
def test_cli_threshold(threshold, expected, capsys):
    """Mixed is 12.5% ineligible. The comparison is strictly greater-than,
    and a falsy 0 must mean 'tolerate nothing', not 'no threshold given'."""
    assert cli_main(["gate", feed("mixed"), "--fail-under", threshold, "--quiet"]) == expected


def test_cli_json_shape(capsys):
    cli_main(["gate", feed("mixed"), "--format", "json", "--fail-under", "20"])
    data = json.loads(capsys.readouterr().out)
    assert data["total"] == 48 and data["ineligible"] == 6
    assert data["ineligible_pct"] == 12.5
    assert data["threshold_pct"] == 20 and data["passed"] is True


# --------------------------------------------------------------------------
# The dependency promise
# --------------------------------------------------------------------------

def test_gate_does_not_import_numpy_or_scipy():
    """The gate must run with no scientific stack installed.

    An unmetered, no-install check is the whole distribution argument; if the
    gate ever starts pulling numpy at import time, that argument is gone. Run
    in a subprocess because the rest of the suite has already imported both.
    """
    src = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    code = (
        "import sys;"
        "from commerce_scoring.channels.cli import main;"
        f"main(['gate', {feed('edge')!r}, '--quiet']);"
        "sys.exit(1 if ('numpy' in sys.modules or 'scipy' in sys.modules) else 0)"
    )
    env = dict(os.environ, PYTHONPATH=os.path.join(src, "src"))
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, env=env)
    assert done.returncode == 0, (
        "the gate pulled numpy or scipy at import time\n" + done.stderr.decode()
    )
