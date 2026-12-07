"""Pure algorithm modules: generic defaults and their configuration hooks."""
import pytest

from commerce_scoring.algorithms import pcc


def test_pcc_route_and_custom_tiers():
    spec, weights = pcc.tiers_from_options(
        {"spec": {"weight": 2.0, "keywords": ["Specification"]},
         "story": {"weight": 1.0, "keywords": ["story"]}}, weights={"story": 3.0})
    assert weights == {"spec": 2.0, "story": 3.0}
    inputs, unmapped = pcc.route([("Technical Specifications", "Weight 9 oz"),
                                  ("Brand story", "Since 1920"), ("misc", "x"), ("story", "")],
                                 spec)
    assert inputs == {"spec": ["Weight 9 oz"], "story": ["Since 1920"]}
    assert unmapped == ["misc"]
    inputs, _ = pcc.route([("Lining", "Suede")], spec, explicit={"lining": "story"},
                          key_alias={"Lining": "lining"})
    assert inputs["story"] == ["Suede"]


def test_pcc_availability_gate():
    score, raw = pcc.persuasion_cue_coverage({"a": ["one two"], "b": []}, {"a": 0.5, "b": 0.5})
    assert raw["b"] == 0.0
    assert score == pytest.approx(100 * pcc.tier_activation(["one two"]))  # b's weight respread
    assert pcc.persuasion_cue_coverage({"a": []}, {"a": 1.0})[0] == 0.0


def test_evg_custom_field_weights():
    evg = pytest.importorskip("commerce_scoring.algorithms.evg")
    p = evg.RawProduct(pid="x", segment="home", fields={"name": "Mug", "color": "Sage"},
                       rvi_pre=0.0)
    base = evg.weighted_completeness(p)
    assert 0.0 < base < 1.0
    assert evg.weighted_completeness(p, weights={"name": 1.0, "material": 1.0}) == 0.5
    p.field_weights = {"name": 1.0}
    assert evg.weighted_completeness(p) == 1.0


def test_rvi_custom_intents():
    rvi = pytest.importorskip("commerce_scoring.algorithms.rvi")
    cfg = rvi.EngineConfig(intents=(("desk lamp", "unisex"),))
    assert cfg.intents == (("desk lamp", "unisex"),)
    assert len(rvi.DEFAULT_INTENT_BANK) == 40
