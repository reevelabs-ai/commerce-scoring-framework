"""QAI — Question Answerability Index: the entry point and the corpus roll-up.

For each product, a weighted synthetic question set ``Q`` (one per category)
is answered from the product's evidence before and after enrichment::

    QAI(p)  = Σ_q w_q · ans(q, evidence(p))
    AQR(p)  = Σ_q w_q · 1[ans(q, evidence(p)) ≥ τ]      (answerable-question rate)
    ΔQAI    = QAI_post − QAI_pre,   η = ΔQAI / (1 − QAI_pre)

Questions come from an LLM when one is wired in (``qai_questions``), else from
an offline template bank. ``ans`` is pluggable (``qai_scorers``): embedding
grounding (default, offline), NLI entailment, or an LLM judge. The roll-up
reports the mean lift with a bootstrap CI and a Wilcoxon signed-rank p-value.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

import numpy as np

from .qai_scorers import EmbeddingAnswerabilityScorer, product_answerability, to_evidence_units


@dataclass(frozen=True)
class QuestionAnswerabilityResult:
    """Public result contract — mirrors the RVI DimensionScoreResult."""
    enrichmentTargetId: str
    business_domain: str
    product_category: str
    product_subcategory: str
    qai_pre: float                    # A(p, pre)
    qai_post: float                   # A(p, post)
    delta_qai: float                  # Answerability Lift  ΔA
    eta_answerability: float          # normalised gain  (A+ - A-)/(1 - A-)
    aqr_pre: float
    aqr_post: float
    n_questions: int
    top_unlocked: list                # [(question, ans+ - ans-), ...] top 5


class QuestionAnswerabilityAPI:
    """SQuAP entry point. Same two-payload input as RVIScoringAPI.score_dimensions:
    pass the unenriched and enriched dimension bags plus a criteria object; get
    back per-product answerability before/after and the lift."""

    def __init__(self, embedder=None):
        # Default: deterministic offline embedder — runs with no GPU or model.
        if embedder is None:
            try:
                from .rvi import HashedNGramEmbedder  # reuse RVI backend
                embedder = HashedNGramEmbedder(dim=256, n=4)
            except ImportError:
                embedder = _TinyEmbedder(dim=256, n=4)        # self-contained fallback
        self.default_embedder = embedder

    def score_answerability(self, unenrichedDimensions, enrichedDimensions,
                            criteria, *, scorer=None, llm=None,
                            tau: float = 0.6) -> list[QuestionAnswerabilityResult]:
        # 1. Synthetic questions once per criteria (LLM if wired, else offline bank).
        if llm is not None:
            from .qai_questions import generate_questions
            questions = generate_questions(criteria, llm)
        else:
            questions = _fallback_questions(criteria)

        # 2. Scorer defaults to embedding grounding (E).
        scorer = scorer or EmbeddingAnswerabilityScorer(self.default_embedder)

        pre_by_id = {d["enrichmentTargetId"]: d["dimensions"] for d in unenrichedDimensions}
        post_by_id = {d["enrichmentTargetId"]: d["dimensions"] for d in enrichedDimensions}

        results: list[QuestionAnswerabilityResult] = []
        for tid, post_dims in post_by_id.items():
            pre_ev = to_evidence_units(pre_by_id.get(tid, []))
            post_ev = to_evidence_units(post_dims)
            pre = product_answerability(questions, pre_ev, scorer, tau)
            post = product_answerability(questions, post_ev, scorer, tau)

            unlocked = sorted(
                ((qp.text, ap - a0)
                 for (q0, a0), (qp, ap) in zip(pre["per_question"], post["per_question"])),
                key=lambda x: -x[1])[:5]

            a0, ap = pre["qai"], post["qai"]
            results.append(QuestionAnswerabilityResult(
                enrichmentTargetId=tid,
                business_domain=criteria.business_domain,
                product_category=criteria.product_category,
                product_subcategory=criteria.product_subcategory,
                qai_pre=round(a0, 4), qai_post=round(ap, 4),
                delta_qai=round(ap - a0, 4),
                eta_answerability=round((ap - a0) / (1 - a0), 4) if a0 < 1 else 0.0,
                aqr_pre=round(pre["aqr"], 4), aqr_post=round(post["aqr"], 4),
                n_questions=len(questions),
                top_unlocked=[(t, round(dv, 4)) for t, dv in unlocked],
            ))
        return results


def aggregate_answerability_gain(
        results, levels=("business_domain", "product_category", "product_subcategory"),
        weights: dict | None = None) -> list[dict]:
    """Domain Answerability Gain rolled up the taxonomy, with CI + Wilcoxon."""
    groups: dict[tuple, list] = defaultdict(list)
    for r in results:
        groups[tuple(getattr(r, lv) for lv in levels)].append(r)

    out = []
    for key, rs in sorted(groups.items()):
        w = np.array([(weights or {}).get(r.enrichmentTargetId, 1.0) for r in rs])
        pre = np.array([r.qai_pre for r in rs], dtype=float)
        post = np.array([r.qai_post for r in rs], dtype=float)
        delta = post - pre
        dag = float(np.average(delta, weights=w))
        out.append({
            "level": dict(zip(levels, key)),
            "n_products": len(rs),
            "mean_qai_pre": round(float(pre.mean()), 4),
            "mean_qai_post": round(float(post.mean()), 4),
            "domain_answerability_gain": round(dag, 4),   # DAG(G)
            "ci95": [round(c, 4) for c in _bootstrap_ci(delta)],
            "wilcoxon_p": _wilcoxon(post, pre),
        })
    return out


# ---------- significance helpers (scipy optional) ----------
def _bootstrap_ci(x, n_boot: int = 2000, alpha: float = 0.05) -> tuple[float, float]:
    x = np.asarray(x, dtype=float)
    if x.size == 0:
        return (0.0, 0.0)
    rng = np.random.default_rng(0)
    means = x[rng.integers(0, x.size, size=(n_boot, x.size))].mean(axis=1)
    return (float(np.quantile(means, alpha / 2)),
            float(np.quantile(means, 1 - alpha / 2)))


def _wilcoxon(post, pre) -> float | None:
    try:
        from scipy.stats import wilcoxon
        if np.allclose(post, pre):
            return 1.0
        return float(wilcoxon(post, pre).pvalue)
    except Exception:
        return None   # scipy not installed / degenerate input


# ---------- offline fallbacks (so this runs with no model installed) ----------
class _TinyEmbedder:
    """Minimal hashed-n-gram embedder — identical idea to HashedNGramEmbedder."""
    def __init__(self, dim: int = 256, n: int = 4):
        self.dim, self.n = dim, n

    def embed(self, texts):
        import hashlib
        import re
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for i, t in enumerate(texts):
            s = re.sub(r"\s+", " ", (t or "").lower()).strip()
            for j in range(len(s) - self.n + 1):
                h = hashlib.blake2b(s[j:j + self.n].encode(), digest_size=4).digest()
                out[i, int.from_bytes(h, "little") % self.dim] += 1.0
            nrm = float(np.linalg.norm(out[i]))
            if nrm > 0:
                out[i] /= nrm
        return out


def _fallback_questions(criteria):
    """Template question bank used when no LLM is wired — keeps scoring runnable offline."""
    from .qai_questions import SyntheticQuestion
    tags = criteria.question_context_tags or ["general"]
    templates = {
        "material":       "what is the {cat} made of",
        "sizing-fit":     "what size is this {cat} and how does it fit",
        "care":           "how do I care for and clean this {cat}",
        "gifting":        "is this {cat} a good gift and how is it packaged",
        "compatibility":  "what does this {cat} work with or hold",
        "sustainability": "is this {cat} sustainable or made from recycled material",
        "general":        "tell me about this {cat}",
    }
    out, w = [], 1.0 / max(1, len(tags))
    for tag in tags:
        q = templates.get(tag, templates["general"]).format(cat=criteria.product_category)
        out.append(SyntheticQuestion(text=q, tag=tag, channel="search", weight=w))
    return out
