"""Synthetic shopper-question generation for QAI, with a configurable LLM.

``build_llm(LLMConfig(...))`` returns a llama-index LLM for a self-hosted
OpenAI-compatible endpoint, the Hugging Face Inference API, or a local
Hugging Face model; ``generate_questions(criteria, llm)`` asks it for a
weighted question set for one category. Needs the ``llm`` extra::

    pip install "commerce-scoring-framework[llm]"
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from enum import Enum


class HFModel(str, Enum):
    """Self-hostable open-weight question-generation models, by config key."""
    GEMMA_3_4B_IT      = "google/gemma-3-4b-it"
    LLAMA_3_2_3B       = "meta-llama/Llama-3.2-3B-Instruct"
    QWEN_2_5_CODER_7B  = "Qwen/Qwen2.5-Coder-7B-Instruct"
    QWEN_2_5_CODER_14B = "Qwen/Qwen2.5-Coder-14B-Instruct"


# Safe default context windows (tokens). Qwen2.5-Coder is 131K-capable but its
# packaged config.json defaults to 32K — we honor that default and let callers
# raise it via LLMConfig.context_window (with YaRN rope_scaling on the server).
CONTEXT_WINDOW = {
    HFModel.GEMMA_3_4B_IT:      128_000,
    HFModel.LLAMA_3_2_3B:       128_000,
    HFModel.QWEN_2_5_CODER_7B:   32_768,
    HFModel.QWEN_2_5_CODER_14B:  32_768,
}


@dataclass(frozen=True)
class LLMConfig:
    """Everything build_llm() needs to bind to your hosted model."""
    model: HFModel = HFModel.QWEN_2_5_CODER_7B
    backend: str = "endpoint"                        # "endpoint" | "local" | "hf_api"
    endpoint_base: str = "http://localhost:8000/v1"  # your vLLM/TGI OpenAI-compatible URL
    api_key: str = "EMPTY"                            # vLLM ignores it; keep non-empty
    served_model: str | None = None                   # name the server exposes (Ollama tag / Azure --served-model-name); None -> model.value
    hf_token: str | None = None
    temperature: float = 0.7
    max_new_tokens: int = 1024
    context_window: int | None = None                # None -> CONTEXT_WINDOW[model]
    device_map: str = "auto"                          # local backend only


def build_llm(cfg: LLMConfig):
    """Return a LlamaIndex LLM bound to a self-hosted or hosted model.

    Heavy deps are imported lazily so the rest of this module (and the
    offline use) runs even when transformers/torch are not installed.
    """
    model_id = cfg.model.value
    # The name the *server* advertises. Ollama serves under short tags
    # (qwen2.5-coder:7b) and Azure/vLLM under whatever --served-model-name you
    # chose; both differ from the HF repo id. served_model lets one client aim
    # at a laptop or the cloud by changing config, not code.
    served = cfg.served_model or model_id
    ctx = cfg.context_window or CONTEXT_WINDOW[cfg.model]

    if cfg.backend == "endpoint":
        # vLLM / TGI / Ollama expose an OpenAI-compatible /v1 endpoint. This is
        # the recommended self-hosted path: serve the model once, every scorer
        # process is a thin stateless client.
        from llama_index.llms.openai_like import OpenAILike
        return OpenAILike(
            model=served, api_base=cfg.endpoint_base, api_key=cfg.api_key,
            is_chat_model=True, context_window=ctx,
            temperature=cfg.temperature, max_tokens=cfg.max_new_tokens,
            timeout=120.0,
        )

    if cfg.backend == "hf_api":
        # A self-hosted TGI behind the HF Inference client, or HF's hosted API.
        from llama_index.llms.huggingface_api import HuggingFaceInferenceAPI
        return HuggingFaceInferenceAPI(
            model_name=served, token=cfg.hf_token,
            temperature=cfg.temperature, num_output=cfg.max_new_tokens,
        )

    # backend == "local": run the transformer in-process.
    from llama_index.core import set_global_tokenizer
    from llama_index.llms.huggingface import HuggingFaceLLM
    from transformers import AutoTokenizer

    # Keep LlamaIndex token accounting aligned with the actual model tokenizer.
    set_global_tokenizer(AutoTokenizer.from_pretrained(model_id).encode)
    return HuggingFaceLLM(
        model_name=model_id, tokenizer_name=model_id,
        context_window=ctx, max_new_tokens=cfg.max_new_tokens,
        generate_kwargs={"temperature": cfg.temperature,
                         "do_sample": cfg.temperature > 0},
        device_map=cfg.device_map, is_chat_model=True,
        # Gemma-3 / Llama-3.2 / Qwen2.5 are instruction-tuned and REQUIRE a chat
        # template. HuggingFaceLLM applies the tokenizer's template for .chat();
        # we always call .chat() below, so the template is honored.
    )


# ---------------------------------------------------------------------
#  Criteria + generated-question data objects
# ---------------------------------------------------------------------
@dataclass
class QuestionGenerationCriteria:
    """Drives synthetic-question generation for a product *category*."""
    business_domain: str
    product_category: str
    product_subcategory: str = ""
    question_context_tags: list[str] = field(default_factory=list)
    n_questions: int = 12
    channel_mix: dict[str, float] = field(
        default_factory=lambda: {"search": 0.5, "agent": 0.5})

    def key(self) -> str:
        return f"{self.business_domain}/{self.product_category}/{self.product_subcategory}"


@dataclass(frozen=True)
class SyntheticQuestion:
    text: str
    tag: str            # which context tag this question probes
    channel: str        # "search" | "agent"
    weight: float       # query prior; the set sums to 1.0


_PROMPT = """You generate the questions REAL shoppers ask about a product category, \
both as SEARCH queries and as spoken UTTERANCES to a shopping assistant/agent.

Business domain: {domain}
Product category: {category}
Product subcategory: {subcategory}
Intent facets to cover (spread questions across these): {tags}

Produce exactly {n} questions. Cover every facet at least once. Mix short search \
queries and natural agent utterances roughly {search_pct}% / {agent_pct}%.

Return ONLY a JSON array, no prose. Each element:
  {{"question": "...", "tag": "<one of the facets>", "channel": "search" | "agent"}}"""


def generate_questions(criteria: QuestionGenerationCriteria, llm) -> list[SyntheticQuestion]:
    """Ask the configured LLM for a category-appropriate question set."""
    from llama_index.core.llms import ChatMessage

    tags = criteria.question_context_tags or ["general"]
    prompt = _PROMPT.format(
        domain=criteria.business_domain,
        category=criteria.product_category,
        subcategory=criteria.product_subcategory or "(none)",
        tags=", ".join(tags), n=criteria.n_questions,
        search_pct=int(100 * criteria.channel_mix.get("search", 0.5)),
        agent_pct=int(100 * criteria.channel_mix.get("agent", 0.5)),
    )
    resp = llm.chat([ChatMessage(role="user", content=prompt)])
    raw = _parse_json_array(str(resp))
    return _weight_questions(raw, tags, criteria.n_questions)


def _parse_json_array(text: str) -> list[dict]:
    """Robustly pull the first JSON array out of a chat response."""
    m = re.search(r"\[.*\]", text, re.DOTALL)
    if m:
        try:
            return [d for d in json.loads(m.group()) if isinstance(d, dict)]
        except json.JSONDecodeError:
            pass
    # Fallback: one question per non-empty line.
    return [{"question": ln.strip(" -*\t"), "tag": "general", "channel": "search"}
            for ln in text.splitlines() if len(ln.strip()) > 8]


def _weight_questions(raw, tags, n) -> list[SyntheticQuestion]:
    """Assign query priors: equal mass per facet, split evenly within a facet."""
    from collections import defaultdict
    by_tag: dict[str, list[dict]] = defaultdict(list)
    for d in raw[:n]:
        tag = d.get("tag") if d.get("tag") in tags else tags[0]
        by_tag[tag].append(d)
    if not by_tag:
        return []
    per_tag_mass = 1.0 / len(by_tag)
    out: list[SyntheticQuestion] = []
    for tag, items in by_tag.items():
        w = per_tag_mass / len(items)
        for d in items:
            out.append(SyntheticQuestion(
                text=str(d.get("question", "")).strip(),
                tag=tag, channel=d.get("channel", "search"), weight=w))
    return [q for q in out if q.text]
