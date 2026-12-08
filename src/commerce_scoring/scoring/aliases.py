"""Legacy metric keys, kept as deprecated aliases for one minor version.

The four scores were renamed so each name says what it measures:

=====  ===================================  =====  ===============================
Old    Old name                             New    New name
=====  ===================================  =====  ===============================
pss    Product Searchability Score          rvi    Retrieval Visibility Index
pas    Product Answerability Score          qai    Question Answerability Index
pps    Product Persuasion Score             pcc    Persuasion Cue Coverage
ehs    Enrichment Headroom Score            evg    Expected Visibility Gain
=====  ===================================  =====  ===============================

Every place that accepts a metric key from outside (the registry, the metrics
configuration, a score request's ``metrics`` list, ingest profiles, CLI and
REST payloads) goes through :func:`canonical_key`, so an old key keeps working
and emits a :class:`DeprecationWarning`. Reports and score rows always use the
new keys. The aliases will be removed in the next major version.
"""
from __future__ import annotations

import warnings
from typing import Dict, Iterable, List, Mapping

LEGACY_METRIC_KEYS: Dict[str, str] = {"pss": "rvi", "pas": "qai", "pps": "pcc", "ehs": "evg"}

# Adapter options whose names embedded a legacy key.
LEGACY_OPTION_NAMES: Dict[str, str] = {"use_observed_pss": "use_observed_rvi"}

# Environment-variable prefix for per-tenant RVI λ weights.
LEGACY_WEIGHTS_ENV_PREFIX = "PSS_WEIGHTS__"


def _deprecated(old: str, new: str, what: str) -> None:
    warnings.warn(f"{what} {old!r} is deprecated; use {new!r}. "
                  "The alias will be removed in the next major version.",
                  DeprecationWarning, stacklevel=3)


def canonical_key(key: str) -> str:
    """Return the current metric key for ``key``, warning if it is a legacy alias."""
    new = LEGACY_METRIC_KEYS.get(key)
    if new is None:
        return key
    _deprecated(key, new, "metric key")
    return new


def canonical_keys(keys: Iterable[str]) -> List[str]:
    """Canonicalise a list of keys, dropping duplicates while keeping order."""
    out: List[str] = []
    for k in keys:
        c = canonical_key(k)
        if c not in out:
            out.append(c)
    return out


def canonical_options(options: Mapping[str, object]) -> dict:
    """Rename legacy option names; an explicitly given new name wins."""
    out = dict(options)
    for old, new in LEGACY_OPTION_NAMES.items():
        if old in out:
            _deprecated(old, new, "option")
            value = out.pop(old)
            out.setdefault(new, value)
    return out
