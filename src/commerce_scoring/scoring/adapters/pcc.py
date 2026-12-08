"""PCC — Persuasion Cue Coverage, STATE (0–100), scored on PRE and on POST.

Math lives in ``algorithms.pcc``. A dimension is routed to a tier by the
explicit ``section_tiers`` option (section code -> tier) first, then by the
tier keyword lists. Because the PRE view is a first-class subject, PCC has a
"before enrichment" value as well as an "after" one.

Options: ``tiers`` ({tier: {"weight": w, "keywords": [...]}}), ``weights``
({tier: w}), ``section_tiers`` ({section_code: tier}).
"""
from __future__ import annotations

from ...algorithms.pcc import persuasion_cue_coverage, route, tier_activation, tiers_from_options
from ..metric import MetricContext, StateMetric
from ..registry import register_metric
from ..subject import ScoringSubject

__all__ = ["PCCMetric", "tier_activation"]


@register_metric()
class PCCMetric(StateMetric):
    key = "pcc"
    label = "Persuasion Cue Coverage"
    scale = 100.0

    def score_subject(self, subject: ScoringSubject, ctx: MetricContext):
        tiers, weights = tiers_from_options(self.opt(ctx, "tiers"), self.opt(ctx, "weights"))
        inputs, unmapped = route(subject.dimensions, tiers,
                                 explicit=self.opt(ctx, "section_tiers") or {},
                                 key_alias={s.heading: s.code for s in subject.sections})
        pcc, raw = persuasion_cue_coverage(inputs, weights)
        return round(pcc, 2), {
            "tiers": {t: round(x, 4) for t, x in raw.items()},
            "tier_inputs": {t: len(v) for t, v in inputs.items()},
            "missing_tiers": [t for t, v in inputs.items() if not v],
            "unmapped_dimensions": len(unmapped),
        }
