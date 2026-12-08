"""PCC — Persuasion Cue Coverage math (pure Python, no dependencies).

Four persuasion tiers, each with a base weight and a keyword list. A dimension
feeds a tier when one of the tier's keywords is a case-insensitive substring of
its key, so both attribute keys (``material``, ``care``) and enrichment section
headings (``MATERIAL & CONSTRUCTION``) count. Per-tier activation combines
coverage and saturating richness::

    a(tier) = 0.6 · (1 − e^(−n/3)) + 0.4 · (1 − e^(−words/60))

and an availability gate spreads a missing tier's weight over the tiers that
have inputs::

    PCC = 100 · Σ_{t present} (w_t / Σ_{present} w) · a(t)

Every number here is a default: pass ``tiers`` (and/or ``weights``) to the
``pcc`` metric to fit your own content taxonomy.
"""
from __future__ import annotations

import math
from typing import Dict, Iterable, List, Mapping, Sequence, Tuple

TierSpec = Dict[str, Tuple[float, List[str]]]

DEFAULT_TIERS: TierSpec = {
    "descriptive": (0.30, [
        "name", "material", "color", "dimension", "care", "use case",
        "material & construction", "fabric & material", "dimensions & capacity",
        "construction & details", "fit & silhouette", "fit & sizing",
        "hardware & finish", "care & maintenance", "specification", "features",
    ]),
    "visual": (0.22, [
        "image", "alt", "image_link", "image-alt", "image alt-texts",
        "media reference library", "video",
    ]),
    "brand": (0.28, [
        "brand", "category context", "brand & luxury positioning",
        "heritage & craftsmanship", "emotional & sensory triggers",
        "content marketing angles", "lifestyle attributes", "trend alignment",
        "story",
    ]),
    "authority": (0.20, [
        "review", "review sentiment & social proof", "faq",
        "faq & conversational q&a", "gifting & presentation",
        "earned media", "editorial", "content endorsement", "certification",
    ]),
}


def tier_activation(values: Sequence[str]) -> float:
    """Activation in [0, 1] of one tier given the text values routed to it."""
    n = len(values)
    if n == 0:
        return 0.0
    words = sum(len(v.split()) for v in values)
    return 0.6 * (1.0 - math.exp(-n / 3.0)) + 0.4 * (1.0 - math.exp(-words / 60.0))


def route(dimensions: Iterable[Tuple[str, str]], tiers: TierSpec,
          explicit: Mapping[str, str] = (), key_alias: Mapping[str, str] = ()
          ) -> Tuple[Dict[str, List[str]], List[str]]:
    """Route ``(key, value)`` dimensions to tiers.

    ``explicit`` maps a (section) code straight to a tier and wins over keyword
    matching; ``key_alias`` maps a dimension key to that code (e.g. a section
    heading to its code). Without an explicit route a key may feed several
    tiers. Returns ``(inputs_by_tier, unmapped_keys)``.
    """
    explicit, key_alias = dict(explicit), dict(key_alias)
    inputs: Dict[str, List[str]] = {t: [] for t in tiers}
    unmapped: List[str] = []
    for key, val in dimensions:
        if not val:
            continue
        code = key_alias.get(key, key)
        if code in explicit:
            if explicit[code] in inputs:
                inputs[explicit[code]].append(val)
            continue
        kl = key.lower()
        hit = False
        for t, (_, kws) in tiers.items():
            if any(kw in kl for kw in kws):
                inputs[t].append(val)
                hit = True
        if not hit:
            unmapped.append(key)
    return inputs, unmapped


def persuasion_cue_coverage(inputs: Mapping[str, Sequence[str]],
                     weights: Mapping[str, float]) -> Tuple[float, Dict[str, float]]:
    """``(PCC in [0, 100], per-tier activation)`` with the availability gate."""
    raw = {t: tier_activation(v) for t, v in inputs.items()}
    present = {t: weights[t] for t, v in inputs.items() if v}
    total = sum(present.values())
    pcc = 100.0 * sum((w / total) * raw[t] for t, w in present.items()) if total else 0.0
    return pcc, raw


def tiers_from_options(tiers=None, weights=None) -> Tuple[TierSpec, Dict[str, float]]:
    """Resolve a tier spec + weights from option values (JSON-friendly)."""
    spec: TierSpec = {}
    for t, v in (tiers or DEFAULT_TIERS).items():
        if isinstance(v, Mapping):
            spec[t] = (float(v.get("weight", 0.0)), [k.lower() for k in v.get("keywords", ())])
        else:
            w, kws = v
            spec[t] = (float(w), [k.lower() for k in kws])
    return spec, {t: float((weights or {}).get(t, w)) for t, (w, _) in spec.items()}
