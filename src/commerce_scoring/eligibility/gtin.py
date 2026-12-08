"""GS1 GTIN validation.

Implements the hard checks that gate Merchant Center eligibility:
check-digit validity, and rejection of restricted-circulation and
coupon prefixes. No third-party dependencies by design.

Rule source: GS1 General Specifications; Google Merchant Center GTIN
requirements. See ``rules/gs1/gtin.yaml`` for the declarative form.
"""

from __future__ import annotations

VALID_LENGTHS = (8, 12, 13, 14)

# Restricted circulation numbers. Not valid for public retail trade, so a
# listing carrying one cannot serve. Checked longest-prefix-first.
RESTRICTED_PREFIXES = ("02", "04", "2")

# Coupon and common-currency prefixes. Never a retail trade item.
COUPON_PREFIXES = ("05", "98", "99")


class Finding:
    """A single rule failure against a single GTIN."""

    __slots__ = ("code", "message")

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message

    def __repr__(self) -> str:  # pragma: no cover
        return f"Finding({self.code!r}, {self.message!r})"

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Finding):
            return NotImplemented
        return self.code == other.code and self.message == other.message


def compute_check_digit(body: str) -> int:
    """Return the GS1 check digit for ``body`` (the GTIN without its last digit).

    Weights alternate 3,1,3,1... from the rightmost digit of ``body``.
    """
    if not body.isdigit():
        raise ValueError("body must be digits only")
    total = 0
    for offset, char in enumerate(reversed(body)):
        weight = 3 if offset % 2 == 0 else 1
        total += int(char) * weight
    return (10 - (total % 10)) % 10


def normalise(raw: str) -> str:
    """Strip spaces and hyphens that feeds commonly carry."""
    return raw.replace(" ", "").replace("-", "").strip()


def validate(raw: str) -> list[Finding]:
    """Return every finding for one GTIN. Empty list means the GTIN passes."""
    findings: list[Finding] = []

    if raw is None or not str(raw).strip():
        return [Finding("GTIN_MISSING", "gtin is absent or empty")]

    gtin = normalise(str(raw))

    if not gtin.isdigit():
        return [
            Finding(
                "GTIN_NOT_NUMERIC",
                f"gtin {gtin!r} contains non-digit characters",
            )
        ]

    if len(gtin) not in VALID_LENGTHS:
        return [
            Finding(
                "GTIN_BAD_LENGTH",
                f"gtin length {len(gtin)} is not one of {VALID_LENGTHS}",
            )
        ]

    expected = compute_check_digit(gtin[:-1])
    actual = int(gtin[-1])
    if expected != actual:
        findings.append(
            Finding(
                "GTIN_CHECK_DIGIT",
                f"check digit is {actual}, expected {expected}",
            )
        )

    # Prefix rules apply to the 13-digit form; shorter GTINs are
    # zero-padded to 13 before the prefix is read, per GS1.
    padded = gtin.zfill(13) if len(gtin) < 13 else gtin
    # GTIN-14 carries a packaging indicator in position 1; the trade item
    # prefix starts at position 2.
    if len(gtin) == 14:
        padded = gtin[1:]

    for prefix in RESTRICTED_PREFIXES:
        if padded.startswith(prefix):
            findings.append(
                Finding(
                    "GTIN_RESTRICTED_PREFIX",
                    f"prefix {prefix!r} is restricted circulation, "
                    "not valid for retail trade",
                )
            )
            break

    for prefix in COUPON_PREFIXES:
        if padded.startswith(prefix):
            findings.append(
                Finding(
                    "GTIN_COUPON_PREFIX",
                    f"prefix {prefix!r} identifies a coupon, not a trade item",
                )
            )
            break

    return findings
