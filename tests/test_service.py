"""ScoringService: the channel-neutral application layer."""
import pytest

from commerce_scoring import ScoringService
from commerce_scoring.service import ConflictError, NotFoundError, ValidationError

pytest.importorskip("numpy")

SPEC_KEYS = ("schema", "scoring", "metrics")


def _catalog(svc, profile, cid="c1"):
    return svc.create_catalog({"catalog_id": cid, **{k: profile[k] for k in SPEC_KEYS}})


def test_list_metrics_describes_every_adapter():
    keys = {m["key"]: m for m in ScoringService().list_metrics()}
    assert set(keys) >= {"rvi", "qai", "pcc", "evg"}
    assert keys["evg"]["kind"] == "PREDICTIVE" and "rvi" in keys["evg"]["uses"]


def test_catalog_lifecycle(example_profile, example_items, example_enrichments):
    svc = ScoringService()
    cat = _catalog(svc, example_profile)
    assert cat["items"] == 0 and svc.list_catalogs() == ["c1"]
    added = svc.add_items("c1", example_items)
    assert added["created"] == 2
    assert svc.add_items("c1", example_items)["skipped_existing"] == 2
    stats = svc.add_enrichments("c1", example_enrichments)
    assert stats["applied"] == 2
    assert svc.describe_catalog("c1")["enrichment_states"] == {"PROPOSED": 2}

    before = svc.score_catalog("c1", {"metrics": ["pcc"]})
    candidate = svc.score_catalog("c1", {"metrics": ["pcc"], "post_view": "CANDIDATE"})
    s_before, s_cand = before["summary"]["pcc"], candidate["summary"]["pcc"]
    assert s_before["mean_delta"] == 0          # nothing accepted yet: POST == PRE
    assert s_cand["mean_post"] > s_cand["mean_pre"]

    reviewed = svc.review("c1", {"state": "accepted"})
    assert reviewed["rows_updated"] > 0 and reviewed["enrichment_states"] == {"ACCEPTED": 2}
    after = svc.score_catalog("c1")
    assert set(after["summary"]) == {"rvi", "qai", "pcc", "evg"}
    assert after["summary"]["pcc"]["mean_post"] == s_cand["mean_post"]
    run = svc.get_run("c1", after["run_id"])
    assert run["results"] and run["run"]["run_id"] == after["run_id"]

    svc.delete_catalog("c1")
    assert svc.list_catalogs() == []


def test_stateless_documents(example_profile, example_items, example_enrichments):
    out = ScoringService().score_documents({
        **{k: example_profile[k] for k in SPEC_KEYS}, "items": example_items,
        "enrichments": example_enrichments, "request": {"metrics": ["qai", "pcc"]}})
    assert set(out["summary"]) == {"qai", "pcc"} and out["ingest"]["applied"] == 2
    assert all(r["post"] >= r["pre"] for r in out["scores"]["pcc"])


def test_stateless_dimensions(example_pairs):
    out = ScoringService().score_dimensions({**example_pairs, "request": {"metrics": "pcc,qai"}})
    row = out["scores"]["pcc"][0]
    assert row["subject_id"] == "sku-1" and row["post"] > row["pre"]


@pytest.mark.parametrize("call, exc", [
    (lambda s: s.describe_catalog("missing"), NotFoundError),
    (lambda s: s.get_run("c1", "nope"), NotFoundError),
    (lambda s: s.score_catalog("c1", {"bogus": 1}), ValidationError),
    (lambda s: s.score_catalog("c1", {"phases": ["LATER"]}), ValidationError),
    (lambda s: s.score_catalog("c1", {"post_view": "x"}), ValidationError),
    (lambda s: s.add_items("c1", [{"name": "no key"}]), ValidationError),
    (lambda s: s.add_items("c1", {"not": "a list"}), ValidationError),
    (lambda s: s.add_enrichments("c1", [], review_state="maybe"), ValidationError),
    (lambda s: s.review("c1", {"state": "LATER"}), ValidationError),
    (lambda s: s.create_catalog({"catalog_id": "c1"}), ConflictError),
    (lambda s: s.create_catalog({"catalog_id": "a/b"}), ValidationError),
    (lambda s: s.score_dimensions({"pairs": []}), ValidationError),
    (lambda s: s.score_dimensions({"pairs": [{"id": "x"}]}), ValidationError),
    (lambda s: s.score_documents({"items": []}), ValidationError),
])
def test_errors_are_typed(call, exc):
    svc = ScoringService()
    svc.create_catalog({"catalog_id": "c1"})
    with pytest.raises(exc) as e:
        call(svc)
    assert e.value.to_dict()["error"]["code"] == exc.code


def test_request_caps():
    svc = ScoringService(max_items_per_request=1)
    svc.create_catalog({"catalog_id": "c1"})
    with pytest.raises(ValidationError):
        svc.add_items("c1", [{"key": "a"}, {"key": "b"}])


def test_custom_metric_example_runs_through_the_service(examples_dir):
    import importlib.util
    import os

    from commerce_scoring.scoring import default_registry
    if "alt" not in default_registry:
        spec = importlib.util.spec_from_file_location(
            "custom_metric", os.path.join(examples_dir, "custom_metric.py"))
        spec.loader.exec_module(importlib.util.module_from_spec(spec))
    out = ScoringService().score_documents({
        "items": [{"key": "k", "media": [{"url": "https://i/1.jpg"}, {"url": "https://i/2.jpg"}]}],
        "enrichments": [{"key": "k", "alt_texts": [{"image_url": "https://i/1.jpg",
                                                    "text": "A lamp"}]}],
        "request": {"metrics": ["alt"]}})
    row = out["scores"]["alt"][0]
    assert (row["pre"], row["post"]) == (0.0, 0.5)
