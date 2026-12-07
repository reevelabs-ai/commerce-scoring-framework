"""Scoring-module tests: subjects, engine contract, adapters, sinks."""
from types import SimpleNamespace

import pytest

from commerce_scoring.model import CANDIDATE, ReviewState, ScorePhase
from commerce_scoring.scoring import (
    CatalogScoreSink,
    CatalogSubjectSource,
    MetricConfig,
    MetricRegistry,
    MetricsConfigRepository,
    Mode,
    Phase,
    ScoringEngine,
    StateMetric,
    StaticSubjectSource,
    default_registry,
)
from fixtures import make_repo


class StubRVI:
    """Deterministic stand-in: score = number of dimensions / 100."""
    def score_dimensions(self, un, en, **kw):
        post = {p["enrichmentTargetId"]: p for p in en}
        return [SimpleNamespace(enrichmentTargetId=p["enrichmentTargetId"],
                                unenrichedDimensionScore=len(p["dimensions"]) / 100,
                                enrichedDimensionsScore=len(post[p["enrichmentTargetId"]]
                                                            ["dimensions"]) / 100,
                                unenrichedTiers={}, enrichedTiers={}) for p in un]


def stub_cfg(*keys, **extra):
    cfgs = [MetricConfig(k) for k in keys]
    for c in cfgs:
        if c.key == "rvi":
            c.options = {"api": StubRVI()}
    return MetricsConfigRepository(cfgs + [MetricConfig(k, **v) for k, v in extra.items()])


def accepted_source(n=3, **kw):
    repo = make_repo(n, state=ReviewState.ACCEPTED)
    return repo, CatalogSubjectSource(repo, **kw)


# ----------------------------------------------------------------- subjects
def test_pre_and_post_share_key_namespace():
    _, src = accepted_source(1)
    pair = src.pairs([Phase.PRE, Phase.POST])[0]
    pre_keys = [k for k, _ in pair.pre.dimensions]
    post_keys = [k for k, _ in pair.post.dimensions]
    assert set(pre_keys) <= set(post_keys)              # every PRE key survives as tier-1
    assert "MATERIAL & CONSTRUCTION" in set(post_keys) - set(pre_keys)
    assert dict(pair.pre.dimensions)["price"] == "295.00 USD"
    assert pair.pre.snapshot_id != pair.post.snapshot_id


def test_unaccepted_enrichment_post_equals_pre_unless_candidate():
    repo = make_repo(1)                                  # PROPOSED only
    eff = CatalogSubjectSource(repo).pairs([Phase.PRE, Phase.POST])[0]
    assert eff.unchanged
    cand = CatalogSubjectSource(repo, post_policy=CANDIDATE).pairs([Phase.PRE, Phase.POST])[0]
    assert not cand.unchanged


# ----------------------------------------------------------------- engine contract
def test_skip_reasons():
    class Boom(StateMetric):
        key = "boom"

        def score_subject(self, s, ctx):
            raise RuntimeError("x")

    reg = MetricRegistry()
    for k in default_registry.keys():
        reg.register(k, default_registry._factories[k])
    reg.register("boom", Boom)
    reg.register("broken", lambda **kw: (_ for _ in ()).throw(TypeError("bad")))
    cfg = MetricsConfigRepository([MetricConfig("pcc"), MetricConfig("evg", enabled=False),
                                   MetricConfig("ghost"), MetricConfig("boom"),
                                   MetricConfig("broken")])
    _, src = accepted_source(2)
    rep = ScoringEngine(cfg, reg).run(src, metrics=["pcc", "evg", "ghost", "boom", "broken", "nope"])
    assert rep.skipped == {"evg": "disabled", "ghost": "no_adapter", "boom": "compute_error",
                           "broken": "adapter_build_failed", "nope": "unconfigured"}
    assert len(rep.scores["pcc"]) == 2


def test_predictive_metric_needs_pre():
    _, src = accepted_source(2)
    rep = ScoringEngine(stub_cfg("evg")).run(src, phases=[Phase.POST])
    assert rep.skipped == {"evg": "missing_pre"}


def test_evg_uses_observed_rvi_when_selected_else_estimate():
    _, src = accepted_source(2)
    with_rvi = ScoringEngine(stub_cfg("rvi", "evg")).run(src)
    e = with_rvi.score("evg", "item-1")
    assert e.details["rvi_pre_basis"] == "observed_rvi"
    assert e.details["rvi_pre"] == pytest.approx(with_rvi.score("rvi", "item-1").pre, abs=1e-4)
    assert "forecast_error" in e.details
    alone = ScoringEngine(stub_cfg("evg")).run(src)
    assert alone.score("evg", "item-1").details["rvi_pre_basis"] == "estimated"


def test_rvi_self_paired_on_single_phase():
    _, src = accepted_source(2)
    rep = ScoringEngine(stub_cfg("rvi")).run(src, phases=[Phase.PRE])
    s = rep.score("rvi", "item-1")
    assert s.mode == Mode.SELF_PAIRED and s.pre is not None and s.post is None
    assert any("SELF_PAIRED" in w for w in rep.warnings)


def test_real_rvi_paired_and_gate_details():
    _, src = accepted_source(3)
    rep = ScoringEngine(MetricsConfigRepository([MetricConfig("rvi")])).run(src)
    s = rep.score("rvi", "item-1")
    assert s.mode == Mode.PAIRED and 0 <= s.pre <= 1 and 0 <= s.post <= 1
    assert {"kept_chunks", "dropped_chunks", "drop_reasons", "post_components"} <= set(s.details)


def test_qai_paired_with_category_criteria():
    _, src = accepted_source(2)
    rep = ScoringEngine(MetricsConfigRepository([MetricConfig("qai")])).run(src)
    s = rep.score("qai", "item-1")
    assert s.mode == Mode.PAIRED and s.pre is not None and s.post is not None
    assert s.details["criteria"] == "women/totes/bags"


# ----------------------------------------------------------------- PCC
def test_pcc_golden_values():
    # Pinned against the reference implementation; guards the tier math.
    _, src = accepted_source(1)
    rep = ScoringEngine(MetricsConfigRepository([MetricConfig("pcc")])).run(src)
    s = rep.score("pcc", "item-1")
    assert (s.pre, s.post) == (24.97, 30.26)
    assert s.post > s.pre


def test_pcc_custom_tiers_from_json_options():
    _, src = accepted_source(1)
    cfg = MetricsConfigRepository([MetricConfig("pcc", options={"tiers": {
        "facts": {"weight": 1.0, "keywords": ["material"]}}})])
    s = ScoringEngine(cfg).run(src).score("pcc", "item-1")
    assert s.pre == 0.0 and s.post > 0
    assert set(s.details["post"]["tiers"]) == {"facts"}


def test_pcc_section_tier_override():
    _, src = accepted_source(1)
    base = ScoringEngine(MetricsConfigRepository([MetricConfig("pcc")])).run(src)
    cfg = MetricsConfigRepository([MetricConfig("pcc", options={
        "section_tiers": {"faq_conversational_q_a": "descriptive"}})])
    over = ScoringEngine(cfg).run(src)
    b, o = base.score("pcc", "item-1"), over.score("pcc", "item-1")
    assert b.details["post"]["tier_inputs"]["authority"] == 1
    assert o.details["post"]["tier_inputs"]["authority"] == 0


# ----------------------------------------------------------------- sources / sinks
def test_static_source_phase_filter():
    _, src = accepted_source(2)
    static = StaticSubjectSource(src.pairs([Phase.PRE, Phase.POST]))
    only_pre = static.pairs([Phase.PRE])
    assert all(p.post is None for p in only_pre)


def test_catalog_sink_writes_score_records():
    repo, src = accepted_source(2)
    rep = ScoringEngine(stub_cfg("rvi", "pcc", "evg"), sinks=[CatalogScoreSink(repo)]).run(src)
    assert rep.run_id in repo.runs and set(repo.metrics) == {"rvi", "pcc", "evg"}
    rows = repo.score_results(run_id=rep.run_id, item_id="item-1")
    phases = {(r.metric_key, r.phase) for r in rows}
    assert ("rvi", ScorePhase.PRE) in phases and ("rvi", ScorePhase.POST) in phases
    pred = [r for r in rows if r.phase is ScorePhase.PREDICTED_POST][0]
    pre_snap = rep.pairs["item-1"].pre.snapshot_id
    assert pred.metric_key == "evg" and pred.snapshot_id == pre_snap
    assert repo.get_snapshot(pre_snap) is not None


def test_explicitly_requested_registered_metric_runs_without_config():
    class Echo(StateMetric):
        key = "echo"

        def score_subject(self, s, ctx):
            return 1.0, {}

    reg = MetricRegistry()
    reg.register("echo", Echo)
    _, src = accepted_source(2)
    cfg = MetricsConfigRepository([MetricConfig("pcc")])
    assert "echo" not in ScoringEngine(cfg, reg).run(src).scores        # not enabled by default
    rep = ScoringEngine(cfg, reg).run(src, metrics=["echo"])
    assert [s.post for s in rep.scores["echo"]] == [1.0, 1.0] and not rep.skipped
