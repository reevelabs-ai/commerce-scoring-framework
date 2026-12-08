"""QAI evidence serialisation, answerability scorers and aggregation.

Scorers implement ``AnswerabilityScorer.score(question, evidence) -> [0, 1]``:

* ``EmbeddingAnswerabilityScorer`` — max cosine between the question and the
  evidence units (offline, deterministic; the default);
* ``NLIAnswerabilityScorer`` — entailment probability from a cross-encoder
  (needs the ``llm`` extra: transformers + torch);
* ``LLMJudgeAnswerabilityScorer`` — an LLM grades whether the evidence answers
  the question (any llama-index LLM).
"""
from __future__ import annotations

import re
from typing import Protocol, Sequence

import numpy as np


def to_evidence_units(dimensions: list[dict]) -> list[str]:
    """One dimensionValue -> one evidence unit; long values are sentence-split
    so a single blob does not dominate the max-similarity."""
    units: list[str] = []
    for d in dimensions:
        val = (d.get("dimensionValue") or "").strip()
        key = (d.get("dimensionKey") or "").strip()
        if not val:
            continue
        for part in re.split(r"(?<=[.!?;])\s+", val):
            part = part.strip()
            if part:
                units.append(f"{key}: {part}" if key else part)
    return units


class AnswerabilityScorer(Protocol):
    """score(question, evidence) -> float in [0, 1]."""
    def score(self, question: str, evidence: Sequence[str]) -> float: ...


class EmbeddingAnswerabilityScorer:
    """(E) ans(q, A) = max_j cos(E(q), E(a_j)), clamped to [0, 1].

    Reuses any RVI EmbeddingBackend (embed() returns L2-normalized rows), so
    cosine is a plain dot product. Deterministic, offline, no GPU.
    """
    def __init__(self, embedder):
        self.embedder = embedder

    def score(self, question: str, evidence: Sequence[str]) -> float:
        if not evidence:
            return 0.0
        qv = self.embedder.embed([question])          # (1, D)
        ev = self.embedder.embed(list(evidence))      # (m, D)
        sims = (ev @ qv.T).ravel()                    # cosine, rows already normed
        return float(np.clip(sims.max(), 0.0, 1.0))


class NLIAnswerabilityScorer:
    """(N) ans(q, A) = max_j P(entailment | premise=a_j, hypothesis=q).

    Mirrors RAGAS Faithfulness-with-HHEM. Any NLI cross-encoder works; swap in
    Vectara HHEM-2.1-Open for the faithfulness-grade variant.
    """
    def __init__(self, model_name: str = "cross-encoder/nli-deberta-v3-base",
                 entail_idx: int = 1):
        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer
        self._torch = torch
        self.tok = AutoTokenizer.from_pretrained(model_name)
        self.model = AutoModelForSequenceClassification.from_pretrained(model_name).eval()
        self.entail_idx = entail_idx   # label order is model-specific — verify it

    def score(self, question: str, evidence: Sequence[str]) -> float:
        best = 0.0
        for e in evidence:
            x = self.tok(e, question, return_tensors="pt",
                         truncation=True, max_length=512)
            with self._torch.no_grad():
                logits = self.model(**x).logits
            p = self._torch.softmax(logits, dim=-1)[0, self.entail_idx].item()
            best = max(best, float(p))
        return best


class LLMJudgeAnswerabilityScorer:
    """(J) ans(q, A) in [0, 1]: fraction of the question's info-need the evidence
    covers, judged by the same self-hosted LlamaIndex LLM (DeepEval-style)."""
    def __init__(self, llm):
        self.llm = llm

    def score(self, question: str, evidence: Sequence[str]) -> float:
        from llama_index.core.llms import ChatMessage
        ctx = "\n".join(f"- {e}" for e in evidence) or "(no attributes)"
        prompt = (
            "Judge whether the PRODUCT ATTRIBUTES can answer the shopper QUESTION.\n"
            "Reply with ONLY a number in [0,1]: 1.0 = fully answerable from the "
            "attributes alone, 0.0 = not at all, partial in between.\n\n"
            f"QUESTION: {question}\n\nATTRIBUTES:\n{ctx}\n\nSCORE:"
        )
        resp = str(self.llm.chat([ChatMessage(role="user", content=prompt)]))
        m = re.search(r"[01](?:\.\d+)?", resp)
        return float(min(1.0, max(0.0, float(m.group())))) if m else 0.0


# ---------------------------------------------------------------------
#  Per-product aggregation:  QAI (soft), AQR (binarized), and lift
# ---------------------------------------------------------------------
def product_answerability(questions, evidence: Sequence[str],
                          scorer: AnswerabilityScorer, tau: float = 0.6) -> dict:
    r"""QAI = sum_q w_q * ans(q, A);  AQR = sum_q w_q * 1[ans(q, A) >= tau]."""
    per_q, qai, aqr = [], 0.0, 0.0
    for q in questions:
        a = scorer.score(q.text, evidence)
        per_q.append((q, a))
        qai += q.weight * a
        aqr += q.weight * (1.0 if a >= tau else 0.0)
    return {"qai": qai, "aqr": aqr, "per_question": per_q}
