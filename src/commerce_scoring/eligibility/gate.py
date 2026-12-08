"""Layer 0 — the binary eligibility gate.

A product either can serve or it cannot. This layer returns pass/fail with
a reason code per product; it never returns a score. That separation is
deliberate: a quality score is compensatory, so a strong component can
mask a disqualifying failure. Eligibility cannot be traded off, so it sits
upstream of any composite.

Rule source: Google Merchant Center product data specification; GS1
General Specifications. See ``rules/ for the declarative form.
"""

from __future__ import annotations

from . import gtin as gtin_rules
from .gtin import Finding

REQUIRED_ATTRIBUTES = (
    "id",
    "title",
    "description",
    "link",
    "image_link",
    "availability",
    "price",
)

ALLOWED_AVAILABILITY = ("in_stock", "out_of_stock", "preorder", "backorder")

MAX_TITLE = 150
MAX_DESCRIPTION = 5000


def _check_required(product: dict[str, str]) -> list[Finding]:
    findings = []
    for attribute in REQUIRED_ATTRIBUTES:
        value = (product.get(attribute) or "").strip()
        if not value:
            findings.append(
                Finding(
                    "REQUIRED_ATTRIBUTE_MISSING",
                    f"required attribute {attribute!r} is absent or empty",
                )
            )
    return findings


def _check_availability(product: dict[str, str]) -> list[Finding]:
    value = (product.get("availability") or "").strip().lower()
    if not value:
        return []
    if value.replace(" ", "_") not in ALLOWED_AVAILABILITY:
        return [
            Finding(
                "AVAILABILITY_INVALID",
                f"availability {value!r} is not one of {ALLOWED_AVAILABILITY}",
            )
        ]
    return []


def _check_price(product: dict[str, str]) -> list[Finding]:
    raw = (product.get("price") or "").strip()
    if not raw:
        return []
    parts = raw.split()
    if len(parts) < 2:
        return [
            Finding(
                "PRICE_NO_CURRENCY",
                f"price {raw!r} has no ISO 4217 currency code",
            )
        ]
    amount, currency = parts[0], parts[-1]
    findings = []
    try:
        if float(amount.replace(",", "")) <= 0:
            findings.append(
                Finding("PRICE_NOT_POSITIVE", f"price amount {amount!r} is not above zero")
            )
    except ValueError:
        findings.append(
            Finding("PRICE_UNPARSEABLE", f"price amount {amount!r} is not a number")
        )
    if len(currency) != 3 or not currency.isalpha():
        findings.append(
            Finding(
                "PRICE_CURRENCY_INVALID",
                f"currency {currency!r} is not a 3-letter ISO 4217 code",
            )
        )
    return findings


def _check_urls(product: dict[str, str]) -> list[Finding]:
    findings = []
    for attribute in ("link", "image_link"):
        value = (product.get(attribute) or "").strip()
        if value and not value.lower().startswith(("http://", "https://")):
            findings.append(
                Finding(
                    "URL_NOT_ABSOLUTE",
                    f"{attribute} {value!r} is not an absolute http(s) URL",
                )
            )
    return findings


def _check_lengths(product: dict[str, str]) -> list[Finding]:
    findings = []
    title = (product.get("title") or "").strip()
    if len(title) > MAX_TITLE:
        findings.append(
            Finding("TITLE_TOO_LONG", f"title is {len(title)} chars, limit is {MAX_TITLE}")
        )
    description = (product.get("description") or "").strip()
    if len(description) > MAX_DESCRIPTION:
        findings.append(
            Finding(
                "DESCRIPTION_TOO_LONG",
                f"description is {len(description)} chars, limit is {MAX_DESCRIPTION}",
            )
        )
    return findings


def _check_gtin(product: dict[str, str], require_gtin: bool) -> list[Finding]:
    raw = (product.get("gtin") or "").strip()
    if not raw:
        if require_gtin:
            return [Finding("GTIN_MISSING", "gtin is absent or empty")]
        return []
    return gtin_rules.validate(raw)


def evaluate(product: dict[str, str], require_gtin: bool = False) -> dict:
    """Evaluate one product. Returns a result dict with pass/fail and findings."""
    findings: list[Finding] = []
    findings += _check_required(product)
    findings += _check_availability(product)
    findings += _check_price(product)
    findings += _check_urls(product)
    findings += _check_lengths(product)
    findings += _check_gtin(product, require_gtin)

    return {
        "id": (product.get("id") or "").strip() or "<no id>",
        "eligible": not findings,
        "findings": [{"code": f.code, "message": f.message} for f in findings],
    }


def evaluate_all(
    products: list[dict[str, str]], require_gtin: bool = False
) -> dict:
    """Evaluate a catalog and roll the results up."""
    results = [evaluate(p, require_gtin) for p in products]

    counts: dict[str, int] = {}
    for result in results:
        for finding in result["findings"]:
            counts[finding["code"]] = counts.get(finding["code"], 0) + 1

    eligible = sum(1 for r in results if r["eligible"])
    total = len(results)

    return {
        "total": total,
        "eligible": eligible,
        "ineligible": total - eligible,
        "eligible_share": round(eligible / total, 4) if total else 0.0,
        "findings_by_code": dict(
            sorted(counts.items(), key=lambda kv: kv[1], reverse=True)
        ),
        "products": results,
    }
