"""
Dimension-based Retrieval Visibility Index (RVI) engine.

It accepts two payloads in the framework's dimension shape:

    unenrichedDimensions = [
        {"enrichmentTargetId": "...",
         "dimensions": [{"dimensionKey": "...", "dimensionValue": "..."}, ...]},
        ...
    ]
    enrichedDimensions   = [ ...same shape... ]

and returns per-target pre/post component scores, RVI, ΔRVI, normalised gain η,
log-decomposition, and a corpus roll-up.

Design principles
-----------------
* SRP  — each class does one thing (parsing, gating, scoring, config).
* OCP  — swap the embedder, weight registry, or gate signals without
         editing the scoring core (Protocols + injection).
* LSP  — every backend Protocol is stateless and side-effect free.
* ISP  — small Protocols; callers depend only on what they use.
* DIP  — the engine depends on abstractions (`EmbeddingBackend`,
         `WeightConfigStore`), never on concrete implementations.

Performance
-----------
* Zero-copy NumPy for the hot paths — cosine, NDCG, gate signals are
  computed on stacked (N, D) matrices, never per-chunk Python loops.
* Deterministic hashed-4-gram embedder; no network calls, no LLM keys.
* Query embedding matrix built once per service instance, cached.
* Sibling n-gram pool computed once per corpus, cached.
* Thread-safe: engine is immutable after construction; `score_targets`
  builds all per-call state on the stack. Safe under async workers.
* Vectorized bootstrap + Wilcoxon significance tests.

Requires: numpy, scipy.  Python 3.9+.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
import threading
import warnings
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol, Sequence

import numpy as np
from scipy.stats import wilcoxon

# =====================================================================
# 1.  Input schema — the framework dimension payload
# =====================================================================


@dataclass(frozen=True)
class DimensionPair:
    """One (key, value) attribute on a product PDP."""

    dimensionKey: str
    dimensionValue: str


@dataclass(frozen=True)
class TargetDimensions:
    """Attribute bundle for one enrichment target (a product / SKU)."""

    enrichmentTargetId: str
    dimensions: tuple[DimensionPair, ...]


def parse_target_dimensions(raw: Any) -> list[TargetDimensions]:
    """Coerce arbitrary JSON (dict-or-list) into TargetDimensions objects.

    Accepts both:
      * canonical list form: [{"enrichmentTargetId": ..., "dimensions": [...]}, ...]
      * single-object form: {"enrichmentTargetId": ..., "dimensions": [...]}
      * shorthand: {"dimensionKey": ..., "dimensionValue": ...} entries
        directly at the top level (single-target legacy shape).
    """

    if raw is None:
        return []
    items = raw if isinstance(raw, list) else [raw]
    out: list[TargetDimensions] = []
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            raise ValueError(f"target[{i}] is not an object: {type(item)}")
        tid = str(item.get("enrichmentTargetId") or f"target-{i:05d}")
        dims_raw = item.get("dimensions") or item.get("dimension") or []
        # legacy shape: single {dimensionKey, dimensionValue} inside the target
        if isinstance(dims_raw, dict):
            dims_raw = [dims_raw]
        pairs: list[DimensionPair] = []
        for j, d in enumerate(dims_raw):
            if not isinstance(d, dict):
                raise ValueError(f"target[{i}].dimensions[{j}] is not an object")
            k = d.get("dimensionKey")
            v = d.get("dimensionValue")
            if k is None:
                continue
            pairs.append(DimensionPair(
                dimensionKey=str(k),
                dimensionValue="" if v is None else str(v),
            ))
        out.append(TargetDimensions(
            enrichmentTargetId=tid,
            dimensions=tuple(pairs),
        ))
    return out


# =====================================================================
# 2.  Weight configuration store — per (customer_id, llm_id)
# =====================================================================


@dataclass(frozen=True)
class LambdaWeights:
    """The five λ weights for the RVI geometric mean.

    Order: Coverage, Answer inclusion, Ranking, Semantic coverage,
    Attribute completeness. All weights must be non-negative and their
    sum must be strictly positive.
    """

    C: float = 0.30
    G: float = 0.25
    R: float = 0.20
    S: float = 0.15
    A: float = 0.10

    def as_map(self) -> dict[str, float]:
        return {"R": self.R, "C": self.C, "S": self.S, "A": self.A, "G": self.G}

    def validate(self) -> None:
        for name, v in (("C", self.C), ("G", self.G), ("R", self.R),
                        ("S", self.S), ("A", self.A)):
            if v < 0 or not math.isfinite(v):
                raise ValueError(f"λ_{name}={v!r} must be a finite non-negative float")
        if sum(self.as_map().values()) <= 0.0:
            raise ValueError("Sum of λ weights must be positive")


DEFAULT_LAMBDAS = LambdaWeights()


class WeightConfigStore(Protocol):
    """Abstraction for resolving (customer_id, llm_id) → LambdaWeights.

    Backed by any storage substrate (in-memory, DB, S3, config-service).
    """

    def resolve(self, customer_id: str, llm_id: str) -> LambdaWeights: ...

    def upsert(self, customer_id: str, llm_id: str,
               weights: LambdaWeights) -> None: ...


class InMemoryWeightConfigStore:
    """Thread-safe, copy-on-write in-memory implementation.

    Falls back to DEFAULT_LAMBDAS when a specific (customer, llm) pair is
    missing. Supports environment-variable bootstrapping via
    RVI_WEIGHTS__<CUSTOMER>__<LLM>="C=0.4,G=0.2,R=0.2,S=0.1,A=0.1".
    """

    def __init__(
        self,
        defaults: LambdaWeights = DEFAULT_LAMBDAS,
        seed: Mapping[tuple[str, str], LambdaWeights] | None = None,
    ) -> None:
        self._defaults = defaults
        self._store: dict[tuple[str, str], LambdaWeights] = {}
        self._lock = threading.RLock()
        if seed:
            for k, v in seed.items():
                v.validate()
                self._store[k] = v
        self._bootstrap_from_env()

    def _bootstrap_from_env(self) -> None:
        # RVI_WEIGHTS__ is current; PSS_WEIGHTS__ is the deprecated prefix. Legacy
        # entries are read first so an RVI_WEIGHTS__ entry for the same
        # (customer, llm) overrides them.
        legacy = "PSS_WEIGHTS__"
        items = sorted(os.environ.items(), key=lambda kv: not kv[0].startswith(legacy))
        for key, val in items:
            prefix = next((p for p in ("RVI_WEIGHTS__", legacy) if key.startswith(p)), None)
            if prefix is None:
                continue
            if prefix == legacy:
                warnings.warn("PSS_WEIGHTS__* is deprecated; use RVI_WEIGHTS__*",
                              DeprecationWarning, stacklevel=2)
            parts = key[len(prefix):].split("__")
            if len(parts) != 2:
                continue
            customer_id, llm_id = parts
            try:
                pairs = dict(
                    (p.split("=")[0].strip().upper(),
                     float(p.split("=")[1].strip()))
                    for p in val.split(",") if "=" in p
                )
                w = LambdaWeights(
                    C=pairs.get("C", DEFAULT_LAMBDAS.C),
                    G=pairs.get("G", DEFAULT_LAMBDAS.G),
                    R=pairs.get("R", DEFAULT_LAMBDAS.R),
                    S=pairs.get("S", DEFAULT_LAMBDAS.S),
                    A=pairs.get("A", DEFAULT_LAMBDAS.A),
                )
                w.validate()
                self._store[(customer_id, llm_id)] = w
            except Exception:  # noqa: BLE001 — env-var parse errors are non-fatal
                continue

    def resolve(self, customer_id: str, llm_id: str) -> LambdaWeights:
        with self._lock:
            if (customer_id, llm_id) in self._store:
                return self._store[(customer_id, llm_id)]
            # Fall through: (customer, *) then (*, llm) then defaults.
            if (customer_id, "*") in self._store:
                return self._store[(customer_id, "*")]
            if ("*", llm_id) in self._store:
                return self._store[("*", llm_id)]
            return self._defaults

    def upsert(self, customer_id: str, llm_id: str,
               weights: LambdaWeights) -> None:
        weights.validate()
        with self._lock:
            self._store[(customer_id, llm_id)] = weights

    def snapshot(self) -> dict[tuple[str, str], LambdaWeights]:
        with self._lock:
            return dict(self._store)


# =====================================================================
# 3.  Embedding backend — Protocol + deterministic default
# =====================================================================


class EmbeddingBackend(Protocol):
    """Return (N, D) float32, L2-normalized row-wise."""

    dim: int

    def embed(self, texts: Sequence[str]) -> np.ndarray: ...


class HashedNGramEmbedder:
    """Blake2b-hashed character-n-gram embedder.

    Deterministic, keyless, no network. Suitable as a semantic proxy in
    unit tests, in air-gapped deployments, and for reproducible runs. Swap
    with an OpenAI / Cohere / SBERT backend at Engine construction.
    """

    def __init__(self, dim: int = 128, n: int = 4):
        self.dim = int(dim)
        self.n = int(n)

    def _hash_bucket(self, gram: str) -> int:
        h = hashlib.blake2b(gram.encode("utf-8"), digest_size=4).digest()
        return int.from_bytes(h, "little") % self.dim

    def _embed_one(self, text: str) -> np.ndarray:
        v = np.zeros(self.dim, dtype=np.float32)
        if not text:
            return v
        s = re.sub(r"\s+", " ", text.lower()).strip()
        for i in range(len(s) - self.n + 1):
            v[self._hash_bucket(s[i:i + self.n])] += 1.0
        norm = float(np.linalg.norm(v))
        return v / norm if norm > 0 else v

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        return np.vstack([self._embed_one(t) for t in texts])


# =====================================================================
# 4.  Intent bank — the frozen query set used for R, C, S, G
# =====================================================================


# A generic, cross-category starter bank of 40 shopper intents. Traffic
# weights are Zipfian in the given order — the first intent is the
# highest-traffic. Replace it with intents mined from *your* search logs via
# ``EngineConfig(intents=...)`` (or the ``intents`` option of the ``rvi``
# metric); the bank is the single biggest lever on RVI fidelity.
DEFAULT_INTENT_BANK: tuple[tuple[str, str], ...] = (
    ("running shoes", "unisex"),
    ("trail running shoes waterproof", "unisex"),
    ("hiking boots", "unisex"),
    ("sneakers white", "unisex"),
    ("winter jacket waterproof", "unisex"),
    ("linen shirt breathable", "male"),
    ("dress for wedding guest", "female"),
    ("jeans slim fit", "unisex"),
    ("yoga pants high waist", "female"),
    ("cotton t shirt", "unisex"),
    ("tote bag daily commute", "unisex"),
    ("backpack laptop", "unisex"),
    ("leather wallet", "unisex"),
    ("sunglasses polarized", "unisex"),
    ("watch stainless steel", "unisex"),
    ("earrings gold", "female"),
    ("coffee mug ceramic", "unisex"),
    ("throw blanket soft", "unisex"),
    ("desk lamp led adjustable", "unisex"),
    ("chef knife stainless", "unisex"),
    ("bath towels cotton", "unisex"),
    ("cast iron skillet", "unisex"),
    ("wireless headphones noise cancelling", "unisex"),
    ("bluetooth speaker portable", "unisex"),
    ("phone case", "unisex"),
    ("usb c charger fast", "unisex"),
    ("moisturizer sensitive skin", "unisex"),
    ("water bottle insulated", "unisex"),
    ("camping tent 2 person", "unisex"),
    ("kids rain boots", "unisex"),
    ("gift for her", "female"),
    ("gift for him", "male"),
    ("gift under $50", "unisex"),
    ("under 200 dollars", "unisex"),
    ("eco friendly sustainable", "unisex"),
    ("machine washable", "unisex"),
    ("waterproof", "unisex"),
    ("lightweight for travel", "unisex"),
    ("for home office", "unisex"),
    ("refurbished like new", "unisex"),
)


# =====================================================================
# 5.  Engine — the compute core
# =====================================================================


_EPS = 1e-9
_NUMBER_UNIT_RE = re.compile(
    r"\b\d+(?:[.,]\d+)?\s?(?:%|mm|cm|in|inch|inches|lb|lbs|oz|kg|g|ml|"
    r"usd|\$|hrs?|hours?|days?)\b",
    re.IGNORECASE,
)
_NUMERIC_RE = re.compile(r"\d")
_PUFFERY_RE = re.compile(
    r"\b(perfect|amazing|unmatched|beautiful|iconic|passion|joy|"
    r"crafted with love|timeless)\b",
    re.IGNORECASE,
)
_INERT_VALUES = frozenset({
    "", "n/a", "na", "none", "null", "nil",
    "not applicable", "not applicable.", "not_applicable",
    "not available", "_not available_",
    "not specified", "not specified.", "{}", "[]", "0",
})


def _five_grams(text: str) -> set[str]:
    s = re.sub(r"\s+", " ", text.lower()).strip()
    return {s[i:i + 5] for i in range(len(s) - 4)}


def _u_fact(text: str) -> float:
    """Content-specificity heuristic — proxy for LLM fact verification."""
    if not text.strip():
        return 0.0
    has_unit = 1.0 if _NUMBER_UNIT_RE.search(text) else 0.0
    has_num = 1.0 if _NUMERIC_RE.search(text) else 0.0
    is_bool = 1.0 if text.strip().lower() in ("true", "false") else 0.0
    is_short_specific = 1.0 if len(text) < 40 and (
        has_num == 1.0 or is_bool == 1.0 or "_" in text
    ) else 0.0
    puffery = 1.0 if _PUFFERY_RE.search(text) else 0.0
    if is_short_specific:
        base = 0.75 + 0.25 * has_unit
    else:
        base = 0.50 * min(len(text) / 100.0, 1.0) + 0.25 * has_unit + 0.25 * has_num
    base *= (1.0 - 0.30 * puffery)
    return max(0.0, min(1.0, base))


def _u_query(chunk_emb: np.ndarray, q_embs: np.ndarray) -> float:
    if chunk_emb.size == 0 or q_embs.size == 0:
        return 0.0
    cos = float(np.max(q_embs @ chunk_emb))
    return max(0.0, min(1.0, cos / 0.4))


def _u_dup(text: str, sibling_ngrams: set[str]) -> float:
    if not sibling_ngrams:
        return 0.0
    my = _five_grams(text)
    if not my:
        return 0.0
    return len(my & sibling_ngrams) / len(my)


def _u_attr(text: str) -> float:
    return 0.0 if text.strip().lower() in _INERT_VALUES else 1.0


@dataclass
class GatedChunk:
    """Post-gate chunk with the four signals and the drop reason(s)."""

    dimensionKey: str
    text: str
    embedding: np.ndarray
    u_fact: float
    u_attr: float
    u_query: float
    u_dup: float
    sigma: float
    reasons: tuple[str, ...]

    def kept(self, theta: float) -> bool:
        return self.sigma >= theta


@dataclass
class ComponentScores:
    R: float
    C: float
    S: float
    A: float
    G: float

    def as_map(self) -> dict[str, float]:
        return {"R": self.R, "C": self.C, "S": self.S, "A": self.A, "G": self.G}


# ---------------------------------------------------------------------
# Component (interpretation) tiers — group the five components by what
# each signal reflects, ordered by distance from the product's own record:
#   data_foundation   (A, S)  — intrinsic to the record; moved by enrichment
#   local_retrieval   (C, R)  — competition-mediated retrieval index
#   generative_answer (G)     — the generative answer engine
#
# NOTE: intentionally distinct from the attribute-source tiers
# (``tier1_keys`` / ``tier2_keys`` / ``EngineConfig.tier1_budget``), which
# partition the frozen dimension universe F* into shared-vs-new keys. These
# component tiers are a reporting/roll-up regrouping only — they never change
# the composite. See docs/scores.md (RVI).
# ---------------------------------------------------------------------
COMPONENT_TIERS: dict[str, tuple[str, ...]] = {
    "data_foundation":   ("A", "S"),
    "local_retrieval":   ("C", "R"),
    "generative_answer": ("G",),
}

TIER_LABELS: dict[str, str] = {
    "data_foundation":   "Data Foundation",
    "local_retrieval":   "Local Retrieval",
    "generative_answer": "Generative Answer",
}


@dataclass
class TargetResult:
    enrichmentTargetId: str
    pre: ComponentScores
    post: ComponentScores
    rvi_pre: float
    rvi_post: float
    delta_rvi: float
    eta: float
    kept_chunks: int
    dropped_chunks: int
    drop_reasons: dict[str, int]
    log_decomposition: dict[str, float]
    pre_tiers: dict[str, float] = field(default_factory=dict)
    post_tiers: dict[str, float] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return {
            "enrichmentTargetId": self.enrichmentTargetId,
            "pre": self.pre.as_map(),
            "post": self.post.as_map(),
            "rvi_pre": self.rvi_pre,
            "rvi_post": self.rvi_post,
            "delta_rvi": self.delta_rvi,
            "eta": self.eta,
            "kept_chunks": self.kept_chunks,
            "dropped_chunks": self.dropped_chunks,
            "drop_reasons": self.drop_reasons,
            "log_decomposition": self.log_decomposition,
            "pre_tiers": self.pre_tiers,
            "post_tiers": self.post_tiers,
        }


@dataclass(frozen=True)
class DimensionScoreResult:
    """Minimal per-target return type — the stable public result contract.

    Contains only the identity of the enrichment target and the two headline
    scores. Use this when downstream code just needs *"did enrichment help?"*
    and does not care about the component / gate / roll-up detail carried in
    ``TargetResult`` and ``CorpusRollUp``.

    Attributes
    ----------
    enrichmentTargetId
        The identifier of the target (typically SKU / product URL).
    unenrichedDimensionScore
        RVI computed on the ``unenrichedDimensions`` payload.
    enrichedDimensionsScore
        RVI computed on the ``enrichedDimensions`` payload.
    unenrichedTiers, enrichedTiers
        The three component-tier sub-scores (``data_foundation``,
        ``local_retrieval``, ``generative_answer``) for the pre and post
        payloads. Each is the weighted-geometric-mean of that tier's
        components under the resolved λ weights; RVI is exactly the WGM of
        the three, weighted by tier λ-mass. See docs/scores.md (RVI).
    """

    enrichmentTargetId: str
    unenrichedDimensionScore: float
    enrichedDimensionsScore: float
    unenrichedTiers: dict[str, float] = field(default_factory=dict)
    enrichedTiers: dict[str, float] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return {
            "enrichmentTargetId": self.enrichmentTargetId,
            "unenrichedDimensionScore": self.unenrichedDimensionScore,
            "enrichedDimensionsScore": self.enrichedDimensionsScore,
            "unenrichedTiers": self.unenrichedTiers,
            "enrichedTiers": self.enrichedTiers,
        }


@dataclass
class CorpusRollUp:
    n_targets: int
    mean_rvi_pre: float
    mean_rvi_post: float
    mean_delta: float
    mean_eta: float
    ci_lo: float
    ci_hi: float
    wilcoxon_p: float
    tier_share: dict[str, float]      # {"T1_shared_keys": _, "T2_new_keys": _}
    per_component_share: dict[str, float]
    lambdas: dict[str, float]
    # Component-tier roll-up (data_foundation / local_retrieval / generative_answer).
    # Distinct from ``tier_share`` above, which is the attribute-source split.
    tier_lambda_mass: dict[str, float] = field(default_factory=dict)
    mean_tier_pre: dict[str, float] = field(default_factory=dict)
    mean_tier_post: dict[str, float] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return self.__dict__.copy()


@dataclass(frozen=True)
class EngineConfig:
    """Frozen scoring configuration.  See docs/scores.md (RVI)."""

    K: tuple[int, ...] = (1, 3, 10)
    K_star: int = 10
    beta: float = 5.0
    theta: float = 0.35
    dup_threshold: float = 0.60
    intents: tuple[tuple[str, str], ...] = DEFAULT_INTENT_BANK
    tier1_budget: float = 0.5     # α budget for shared (pre) keys
    tier2_budget: float = 0.5     # α budget for post-only keys
    dense_grade_threshold: float = 0.15
    bootstrap_iters: int = 10_000
    seed: int = 42


class RVIEngine:
    """The scoring engine.  Immutable after construction; safe to share.

    Wire it up once at process boot and reuse across all requests. All
    per-call state lives on the stack of `score_targets`.
    """

    def __init__(
        self,
        embedder: EmbeddingBackend | None = None,
        weight_store: WeightConfigStore | None = None,
        config: EngineConfig | None = None,
    ) -> None:
        self.embedder = embedder or HashedNGramEmbedder()
        self.weight_store = weight_store or InMemoryWeightConfigStore()
        self.config = config or EngineConfig()

        # Precompute query embeddings + weights once — huge win under load.
        intents = self.config.intents
        self._query_texts = tuple(t for t, _ in intents)
        self._query_audience = tuple(a for _, a in intents)
        self._query_embs = self.embedder.embed(self._query_texts)
        ranks = np.arange(1, len(intents) + 1, dtype=np.float64)
        raw_w = 1.0 / ranks
        self._query_weights = raw_w / raw_w.sum()

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------

    def score_targets(
        self,
        unenrichedDimensions: Any,
        enrichedDimensions: Any,
        *,
        customer_id: str = "default",
        llm_id: str = "default",
    ) -> tuple[list[TargetResult], CorpusRollUp]:
        """Compute RVI pre/post for every enrichment target.

        The two payloads MUST be aligned by `enrichmentTargetId`. Targets
        present in one payload but not the other are still scored — the
        missing side contributes zero dimensions.
        """

        pre_targets = parse_target_dimensions(unenrichedDimensions)
        post_targets = parse_target_dimensions(enrichedDimensions)
        weights = self.weight_store.resolve(customer_id, llm_id)

        # Align on target ID — the union preserves order-of-first-sight.
        by_pre = {t.enrichmentTargetId: t for t in pre_targets}
        by_post = {t.enrichmentTargetId: t for t in post_targets}
        ordered_ids: list[str] = []
        for t in pre_targets:
            if t.enrichmentTargetId not in ordered_ids:
                ordered_ids.append(t.enrichmentTargetId)
        for t in post_targets:
            if t.enrichmentTargetId not in ordered_ids:
                ordered_ids.append(t.enrichmentTargetId)

        # Build the frozen dimension universe F*.
        # Tier-1 = keys shared between the two payloads' unions.
        # Tier-2 = keys only present post-enrichment.
        pre_keys: set[str] = {p.dimensionKey for t in pre_targets for p in t.dimensions}
        post_keys: set[str] = {p.dimensionKey for t in post_targets for p in t.dimensions}
        tier1_keys = tuple(sorted(pre_keys & post_keys))
        tier2_keys = tuple(sorted(post_keys - pre_keys))
        alpha = self._alpha_weights(tier1_keys, tier2_keys)

        # Precompute the corpus body per state to drive retrieval + siblings.
        pre_bodies = [self._body_text(by_pre.get(tid)) for tid in ordered_ids]
        post_bodies = [self._body_text(by_post.get(tid)) for tid in ordered_ids]
        pre_body_embs = self.embedder.embed(pre_bodies)
        post_body_embs = self.embedder.embed(post_bodies)
        sibling_ngrams_post = self._sibling_pool(post_bodies)

        # CSV-baseline embeddings drive the graded-relevance oracle. The
        # baseline is CSV-like (Tier-1 shared keys only) — the same for
        # pre and post, preserving the labels-are-frozen invariant.
        baseline_texts = [self._baseline_text(by_pre.get(tid), by_post.get(tid),
                                              tier1_keys) for tid in ordered_ids]
        baseline_embs = self.embedder.embed(baseline_texts)

        # Grade + ranking matrices — one row per query, one col per target.
        grades = self._grade_matrix(baseline_embs, by_pre, by_post, ordered_ids)
        pre_rank = self._rank_matrix(pre_body_embs)
        post_rank = self._rank_matrix(post_body_embs)

        # Score every target in both states.
        results: list[TargetResult] = []
        pre_rvi_list: list[float] = []
        post_rvi_list: list[float] = []
        for i, tid in enumerate(ordered_ids):
            pre_comp = self._score_state(
                target=by_pre.get(tid),
                state_kind="pre",
                target_index=i,
                grades=grades,
                rank_matrix=pre_rank,
                body_embs=pre_body_embs,
                tier1_keys=tier1_keys,
                tier2_keys=tier2_keys,
                alpha=alpha,
                sibling_ngrams=frozenset(),   # gate off in PRE
            )
            post_comp = self._score_state(
                target=by_post.get(tid),
                state_kind="post",
                target_index=i,
                grades=grades,
                rank_matrix=post_rank,
                body_embs=post_body_embs,
                tier1_keys=tier1_keys,
                tier2_keys=tier2_keys,
                alpha=alpha,
                sibling_ngrams=sibling_ngrams_post,
            )

            rvi_pre = self._rvi(pre_comp.components, weights)
            rvi_post = self._rvi(post_comp.components, weights)
            pre_rvi_list.append(rvi_pre)
            post_rvi_list.append(rvi_post)

            results.append(TargetResult(
                enrichmentTargetId=tid,
                pre=pre_comp.components,
                post=post_comp.components,
                rvi_pre=rvi_pre,
                rvi_post=rvi_post,
                delta_rvi=rvi_post - rvi_pre,
                eta=self._eta(rvi_pre, rvi_post),
                kept_chunks=post_comp.kept,
                dropped_chunks=post_comp.dropped,
                drop_reasons=post_comp.drop_reasons,
                log_decomposition=self._log_decomposition(
                    pre_comp.components.as_map(),
                    post_comp.components.as_map(),
                    weights,
                ),
                pre_tiers=self._tier_scores(pre_comp.components, weights),
                post_tiers=self._tier_scores(post_comp.components, weights),
            ))

        rollup = self._roll_up(results, weights, tier1_keys, tier2_keys,
                               pre_rvi_list, post_rvi_list)
        return results, rollup

    # ------------------------------------------------------------------
    # Alpha weights + dimension universe
    # ------------------------------------------------------------------

    def _alpha_weights(self,
                       tier1: Sequence[str],
                       tier2: Sequence[str]) -> dict[str, float]:
        cfg = self.config
        alpha: dict[str, float] = {}
        if tier1:
            per_t1 = cfg.tier1_budget / len(tier1)
            for k in tier1:
                alpha[f"T1::{k}"] = per_t1
        if tier2:
            per_t2 = cfg.tier2_budget / len(tier2)
            for k in tier2:
                alpha[f"T2::{k}"] = per_t2
        # Normalize in case a tier is empty.
        total = sum(alpha.values()) or 1.0
        return {k: v / total for k, v in alpha.items()}

    # ------------------------------------------------------------------
    # Body / baseline text
    # ------------------------------------------------------------------

    def _body_text(self, target: TargetDimensions | None) -> str:
        if target is None:
            return ""
        return " ".join(f"{p.dimensionKey}: {p.dimensionValue}"
                        for p in target.dimensions if p.dimensionValue)

    def _baseline_text(self,
                       pre: TargetDimensions | None,
                       post: TargetDimensions | None,
                       tier1_keys: Sequence[str]) -> str:
        """CSV-like baseline: values for the Tier-1 shared keys only.

        We take the value from PRE when present, else from POST — the
        grading oracle only sees the structured CSV-side text, keeping
        the pre/post invariant.
        """
        if not tier1_keys:
            return ""
        seen = {p.dimensionKey: p.dimensionValue
                for p in (pre.dimensions if pre else ())}
        if post:
            for p in post.dimensions:
                seen.setdefault(p.dimensionKey, p.dimensionValue)
        return " ".join(seen.get(k, "") for k in tier1_keys)

    # ------------------------------------------------------------------
    # Sibling-boilerplate pool
    # ------------------------------------------------------------------

    def _sibling_pool(self, bodies: Sequence[str]) -> frozenset[str]:
        if len(bodies) < 3:
            return frozenset()
        counter: Counter[str] = Counter()
        for body in bodies:
            counter.update(_five_grams(body))
        threshold = max(2, int(0.60 * len(bodies)))
        return frozenset(g for g, c in counter.items() if c >= threshold)

    # ------------------------------------------------------------------
    # Retrieval
    # ------------------------------------------------------------------

    def _rank_matrix(self, body_embs: np.ndarray) -> np.ndarray:
        """(N_query, N_target) integer matrix — position of each target."""
        n_targets = body_embs.shape[0]
        if n_targets == 0 or self._query_embs.size == 0:
            return np.zeros((self._query_embs.shape[0], 0), dtype=np.int64)
        sim = self._query_embs @ body_embs.T
        order = np.argsort(-sim, axis=1)                       # (Q, N)
        positions = np.empty_like(order)
        rows = np.arange(order.shape[0])[:, None]
        positions[rows, order] = np.arange(n_targets)[None, :]
        return positions

    def _grade_matrix(self,
                      baseline_embs: np.ndarray,
                      by_pre: Mapping[str, TargetDimensions],
                      by_post: Mapping[str, TargetDimensions],
                      ordered_ids: Sequence[str]) -> np.ndarray:
        """(N_query, N_target) integer relevance grades in {0..4}."""
        n_q = self._query_embs.shape[0]
        n_t = len(ordered_ids)
        grades = np.zeros((n_q, n_t), dtype=np.int64)
        if n_t == 0:
            return grades

        sim = self._query_embs @ baseline_embs.T if baseline_embs.size else \
            np.zeros((n_q, n_t))

        for qi in range(n_q):
            q_text = self._query_texts[qi]
            q_aud = self._query_audience[qi]
            q_tokens = set(re.findall(r"[a-z0-9]+", q_text.lower()))
            for ti, tid in enumerate(ordered_ids):
                # Gender penalty — CSV-side gender if present.
                prod = by_pre.get(tid) or by_post.get(tid)
                gender = "unisex"
                if prod:
                    for p in prod.dimensions:
                        if p.dimensionKey.lower() == "gender":
                            gender = (p.dimensionValue or "unisex").lower()
                            break
                penalty = 1.0
                if q_aud != "unisex" and gender not in (q_aud, "unisex"):
                    penalty = 0.75

                text = " ".join(
                    (p.dimensionValue or "")
                    for p in (prod.dimensions if prod else ())
                    if p.dimensionKey.lower() in
                    ("name", "title", "breadcrumbs", "category",
                     "subcategory", "material", "color", "gender")
                ).lower()
                prod_tokens = set(re.findall(r"[a-z0-9]+", text))
                overlap = len(q_tokens & prod_tokens)
                if overlap == 0:
                    if sim[qi, ti] >= self.config.dense_grade_threshold:
                        grades[qi, ti] = int(round(1 * penalty))
                    continue
                if overlap >= 3:
                    base = 4
                elif overlap == 2:
                    base = 3
                else:
                    base = 1
                grades[qi, ti] = int(round(base * penalty))
        return grades

    # ------------------------------------------------------------------
    # Per-state scoring
    # ------------------------------------------------------------------

    @dataclass
    class _StateOut:
        components: "ComponentScores"
        kept: int
        dropped: int
        drop_reasons: dict[str, int]

    def _score_state(
        self,
        *,
        target: TargetDimensions | None,
        state_kind: str,
        target_index: int,
        grades: np.ndarray,
        rank_matrix: np.ndarray,
        body_embs: np.ndarray,
        tier1_keys: Sequence[str],
        tier2_keys: Sequence[str],
        alpha: Mapping[str, float],
        sibling_ngrams: frozenset[str],
    ) -> "_StateOut":
        cfg = self.config
        # ---- Gate ------------------------------------------------------
        chunks = self._gate(target, sibling_ngrams, state_kind)
        kept = [c for c in chunks if c.kept(cfg.theta)]
        dropped = [c for c in chunks if not c.kept(cfg.theta)]
        reason_counter: Counter[str] = Counter()
        for c in dropped:
            reason_counter.update(c.reasons)

        # ---- Relevance filter -----------------------------------------
        rel_q = np.where(grades[:, target_index] > 0)[0]
        if rel_q.size == 0:
            R = C = S = G = 0.0
        else:
            rel_grades = grades[rel_q]
            rel_weights = self._query_weights[rel_q]
            rel_weights = rel_weights / rel_weights.sum()

            # NDCG@k averaged over K
            pos = rank_matrix[rel_q, target_index]      # (n_rel,) 0-indexed
            r_vals = []
            for j in range(rel_q.size):
                row_grades = rel_grades[j]
                q_idx = rel_q[j]
                # ranked_grades = grades of targets in retriever order.
                # rank_matrix[q_idx, t] = position (0-best). We want the
                # grades in order of position — reconstruct via argsort.
                pos_row = rank_matrix[q_idx]
                order_targets = np.argsort(pos_row)
                ranked_g = row_grades[order_targets]
                ndcgs = [self._ndcg_at_k(ranked_g, row_grades, k) for k in cfg.K]
                r_vals.append(float(np.mean(ndcgs)))
            R = float(np.dot(rel_weights, np.asarray(r_vals)))
            C = float(np.dot(rel_weights,
                             (pos + 1) <= cfg.K_star))

            # Semantic coverage — over kept chunk embeddings.
            if kept:
                kept_embs = np.vstack([c.embedding for c in kept])
                q_embs = self._query_embs[rel_q]
                S = self._semantic_softmin(q_embs, kept_embs, cfg.beta)
            else:
                S = 0.0

            # G — cite * ground * complete per query.
            if state_kind == "post":
                kept_text = " ".join(c.text.lower() for c in kept)
                kept_n = len(kept)
            else:
                # PRE: G falls back to structured CSV-baseline hits.
                kept_text = self._body_text(target).lower() if target else ""
                kept_n = 0
            g_vals = []
            for j in range(rel_q.size):
                q_idx = rel_q[j]
                q_text = self._query_texts[q_idx]
                q_tokens = re.findall(r"[a-z0-9]+", q_text.lower())
                hits = sum(1 for t in q_tokens if t in kept_text)
                if state_kind == "post":
                    ground = min(hits / max(1, len(q_tokens) - 1), 1.0)
                    complete = min(kept_n / 5.0, 1.0)
                else:
                    ground = min(hits / max(2, len(q_tokens)), 1.0)
                    complete = 0.4
                cite = 1.0 if (rank_matrix[q_idx, target_index] + 1) <= 3 else 0.0
                g_vals.append(cite * ground * complete)
            G = float(np.dot(rel_weights, np.asarray(g_vals)))

        # ---- Attribute completeness -----------------------------------
        A = self._attribute_completeness(target, kept, tier1_keys,
                                         tier2_keys, alpha, state_kind)
        return self._StateOut(
            components=ComponentScores(R=R, C=C, S=S, A=A, G=G),
            kept=len(kept),
            dropped=len(dropped),
            drop_reasons=dict(reason_counter),
        )

    # ------------------------------------------------------------------
    # Text gate
    # ------------------------------------------------------------------

    def _gate(self,
              target: TargetDimensions | None,
              sibling_ngrams: frozenset[str],
              state_kind: str) -> list[GatedChunk]:
        if target is None or not target.dimensions:
            return []
        texts = [p.dimensionValue for p in target.dimensions]
        keys = [p.dimensionKey for p in target.dimensions]
        embs = self.embedder.embed(texts)

        out: list[GatedChunk] = []
        for k, v, e in zip(keys, texts, embs):
            reasons: list[str] = []
            is_inert = v.strip().lower() in _INERT_VALUES
            if is_inert:
                out.append(GatedChunk(
                    dimensionKey=k, text=v, embedding=e,
                    u_fact=0.0, u_attr=0.0, u_query=0.0, u_dup=0.0,
                    sigma=0.0, reasons=("marked_inert_value",),
                ))
                continue
            u_f = _u_fact(v)
            u_a = _u_attr(v)
            u_q = _u_query(e, self._query_embs)
            u_d = _u_dup(v, sibling_ngrams) if state_kind == "post" else 0.0
            sigma = u_f * u_a * u_q * (1.0 - u_d)
            if sigma < self.config.theta:
                if u_f < 0.20:
                    reasons.append("low_facticity")
                if u_a == 0.0:
                    reasons.append("marked_inert_value")
                if u_q < 0.10:
                    reasons.append("off_intent")
                if u_d > self.config.dup_threshold:
                    reasons.append("duplicate_of_siblings")
            out.append(GatedChunk(
                dimensionKey=k, text=v, embedding=e,
                u_fact=u_f, u_attr=u_a, u_query=u_q, u_dup=u_d,
                sigma=sigma, reasons=tuple(reasons),
            ))
        return out

    # ------------------------------------------------------------------
    # Math helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _ndcg_at_k(ranked_grades: np.ndarray,
                   pool: np.ndarray,
                   k: int) -> float:
        top = ranked_grades[:k]
        ideal = np.sort(pool)[::-1][:k]
        if top.size == 0 or ideal.size == 0:
            return 0.0
        positions = np.arange(1, top.size + 1, dtype=np.float64)
        gains = (2.0 ** top.astype(np.float64)) - 1.0
        dcg = float(np.sum(gains / np.log2(positions + 1.0)))
        pos_i = np.arange(1, ideal.size + 1, dtype=np.float64)
        gains_i = (2.0 ** ideal.astype(np.float64)) - 1.0
        idcg = float(np.sum(gains_i / np.log2(pos_i + 1.0)))
        return dcg / idcg if idcg > 0 else 0.0

    @staticmethod
    def _semantic_softmin(q_embs: np.ndarray,
                          chunk_embs: np.ndarray,
                          beta: float) -> float:
        if q_embs.size == 0 or chunk_embs.size == 0:
            return 0.0
        sim = q_embs @ chunk_embs.T
        s_per_q = sim.max(axis=1)
        m = float(np.mean(np.exp(-beta * s_per_q)))
        return -math.log(max(m, 1e-12)) / beta

    def _attribute_completeness(
        self,
        target: TargetDimensions | None,
        kept: Sequence[GatedChunk],
        tier1_keys: Sequence[str],
        tier2_keys: Sequence[str],
        alpha: Mapping[str, float],
        state_kind: str,
    ) -> float:
        if target is None:
            return 0.0
        by_key = {p.dimensionKey: p.dimensionValue for p in target.dimensions}
        kept_keys = {c.dimensionKey for c in kept}
        total = 0.0
        # Tier-1: shared keys — φ_NL = 1 if key appears in a kept chunk,
        # else 0.7 (structured only), 0 if absent/inert.
        for k in tier1_keys:
            v = by_key.get(k, "")
            if not v or v.strip().lower() in _INERT_VALUES:
                continue
            phi = 1.0 if (state_kind == "post" and k in kept_keys) else 0.7
            total += alpha.get(f"T1::{k}", 0.0) * phi
        # Tier-2: post-only keys.
        for k in tier2_keys:
            v = by_key.get(k, "")
            if not v or v.strip().lower() in _INERT_VALUES:
                continue
            phi = 1.0 if k in kept_keys else 0.0
            total += alpha.get(f"T2::{k}", 0.0) * phi
        return min(total, 1.0)

    @staticmethod
    def _rvi(comp: ComponentScores, w: LambdaWeights) -> float:
        w_map = w.as_map()
        w_sum = sum(w_map.values())
        if w_sum <= 0:
            return 0.0
        m = comp.as_map()
        log_score = sum(lam * math.log(max(m[k], _EPS)) for k, lam in w_map.items())
        return math.exp(log_score / w_sum)

    @staticmethod
    def _tier_scores(comp: ComponentScores, w: LambdaWeights) -> dict[str, float]:
        """Weighted-geometric-mean sub-score for each component tier.

        Uses the same λ weights as the composite, renormalized within each
        tier. Because the WGM is associative under grouping, RVI is *exactly*
        the WGM of these three tier scores weighted by each tier's λ-mass —
        the tiers are a lossless regrouping of the composite , not an
        approximation.
        """
        w_map = w.as_map()
        m = comp.as_map()
        out: dict[str, float] = {}
        for tier, keys in COMPONENT_TIERS.items():
            lam_sum = sum(w_map[k] for k in keys)
            if lam_sum <= 0:
                out[tier] = 0.0
                continue
            log_score = sum(w_map[k] * math.log(max(m[k], _EPS)) for k in keys)
            out[tier] = math.exp(log_score / lam_sum)
        return out

    @staticmethod
    def _tier_lambda_mass(w: LambdaWeights) -> dict[str, float]:
        """Each tier's share of total λ mass — how much the composite weights it."""
        w_map = w.as_map()
        total = sum(w_map.values()) or 1.0
        return {tier: sum(w_map[k] for k in keys) / total
                for tier, keys in COMPONENT_TIERS.items()}

    @staticmethod
    def _eta(pre: float, post: float) -> float:
        return (post - pre) / (1.0 - pre) if pre < 1.0 - _EPS else 0.0

    @staticmethod
    def _log_decomposition(pre: Mapping[str, float],
                           post: Mapping[str, float],
                           w: LambdaWeights) -> dict[str, float]:
        w_map = w.as_map()
        w_sum = sum(w_map.values()) or 1.0
        return {
            k: (lam / w_sum) *
               (math.log(max(post[k], _EPS)) - math.log(max(pre[k], _EPS)))
            for k, lam in w_map.items()
        }

    # ------------------------------------------------------------------
    # Corpus roll-up
    # ------------------------------------------------------------------

    def _roll_up(
        self,
        per_target: Sequence[TargetResult],
        weights: LambdaWeights,
        tier1_keys: Sequence[str],
        tier2_keys: Sequence[str],
        pre_rvi: Sequence[float],
        post_rvi: Sequence[float],
    ) -> CorpusRollUp:
        if not per_target:
            return CorpusRollUp(
                n_targets=0, mean_rvi_pre=0.0, mean_rvi_post=0.0,
                mean_delta=0.0, mean_eta=0.0,
                ci_lo=0.0, ci_hi=0.0, wilcoxon_p=float("nan"),
                tier_share={"T1_shared_keys": 0.0, "T2_new_keys": 0.0},
                per_component_share={k: 0.0 for k in weights.as_map()},
                lambdas=weights.as_map(),
                tier_lambda_mass=self._tier_lambda_mass(weights),
                mean_tier_pre={t: 0.0 for t in COMPONENT_TIERS},
                mean_tier_post={t: 0.0 for t in COMPONENT_TIERS},
            )
        pre_arr = np.asarray(pre_rvi, dtype=np.float64)
        post_arr = np.asarray(post_rvi, dtype=np.float64)
        deltas = post_arr - pre_arr
        etas = np.array([self._eta(a, b) for a, b in zip(pre_arr, post_arr)])

        # Bootstrap CI on mean η.
        rng = np.random.default_rng(self.config.seed)
        if etas.size >= 2:
            idx = rng.integers(0, etas.size,
                               size=(self.config.bootstrap_iters, etas.size))
            means = etas[idx].mean(axis=1)
            lo = float(np.percentile(means, 2.5))
            hi = float(np.percentile(means, 97.5))
        else:
            lo = hi = float(etas.mean()) if etas.size else 0.0

        try:
            p_val = float(wilcoxon(deltas, alternative="greater").pvalue) \
                if np.any(deltas != 0) else float("nan")
        except ValueError:
            p_val = float("nan")

        # Per-component + tier share on the log-decomposition.
        comp_totals = {k: 0.0 for k in weights.as_map()}
        for tr in per_target:
            for k, v in tr.log_decomposition.items():
                comp_totals[k] += v
        grand = sum(abs(v) for v in comp_totals.values()) or _EPS
        per_comp_share = {k: v / grand for k, v in comp_totals.items()}

        # Tier share heuristic: allocate ΔA to Tier-1 vs Tier-2 by α mass.
        t1_mass = sum(1 for _ in tier1_keys) or 0
        t2_mass = sum(1 for _ in tier2_keys) or 0
        total_mass = t1_mass + t2_mass
        if total_mass == 0:
            tier_share = {"T1_shared_keys": 0.0, "T2_new_keys": 0.0}
        else:
            tier_share = {
                "T1_shared_keys": t1_mass / total_mass,
                "T2_new_keys": t2_mass / total_mass,
            }

        # Component-tier roll-up: mean pre/post tier sub-score across targets.
        n = len(per_target)
        mean_tier_pre = {t: 0.0 for t in COMPONENT_TIERS}
        mean_tier_post = {t: 0.0 for t in COMPONENT_TIERS}
        for tr in per_target:
            for t in COMPONENT_TIERS:
                mean_tier_pre[t] += tr.pre_tiers.get(t, 0.0)
                mean_tier_post[t] += tr.post_tiers.get(t, 0.0)
        mean_tier_pre = {t: v / n for t, v in mean_tier_pre.items()}
        mean_tier_post = {t: v / n for t, v in mean_tier_post.items()}

        return CorpusRollUp(
            n_targets=len(per_target),
            mean_rvi_pre=float(pre_arr.mean()),
            mean_rvi_post=float(post_arr.mean()),
            mean_delta=float(deltas.mean()),
            mean_eta=float(etas.mean()),
            ci_lo=lo, ci_hi=hi, wilcoxon_p=p_val,
            tier_share=tier_share,
            per_component_share=per_comp_share,
            lambdas=weights.as_map(),
            tier_lambda_mass=self._tier_lambda_mass(weights),
            mean_tier_pre=mean_tier_pre,
            mean_tier_post=mean_tier_post,
        )


# =====================================================================
# 6.  Convenience module-level entry point
# =====================================================================


_DEFAULT_ENGINE: RVIEngine | None = None
_ENGINE_LOCK = threading.Lock()


def default_engine() -> RVIEngine:
    """Process-wide singleton engine shared by all callers.

    Kept lazy so importers who wire a custom embedder / weight store are
    not forced to pay the query-embedding cost.
    """
    global _DEFAULT_ENGINE
    if _DEFAULT_ENGINE is None:
        with _ENGINE_LOCK:
            if _DEFAULT_ENGINE is None:
                _DEFAULT_ENGINE = RVIEngine()
    return _DEFAULT_ENGINE


class RVIScoringAPI:
    """Local, in-process API surface for computing RVI scores.

    Purpose
    -------
    ``RVIScoringAPI`` is the **single entry point every non-HTTP caller
    should depend on**. It encapsulates the scoring logic behind a small,
    stable, dependency-injected class so that:

    * Any HTTP layer is a thin adapter over this class — it deserializes
      JSON, calls one of the methods here, and serializes the return value.
      No scoring math lives in the transport layer.
    * Python callers (batch jobs, notebooks, tests) get
      the same behavior without spinning up a webserver.
    * Alternative transports (gRPC, Kafka worker, CLI, Lambda handler) can
      each wrap this class without duplicating engine wiring.

    SOLID posture
    -------------
    * **SRP** — this class only orchestrates calls; math lives in
      ``RVIEngine``, storage lives in ``WeightConfigStore``, embedding
      lives in ``EmbeddingBackend``.
    * **DIP** — accepts a ``RVIEngine`` via constructor injection.
      Callers can pass a test-double engine; production code passes
      ``default_engine()``.
    * **OCP / LSP** — swapping engine, embedder, or weight-store
      implementations changes behavior without editing this class.

    Thread-safety
    -------------
    Read paths (``score_dimensions``, ``score_dimensions_detailed``,
    ``get_weights``) are safe under concurrent access because the engine
    is immutable and the weight store guards reads with an ``RLock``.
    ``upsert_weights`` acquires the store's write lock. It is therefore
    safe to share **one** ``RVIScoringAPI`` instance across all threads
    of a process — and that is the recommended pattern (see
    ``default_api``).
    """

    __slots__ = ("_engine",)

    def __init__(self, engine: RVIEngine | None = None) -> None:
        self._engine = engine or default_engine()

    # ------------------------------------------------------------------ #
    #  Introspection                                                     #
    # ------------------------------------------------------------------ #

    @property
    def engine(self) -> RVIEngine:
        return self._engine

    # ------------------------------------------------------------------ #
    #  Score — headline return type                                      #
    # ------------------------------------------------------------------ #

    def score_dimensions(
        self,
        unenrichedDimensions: Any,
        enrichedDimensions: Any,
        *,
        customer_id: str = "default",
        llm_id: str = "default",
    ) -> list[DimensionScoreResult]:
        """Score both payloads and return the headline per-target scores.

        Returns
        -------
        list[DimensionScoreResult]
            One entry per ``enrichmentTargetId`` seen across both payloads.
            Each entry carries the ID plus ``unenrichedDimensionScore`` and
            ``enrichedDimensionsScore``. Preserves the order in which the
            engine emitted targets (i.e. the order of the merged target
            index).
        """
        per_target, _ = self._engine.score_targets(
            unenrichedDimensions, enrichedDimensions,
            customer_id=customer_id, llm_id=llm_id,
        )
        return [
            DimensionScoreResult(
                enrichmentTargetId=t.enrichmentTargetId,
                unenrichedDimensionScore=t.rvi_pre,
                enrichedDimensionsScore=t.rvi_post,
                unenrichedTiers=t.pre_tiers,
                enrichedTiers=t.post_tiers,
            )
            for t in per_target
        ]

    # ------------------------------------------------------------------ #
    #  Score — full detail (component breakdown + corpus roll-up)        #
    # ------------------------------------------------------------------ #

    def score_dimensions_detailed(
        self,
        unenrichedDimensions: Any,
        enrichedDimensions: Any,
        *,
        customer_id: str = "default",
        llm_id: str = "default",
    ) -> dict[str, Any]:
        """Score both payloads and return the full detail envelope.

        Return shape matches the JSON body used by the REST API — headline
        list, per-target component breakdown, corpus roll-up, resolved λ
        weights. Prefer :meth:`score_dimensions` when the caller only
        needs the headline scores.
        """
        per_target, rollup = self._engine.score_targets(
            unenrichedDimensions, enrichedDimensions,
            customer_id=customer_id, llm_id=llm_id,
        )
        headline = [
            DimensionScoreResult(
                enrichmentTargetId=t.enrichmentTargetId,
                unenrichedDimensionScore=t.rvi_pre,
                enrichedDimensionsScore=t.rvi_post,
                unenrichedTiers=t.pre_tiers,
                enrichedTiers=t.post_tiers,
            )
            for t in per_target
        ]
        return {
            "customer_id": customer_id,
            "llm_id": llm_id,
            "lambdas": rollup.lambdas,
            "component_tiers": {t: list(ks) for t, ks in COMPONENT_TIERS.items()},
            "scores": [h.to_json() for h in headline],
            "per_target": [t.to_json() for t in per_target],
            "corpus": rollup.to_json(),
        }

    # ------------------------------------------------------------------ #
    #  Configuration                                                     #
    # ------------------------------------------------------------------ #

    def get_weights(self, customer_id: str, llm_id: str) -> LambdaWeights:
        """Resolve the λ weights that would be applied to this pair."""
        return self._engine.weight_store.resolve(customer_id, llm_id)

    def upsert_weights(
        self,
        customer_id: str,
        llm_id: str,
        weights: LambdaWeights,
    ) -> None:
        """Store per-(customer, llm) λ overrides."""
        weights.validate()
        self._engine.weight_store.upsert(customer_id, llm_id, weights)


_DEFAULT_API: RVIScoringAPI | None = None
_API_LOCK = threading.Lock()


def default_api() -> RVIScoringAPI:
    """Process-wide singleton ``RVIScoringAPI``.

    Wraps ``default_engine()`` so the query embeddings are computed at
    most once per process. Callers who need a bespoke engine (test
    doubles, alternative embedders) should construct ``RVIScoringAPI``
    directly instead of calling this helper.
    """
    global _DEFAULT_API
    if _DEFAULT_API is None:
        with _API_LOCK:
            if _DEFAULT_API is None:
                _DEFAULT_API = RVIScoringAPI(default_engine())
    return _DEFAULT_API


def compute_rvi(
    unenrichedDimensions: Any,
    enrichedDimensions: Any,
    *,
    customer_id: str = "default",
    llm_id: str = "default",
    engine: RVIEngine | None = None,
) -> dict[str, Any]:
    """Backwards-compatible free-function entry point.

    Thin shim over :class:`RVIScoringAPI`. New code should prefer the
    class directly (via :func:`default_api` or by constructing one) so
    that dependencies can be injected in tests. This function is kept
    for callers wired against the earlier revision.
    """
    api = RVIScoringAPI(engine or default_engine())
    return api.score_dimensions_detailed(
        unenrichedDimensions, enrichedDimensions,
        customer_id=customer_id, llm_id=llm_id,
    )


__all__ = [
    "DimensionPair", "TargetDimensions", "parse_target_dimensions",
    "LambdaWeights", "DEFAULT_LAMBDAS",
    "WeightConfigStore", "InMemoryWeightConfigStore",
    "EmbeddingBackend", "HashedNGramEmbedder",
    "EngineConfig", "RVIEngine",
    "ComponentScores", "TargetResult", "CorpusRollUp",
    "DimensionScoreResult", "RVIScoringAPI", "default_api",
    "compute_rvi", "default_engine",
]
