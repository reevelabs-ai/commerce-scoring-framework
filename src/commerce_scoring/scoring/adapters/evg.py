"""EVG — Expected Visibility Gain, PREDICTIVE. Wraps ``algorithms.evg``.

Reads the PRE subject only and forecasts the post-enrichment RVI:
``EVG = η̂ · max(C(seg) − RVI_pre, 0)``, ``RVI_post_hat = RVI_pre + EVG``.

* RVI_pre basis: the *observed* paired RVI pre of the same run when RVI is
  selected (soft dependency ``uses=("rvi",)``), else the cold-start
  ``estimate_rvi_pre`` from raw fields.
* Back-test: when the run also has an observed RVI post, the realised lift and
  the forecast error are reported next to the forecast.

The raw fields are the PRE subject's canonical dimensions, weighted by
``algorithms.evg.FIELD_WEIGHTS`` (name, breadcrumbs, material, ...) unless the
``field_weights`` option supplies a catalog-specific map. Route B (learned
capture model) is used when a fitted ``capture`` is passed.

Options: ``ceilings`` ({segment: C}), ``capture``, ``use_observed_rvi``,
``field_weights``.
"""
from __future__ import annotations

from typing import List

from ..metric import ItemScore, MetricAdapter, MetricContext, MetricKind, Mode
from ..registry import register_metric
from ..subject import Phase


@register_metric()
class EVGMetric(MetricAdapter):
    key = "evg"
    label = "Expected Visibility Gain"
    kind = MetricKind.PREDICTIVE
    scale = 1.0
    required_phases = frozenset({Phase.PRE})
    uses = ("rvi",)

    def compute(self, ctx: MetricContext) -> List[ItemScore]:
        from ...algorithms.evg import (
            FIELD_WEIGHTS,
            RawProduct,
            estimate_rvi_pre,
            expected_visibility_gain,
        )
        ceilings = self.opt(ctx, "ceilings")
        capture = self.opt(ctx, "capture")
        use_observed = bool(self.opt(ctx, "use_observed_rvi", True))
        weights = dict(self.opt(ctx, "field_weights") or FIELD_WEIGHTS)
        rvi = ctx.upstream.get("rvi", {})

        out: List[ItemScore] = []
        for subj in ctx.subjects(Phase.PRE):
            dmap = subj.dimension_map()
            rp = RawProduct(pid=subj.subject_id, segment=subj.segment,
                            fields={k: dmap.get(k) for k in weights}, rvi_pre=0.0,
                            field_weights=weights)
            obs = rvi.get(subj.subject_id)
            if use_observed and obs is not None and obs.pre is not None and obs.mode == Mode.PAIRED:
                rp.rvi_pre, basis = float(obs.pre), "observed_rvi"
            else:
                rp.rvi_pre, basis = float(estimate_rvi_pre(rp)), "estimated"
            r = expected_visibility_gain(rp, ceilings=ceilings, capture=capture)
            details = {"rvi_pre": r["rvi_pre"], "rvi_pre_basis": basis,
                       "ceiling": r["ceiling"], "gap_to_ceiling": r["gap_to_ceiling"],
                       "capture_fraction": r["capture_fraction"],
                       "action_tier": r["action_tier"],
                       "route": "B" if capture is not None else "A"}
            if obs is not None and obs.post is not None and obs.mode == Mode.PAIRED:
                details["rvi_post_observed"] = round(obs.post, 4)
                details["realized_lift"] = round(obs.post - obs.pre, 4)
                details["forecast_error"] = round(r["rvi_post_predicted"] - obs.post, 4)
            out.append(ItemScore(subj.subject_id, self.key, pre=r["EVG"],
                                 predicted_post=r["rvi_post_predicted"],
                                 mode=Mode.PREDICTIVE, scale=self.scale, details=details))
        return out
