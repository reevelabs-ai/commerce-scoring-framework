"""RVI — Retrieval Visibility Index, PAIRED. Wraps ``algorithms.rvi.RVIScoringAPI``.

RVI freezes one dimension universe from PRE ∪ POST per item (tier-1 = keys in
both, tier-2 = POST-only keys), so it must see both views in one call. Items
with only one view are scored self-paired (that view on both sides).

Options: ``api`` (an injected RVIScoringAPI/engine), ``intents`` (list of
``[query, audience]`` — your own intent bank), ``customer_id``, ``llm_id``,
``gate_warn_share``.
"""
from __future__ import annotations

from typing import List

from ..metric import ItemScore, MetricAdapter, MetricContext, MetricKind, Mode
from ..registry import register_metric
from ..subject import Phase


def _gate_details(t) -> dict:
    if not t:
        return {}
    return {"kept_chunks": t.kept_chunks, "dropped_chunks": t.dropped_chunks,
            "drop_reasons": dict(t.drop_reasons),
            "pre_components": {k: round(v, 4) for k, v in t.pre.as_map().items()},
            "post_components": {k: round(v, 4) for k, v in t.post.as_map().items()}}


_ENGINES: dict = {}   # intent bank -> API; the query embeddings are built once


@register_metric()
class RVIMetric(MetricAdapter):
    key = "rvi"
    label = "Retrieval Visibility Index"
    kind = MetricKind.PAIRED
    scale = 1.0
    required_phases = frozenset({Phase.PRE, Phase.POST})
    supports_self_paired = True

    def _api(self, ctx: MetricContext):
        api = self.opt(ctx, "api")
        if api is not None:
            return api
        intents = self.opt(ctx, "intents")
        if intents:
            from ...algorithms.rvi import EngineConfig, RVIEngine, RVIScoringAPI
            key = tuple((str(q), str(a)) for q, a in intents)
            if key not in _ENGINES:
                if len(_ENGINES) >= 16:
                    _ENGINES.clear()
                _ENGINES[key] = RVIScoringAPI(RVIEngine(config=EngineConfig(intents=key)))
            return _ENGINES[key]
        from ...algorithms.rvi import default_api
        return default_api()

    @staticmethod
    def _score(api, un, en, kw):
        """Headline results + per-target gate detail (when the API exposes it)."""
        engine = getattr(api, "_engine", api)   # RVIScoringAPI wraps the engine
        if hasattr(engine, "score_targets"):
            from ...algorithms.rvi import DimensionScoreResult
            # Same call score_dimensions makes internally, keeping the gate detail.
            targets, _ = engine.score_targets(un, en, **kw)
            heads = [DimensionScoreResult(t.enrichmentTargetId, t.rvi_pre, t.rvi_post,
                                          t.pre_tiers, t.post_tiers) for t in targets]
            return heads, {t.enrichmentTargetId: t for t in targets}
        return api.score_dimensions(un, en, **kw), {}

    def _warn_gate(self, ctx: MetricContext, targets) -> None:
        kept = dropped = dup = 0
        for t in targets:
            kept += t.kept_chunks
            dropped += t.dropped_chunks
            dup += t.drop_reasons.get("duplicate_of_siblings", 0)
        total = kept + dropped
        if total and dup / total > float(self.opt(ctx, "gate_warn_share", 0.5)):
            ctx.warn(f"sibling gate dropped {dup}/{total} POST chunks "
                     f"({100 * dup / total:.0f}%) as duplicate_of_siblings — enrichment "
                     "is largely templated across this batch; RVI post is corpus-relative")

    def compute(self, ctx: MetricContext) -> List[ItemScore]:
        api = self._api(ctx)
        kw = dict(customer_id=self.opt(ctx, "customer_id", "default"),
                  llm_id=self.opt(ctx, "llm_id", "default"))
        paired, singles = [], []
        for p in ctx.pairs:
            pre = p.pre if Phase.PRE in ctx.phases else None
            post = p.post if Phase.POST in ctx.phases else None
            if pre is not None and post is not None:
                paired.append((pre, post))
            elif pre is not None or post is not None:
                singles.append(pre or post)

        out: List[ItemScore] = []
        if paired:
            heads, per = self._score(api, [a.payload() for a, _ in paired],
                                     [b.payload() for _, b in paired], kw)
            for r in heads:
                t = per.get(r.enrichmentTargetId, {})
                out.append(ItemScore(
                    r.enrichmentTargetId, self.key, pre=r.unenrichedDimensionScore,
                    post=r.enrichedDimensionsScore, mode=Mode.PAIRED, scale=self.scale,
                    details={"pre_tiers": r.unenrichedTiers, "post_tiers": r.enrichedTiers,
                             **_gate_details(t)}))
            self._warn_gate(ctx, per.values())
        if singles:
            payload = [s.payload() for s in singles]
            phase_of = {s.subject_id: s.phase for s in singles}
            heads, _ = self._score(api, payload, payload, kw)
            for r in heads:
                ph = phase_of[r.enrichmentTargetId]
                s = ItemScore(r.enrichmentTargetId, self.key, mode=Mode.SELF_PAIRED,
                              scale=self.scale,
                              details={f"{ph.value.lower()}_tiers": r.enrichedTiers})
                setattr(s, ph.value.lower(), r.enrichedDimensionsScore)
                out.append(s)
            ctx.warn(f"{len(singles)} item(s) scored SELF_PAIRED (single phase); "
                     "not comparable with paired RVI")
        return out
