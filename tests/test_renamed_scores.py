"""The 2.1 score rename and its deprecation aliases.

=====  ===================================  =====  ===============================
Old    Old name                             New    New name
=====  ===================================  =====  ===============================
pss    Product Searchability Score          rvi    Retrieval Visibility Index
pas    Product Answerability Score          qai    Question Answerability Index
pps    Product Persuasion Score             pcc    Persuasion Cue Coverage
ehs    Enrichment Headroom Score            evg    Expected Visibility Gain
=====  ===================================  =====  ===============================

Old keys, option names, the weights env prefix and module paths keep working
for one minor version, warn with ``DeprecationWarning``, and always report
under the new keys.
"""
from __future__ import annotations

import importlib
import warnings

import pytest

from commerce_scoring import ScoringService
from commerce_scoring.scoring import default_registry
from commerce_scoring.scoring.aliases import LEGACY_METRIC_KEYS, canonical_key, canonical_keys
from commerce_scoring.scoring.config import MetricConfig, MetricsConfigRepository
from commerce_scoring.scoring.metric import ItemScore

NEW = {"rvi": "Retrieval Visibility Index", "qai": "Question Answerability Index",
       "pcc": "Persuasion Cue Coverage", "evg": "Expected Visibility Gain"}


def _scores(out: dict) -> dict:
    """The run-independent part of a report: summary and score rows."""
    return {"summary": out["summary"], "scores": out["scores"]}


# --------------------------------------------------------------------------
# New names
# --------------------------------------------------------------------------

@pytest.mark.parametrize("key,label", sorted(NEW.items()))
def test_new_keys_are_registered_with_their_labels(key, label):
    assert key in default_registry
    assert default_registry.create(key).label == label


def test_default_metrics_config_uses_new_keys():
    assert MetricsConfigRepository.default().keys() == ["rvi", "qai", "pcc", "evg"]


def test_reports_use_only_new_keys(example_pairs):
    out = ScoringService().score_dimensions(example_pairs)
    assert set(out["summary"]) <= set(NEW)
    assert not set(out["summary"]) & set(LEGACY_METRIC_KEYS)


# --------------------------------------------------------------------------
# Legacy keys
# --------------------------------------------------------------------------

@pytest.mark.parametrize("old,new", sorted(LEGACY_METRIC_KEYS.items()))
def test_legacy_key_warns_and_maps(old, new):
    with pytest.warns(DeprecationWarning, match=old):
        assert canonical_key(old) == new
    with pytest.warns(DeprecationWarning):
        assert old in default_registry
    with pytest.warns(DeprecationWarning):
        assert default_registry.create(old).key == new


def test_new_key_does_not_warn():
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert canonical_keys(["rvi", "qai", "pcc", "evg"]) == ["rvi", "qai", "pcc", "evg"]


def test_mixed_old_and_new_keys_are_deduplicated():
    with pytest.warns(DeprecationWarning):
        assert canonical_keys(["pss", "rvi", "pas"]) == ["rvi", "qai"]


def test_legacy_request_gives_identical_scores_under_new_keys(example_pairs):
    svc = ScoringService()
    new = svc.score_dimensions({**example_pairs, "request": {"metrics": "rvi,qai,pcc,evg"}})
    with pytest.warns(DeprecationWarning):
        old = svc.score_dimensions({**example_pairs, "request": {"metrics": "pss,pas,pps,ehs"}})
    assert _scores(old) == _scores(new)


def test_legacy_metrics_config_block(example_pairs):
    """A profile or payload ``metrics`` block written with the old keys."""
    with pytest.warns(DeprecationWarning):
        repo = MetricsConfigRepository.from_dict({"metrics": {"pss": {}, "pps": {"enabled": False}}})
    assert repo.keys() == ["rvi", "pcc"]
    assert repo.enabled_keys() == ["rvi"]
    with pytest.warns(DeprecationWarning):
        assert repo.get("pps").key == "pcc"


def test_legacy_options_keyed_by_old_metric(example_pairs):
    svc = ScoringService()
    req = {"metrics": ["pcc"]}
    new = svc.score_dimensions({**example_pairs, "request": {**req, "options": {"pcc": {}}}})
    with pytest.warns(DeprecationWarning):
        old = svc.score_dimensions({**example_pairs, "request": {**req, "options": {"pps": {}}}})
    assert _scores(old) == _scores(new)


# --------------------------------------------------------------------------
# Legacy option names
# --------------------------------------------------------------------------

def test_legacy_option_name_is_renamed():
    with pytest.warns(DeprecationWarning, match="use_observed_pss"):
        cfg = MetricConfig("evg", options={"use_observed_pss": False})
    assert cfg.options == {"use_observed_rvi": False}
    with pytest.warns(DeprecationWarning):
        metric = default_registry.create("evg", use_observed_pss=False)
    assert metric.options == {"use_observed_rvi": False}


def test_explicit_new_option_name_wins():
    with pytest.warns(DeprecationWarning):
        cfg = MetricConfig("evg", options={"use_observed_pss": False, "use_observed_rvi": True})
    assert cfg.options == {"use_observed_rvi": True}


def test_legacy_option_name_gives_identical_scores(example_pairs):
    svc = ScoringService()
    req = {"metrics": ["rvi", "evg"]}
    new = svc.score_dimensions({**example_pairs, "request": {
        **req, "options": {"evg": {"use_observed_rvi": False}}}})
    with pytest.warns(DeprecationWarning):
        old = svc.score_dimensions({**example_pairs, "request": {
            **req, "options": {"ehs": {"use_observed_pss": False}}}})
    assert _scores(old) == _scores(new)


# --------------------------------------------------------------------------
# Weights environment prefix
# --------------------------------------------------------------------------

def test_legacy_weights_env_prefix(monkeypatch):
    from commerce_scoring.algorithms.rvi import InMemoryWeightConfigStore
    monkeypatch.setenv("PSS_WEIGHTS__ACME__GPT", "C=0.4,G=0.2,R=0.2,S=0.1,A=0.1")
    with pytest.warns(DeprecationWarning, match="PSS_WEIGHTS__"):
        store = InMemoryWeightConfigStore()
    assert store.resolve("ACME", "GPT").C == pytest.approx(0.4)


def test_new_weights_env_prefix_overrides_legacy(monkeypatch):
    from commerce_scoring.algorithms.rvi import InMemoryWeightConfigStore
    monkeypatch.setenv("PSS_WEIGHTS__ACME__GPT", "C=0.4,G=0.2,R=0.2,S=0.1,A=0.1")
    monkeypatch.setenv("RVI_WEIGHTS__ACME__GPT", "C=0.2,G=0.4,R=0.2,S=0.1,A=0.1")
    with pytest.warns(DeprecationWarning):
        store = InMemoryWeightConfigStore()
    w = store.resolve("ACME", "GPT")
    assert (w.C, w.G) == pytest.approx((0.2, 0.4))


def test_new_weights_env_prefix_does_not_warn(monkeypatch):
    from commerce_scoring.algorithms.rvi import InMemoryWeightConfigStore
    for k in [k for k in __import__("os").environ if k.startswith("PSS_WEIGHTS__")]:
        monkeypatch.delenv(k)
    monkeypatch.setenv("RVI_WEIGHTS__ACME__GPT", "C=0.4,G=0.2,R=0.2,S=0.1,A=0.1")
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert InMemoryWeightConfigStore().resolve("ACME", "GPT").C == pytest.approx(0.4)


# --------------------------------------------------------------------------
# Legacy module paths
# --------------------------------------------------------------------------

@pytest.mark.parametrize("old_mod,old_name,new_mod,new_name", [
    ("commerce_scoring.algorithms.pss", "PSSEngine", "commerce_scoring.algorithms.rvi", "RVIEngine"),
    ("commerce_scoring.algorithms.ehs", "enrichment_headroom_score",
     "commerce_scoring.algorithms.evg", "expected_visibility_gain"),
    ("commerce_scoring.algorithms.ehs", "estimate_pss_pre",
     "commerce_scoring.algorithms.evg", "estimate_rvi_pre"),
    ("commerce_scoring.algorithms.pas", "ProductAnswerabilityResult",
     "commerce_scoring.algorithms.qai", "QuestionAnswerabilityResult"),
    ("commerce_scoring.scoring.adapters.pss", "PSSMetric",
     "commerce_scoring.scoring.adapters.rvi", "RVIMetric"),
    ("commerce_scoring.scoring.adapters.pas", "PASMetric",
     "commerce_scoring.scoring.adapters.qai", "QAIMetric"),
    ("commerce_scoring.scoring.adapters.pps", "PPSMetric",
     "commerce_scoring.scoring.adapters.pcc", "PCCMetric"),
    ("commerce_scoring.scoring.adapters.ehs", "EHSMetric",
     "commerce_scoring.scoring.adapters.evg", "EVGMetric"),
])
def test_legacy_module_paths_forward(old_mod, old_name, new_mod, new_name):
    with pytest.warns(DeprecationWarning):
        old = importlib.reload(importlib.import_module(old_mod))
        obj = getattr(old, old_name)
    assert obj is getattr(importlib.import_module(new_mod), new_name)


@pytest.mark.parametrize("old_mod", [
    "commerce_scoring.algorithms.pas_questions", "commerce_scoring.algorithms.pas_scorers",
    "commerce_scoring.algorithms.pps"])
def test_remaining_legacy_modules_import(old_mod):
    with pytest.warns(DeprecationWarning):
        importlib.reload(importlib.import_module(old_mod))


def test_unknown_name_on_legacy_module_raises():
    with pytest.warns(DeprecationWarning):
        old = importlib.reload(importlib.import_module("commerce_scoring.algorithms.pss"))
    with pytest.raises(AttributeError):
        old.no_such_thing  # noqa: B018


# --------------------------------------------------------------------------
# Normalised gain (Hake's g): ``gain`` replaces ``eta``
# --------------------------------------------------------------------------

def test_gain_is_hakes_normalised_gain():
    s = ItemScore("x", "rvi", pre=0.2, post=0.6, scale=1.0)
    assert s.gain == pytest.approx(0.5)          # (0.6 - 0.2) / (1 - 0.2)
    assert s.eta == s.gain
    d = s.to_dict()
    assert d["gain"] == d["eta"] == pytest.approx(0.5)


def test_gain_undefined_without_headroom_or_post():
    assert ItemScore("x", "rvi", pre=1.0, post=1.0).gain is None
    assert ItemScore("x", "rvi", pre=0.3).gain is None


def test_gain_respects_scale():
    assert ItemScore("x", "pcc", pre=20.0, post=60.0, scale=100.0).gain == pytest.approx(0.5)


def test_report_rows_and_summary_carry_gain(example_pairs):
    out = ScoringService().score_dimensions({**example_pairs, "request": {"metrics": "pcc"}})
    row = out["scores"]["pcc"][0]
    assert row["gain"] == row["eta"]
    assert "mean_gain" in out["summary"]["pcc"]
