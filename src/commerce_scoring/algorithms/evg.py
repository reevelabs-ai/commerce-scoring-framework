"""EVG — Expected Visibility Gain.

Predicts potential RVI uplift from RAW un-enriched product data.

    EVG(p) = eta_hat(x_p) * max(C(seg) - RVI_pre(p), 0)
    RVI_post_hat = RVI_pre + EVG

Route A (cold start): eta_hat is a heuristic prior (1 - completeness).
Route B (recommended): eta_hat is a learned CATE/uplift model trained on a
                       corpus of already-enriched products (observed eta).

No enriched text is required to SCORE a product. Route B needs a labeled
training corpus once, to fit the capture-fraction model.
"""
from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field

import numpy as np

# ----------------------------------------------------------------------------
# 1. Raw product record + covariate extraction (all from un-enriched data)
# ----------------------------------------------------------------------------

# Default importance weights for the weighted-completeness feature, keyed by
# common, signal-bearing raw catalog fields. They favour query-relevant fields
# (name, category path, material, ...) and sum to 1.0. Catalogs with other
# field names pass their own map (``field_weights`` option of the ``evg``
# metric) — keys are matched against the subject's dimension keys.
FIELD_WEIGHTS = {
    "name": 0.18, "breadcrumbs": 0.16, "material": 0.14,
    "color": 0.12, "dimension": 0.12, "gender": 0.08,
    "size": 0.08, "price": 0.06, "brand": 0.06,
}


@dataclass
class RawProduct:
    """A single un-enriched catalog record."""
    pid: str
    segment: str                      # category / product class -> sets the ceiling
    fields: dict                      # raw field name -> value (str/list/None)
    rvi_pre: float                    # computed upstream by the RVI pipeline
    rvi_components_pre: dict = field(default_factory=dict)  # R,C,S,A,G (pre)
    embedding: np.ndarray | None = None  # raw-row embedding (optional, for isolation)
    field_weights: dict | None = None    # per-catalog override of FIELD_WEIGHTS


def _is_filled(v) -> bool:
    if v is None:
        return False
    if isinstance(v, str):
        return v.strip() not in ("", "n/a", "N/A", "_Not available_", "{}")
    if isinstance(v, (list, tuple, dict)):
        return len(v) > 0
    return True


def weighted_completeness(p: RawProduct, weights=None) -> float:
    """Importance-weighted fill: sum of weights of populated fields / sum of weights."""
    weights = weights or p.field_weights or FIELD_WEIGHTS
    num = sum(w for f, w in weights.items() if _is_filled(p.fields.get(f)))
    den = sum(weights.values())
    return num / den if den else 0.0


def fill_rate(p: RawProduct) -> float:
    """Unweighted filled / total fields."""
    vals = list(p.fields.values())
    return sum(_is_filled(v) for v in vals) / len(vals) if vals else 0.0


def name_richness(p: RawProduct) -> float:
    """Distinct informative tokens in the raw `name` column, squashed to [0,1].
    The product title is expected under the `name` field.
    Short/generic names -> low richness -> high headroom."""
    name = str(p.fields.get("name", "") or "")
    toks = {t for t in name.lower().split() if len(t) > 2}
    return 1.0 - math.exp(-len(toks) / 6.0)   # ~0 for 1-2 tokens, ->1 for rich names


def field_entropy(p: RawProduct) -> float:
    """Normalized Shannon entropy of the concatenated raw text (token distribution).
    Low entropy = repetitive/generic = more headroom."""
    text = " ".join(str(v) for v in p.fields.values() if _is_filled(v)).lower().split()
    if not text:
        return 0.0
    counts = Counter(text)
    n = sum(counts.values())
    h = -sum((c / n) * math.log2(c / n) for c in counts.values())
    return h / math.log2(len(counts)) if len(counts) > 1 else 0.0


def embedding_isolation(p: RawProduct, corpus_embs: np.ndarray | None) -> float:
    """RPS-style blind-spot proxy: 1 - mean cosine to the k nearest raw peers.
    An isolated raw record is a discoverability blind spot => more headroom."""
    if p.embedding is None or corpus_embs is None or len(corpus_embs) == 0:
        return 0.5  # neutral prior when embeddings unavailable
    e = p.embedding / (np.linalg.norm(p.embedding) + 1e-9)
    M = corpus_embs / (np.linalg.norm(corpus_embs, axis=1, keepdims=True) + 1e-9)
    sims = np.sort(M @ e)[::-1][1:11]          # top-10 neighbours, excluding self
    return float(1.0 - sims.mean()) if len(sims) else 0.5


def covariates(p: RawProduct, corpus_embs=None) -> np.ndarray:
    """Assemble the raw-data feature vector x_p used by the capture model."""
    comps = p.rvi_components_pre
    return np.array([
        p.rvi_pre,
        comps.get("R", 0.0), comps.get("C", 0.0), comps.get("S", 0.0),
        comps.get("A", 0.0), comps.get("G", 0.0),
        weighted_completeness(p),
        fill_rate(p),
        name_richness(p),
        field_entropy(p),
        embedding_isolation(p, corpus_embs),
    ], dtype=float)


# ----------------------------------------------------------------------------
# 2. The attainable ceiling C(seg)  (Route B: empirical 90th-pct frontier)
# ----------------------------------------------------------------------------

def segment_ceilings(enriched_corpus, q: float = 0.90) -> dict:
    """C(seg) = q-quantile of realized RVI_post among enriched peers in the segment.
    `enriched_corpus`: iterable of (segment, rvi_post)."""
    by_seg: dict[str, list] = {}
    for seg, rvi_post in enriched_corpus:
        by_seg.setdefault(seg, []).append(rvi_post)
    return {seg: float(np.quantile(v, q)) for seg, v in by_seg.items() if v}


# ----------------------------------------------------------------------------
# 3. Capture fraction  eta_hat(x)
# ----------------------------------------------------------------------------

def eta_prior(p: RawProduct) -> float:
    """Route A (cold start): heuristic prior needing NO enriched training data.
    High incompleteness -> high expected capture of the gap."""
    return float(np.clip(1.0 - weighted_completeness(p), 0.0, 1.0))


class CaptureModel:
    """Route B: learn eta_hat(x) from a corpus of enriched products.

    Target = observed normalised gain eta = (RVI_post - RVI_pre)/(1 - RVI_pre),
    which is exactly the fraction of remaining headroom that enrichment captured.
    A gradient-boosted regressor is a strong default; swap in a causal-forest /
    T-learner for explicit CATE with confidence intervals.
    """
    def __init__(self):
        self.model = None

    def fit(self, X: np.ndarray, eta_observed: np.ndarray):
        from sklearn.ensemble import GradientBoostingRegressor
        self.model = GradientBoostingRegressor(
            n_estimators=300, max_depth=3, learning_rate=0.05, subsample=0.8
        )
        self.model.fit(X, np.clip(eta_observed, 0.0, 1.0))
        return self

    def predict(self, X: np.ndarray) -> np.ndarray:
        assert self.model is not None, "Call fit() first (or use Route A: eta_prior)."
        return np.clip(self.model.predict(X), 0.0, 1.0)


# ----------------------------------------------------------------------------
# 4. The Expected Visibility Gain
# ----------------------------------------------------------------------------

def action_tier(evg: float) -> str:
    if evg >= 0.15:
        return "High — enrich first"
    if evg >= 0.05:
        return "Moderate"
    return "Low — deprioritize"


def expected_visibility_gain(
    p: RawProduct,
    ceilings: dict | None = None,
    capture: CaptureModel | None = None,
    corpus_embs=None,
) -> dict:
    """Compute EVG for one product. Route A if `capture` is None, else Route B."""
    C = (ceilings or {}).get(p.segment, 1.0)          # default naive ceiling = 1.0
    gap = max(C - p.rvi_pre, 0.0)                      # observable, from raw data

    if capture is not None:                            # Route B: learned capture
        eta_hat = float(capture.predict(covariates(p, corpus_embs)[None, :])[0])
    else:                                              # Route A: cold-start prior
        eta_hat = eta_prior(p)

    evg = eta_hat * gap
    return {
        "pid": p.pid,
        "rvi_pre": round(p.rvi_pre, 4),
        "ceiling": round(C, 4),
        "gap_to_ceiling": round(gap, 4),
        "capture_fraction": round(eta_hat, 4),
        "EVG": round(evg, 4),
        "rvi_post_predicted": round(p.rvi_pre + evg, 4),
        "action_tier": action_tier(evg),
    }


# ----------------------------------------------------------------------------
# 5. Framework helpers — estimate RVI_pre from raw data alone (cold start)
# ----------------------------------------------------------------------------

def estimate_rvi_pre(p: RawProduct, weights=None) -> float:
    """Cold-start estimate of RVI_pre from raw un-enriched data ONLY.

    Un-enriched catalogs score very low pre-enrichment (RVI_pre typically
    falls in the 0.004–0.18 band). We map the raw signal that RVI *can* reward
    pre-enrichment — attribute completeness (A) and a little title semantics (S)
    — into that band, so EVG never needs the enriched pipeline to run.
    """
    comp = weighted_completeness(p, weights)  # attribute-completeness proxy (A)
    rich = name_richness(p)                  # weak semantic proxy (S)
    # A dominates the pre-score; a rich title lifts it slightly. Capped low
    # because ranking/coverage/answers (R,C,G) are ~0 without enriched text.
    return float(min(0.18, 0.02 + 0.14 * comp + 0.02 * rich))


if __name__ == "__main__":
    # Minimal smoke test on a synthetic, sparse record (material/dimension
    # missing). Sparse metadata => high headroom.
    demo = RawProduct(
        pid="SKU-001", segment="footwear",
        fields={"name": "Classic Mule", "brand": "ACME",
                "color": "Beige", "size": "8", "dimension": None,
                "gender": "female", "material": None,
                "breadcrumbs": "Shoes > Mules", "price": "125.00 USD"},
        rvi_pre=0.004,
        rvi_components_pre={"R": 0.0, "C": 0.0, "S": 0.05, "A": 0.10, "G": 0.0},
    )
    ceilings = {"footwear": 0.61}   # e.g. 90th-pct realized post-score for footwear
    print("Route A:", expected_visibility_gain(demo, ceilings))
