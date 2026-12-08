"""Stage 0 — the eligibility gate.

A product either can be served or it cannot. This package answers that, and
nothing else: it returns pass/fail with a reason code, never a score.

The separation is deliberate. The four metrics in :mod:`commerce_scoring.algorithms`
are compensatory — a strong component offsets a weak one — which is the right
behaviour for quality and the wrong behaviour for a disqualifying constraint.
A listing with a malformed GTIN cannot be served however good its content is,
so eligibility is tested upstream of scoring rather than averaged into it.

Deliberately free of numpy and scipy. The gate is arithmetic and string
comparison, so it runs anywhere with no install and no API key, and importing
this package must never pull the scientific stack. There is a test that
enforces that.

Rules live as data in ``rules/``; the specification is ``docs/eligibility.md``.
"""

from .feed import read
from .gate import ALLOWED_AVAILABILITY, REQUIRED_ATTRIBUTES, evaluate, evaluate_all
from .gtin import Finding, compute_check_digit, validate

__all__ = [
    "ALLOWED_AVAILABILITY",
    "Finding",
    "REQUIRED_ATTRIBUTES",
    "compute_check_digit",
    "evaluate",
    "evaluate_all",
    "read",
    "validate",
]
