"""Entity-model tests: layered facets, view policies, snapshots, enrichment state."""
import pytest

from commerce_scoring.model import (
    CANDIDATE,
    EFFECTIVE,
    SOURCE_ONLY,
    EnrichmentState,
    Layer,
    ReviewState,
    SnapshotPhase,
    TextValue,
    resolve_view,
    take_snapshot,
)
from fixtures import TAX, dictionary, make_item

D = dictionary()


def test_source_layer_is_immutable():
    it = make_item(enriched=False)
    with pytest.raises(ValueError):
        it.set_source_value("dup", "a-color", TextValue("Red"))


def test_propose_keeps_source_value():
    it = make_item()
    v = it.value_for("a-color")
    assert v.source_value == TextValue("Black")
    assert v.enriched_value == TextValue("Jet Black")


def test_source_only_view_has_no_enriched_rows():
    view = resolve_view(make_item(), D, SOURCE_ONLY)
    assert view.layer_counts()["ENRICHED"] == 0
    assert view.content == ()
    assert view.attribute_text("material") == ""
    assert view.category_path == ("Women", "Bags")


def test_effective_hides_proposed_candidate_shows_it():
    it = make_item()
    assert resolve_view(it, D, EFFECTIVE).attribute_text("material") == ""
    cand = resolve_view(it, D, CANDIDATE)
    assert cand.attribute_text("material") == "Polished pebble leather"
    assert [b.section_code for b in cand.content] == ["material_construction",
                                                      "faq_conversational_q_a"]
    assert cand.activity_ids == ("run-1",)


def test_accept_moves_enrichment_into_effective_view():
    it = make_item()
    assert it.review(ReviewState.ACCEPTED, activity_id="run-1") > 0
    eff = resolve_view(it, D, EFFECTIVE)
    assert eff.attribute_text("material") == "Polished pebble leather"
    assert eff.category_path == ("Women", "Bags", "Totes")      # enriched taxonomy row wins
    hero = [m for m in eff.media if m.role == "HERO"][0]
    assert hero.alt_text.startswith("Black pebble") and hero.alt_layer is Layer.ENRICHED


def test_customer_owned_source_wins_even_when_accepted():
    it = make_item(state=ReviewState.ACCEPTED)
    assert resolve_view(it, D, EFFECTIVE).attribute_text("color") == "Black"


def test_rejected_never_visible():
    it = make_item()
    it.review(ReviewState.REJECTED)
    cand = resolve_view(it, D, CANDIDATE)
    assert cand.layer_counts()["ENRICHED"] == 0
    assert it.enrichment_state() is EnrichmentState.NOT_ENRICHED


def test_multivalued_attribute_order():
    assert resolve_view(make_item(), D, SOURCE_ONLY).attribute_text("size") == "S, M"


def test_activity_filters():
    it = make_item(state=ReviewState.ACCEPTED)
    assert resolve_view(it, D, EFFECTIVE.only_activities("other")).layer_counts()["ENRICHED"] == 0
    assert resolve_view(it, D, EFFECTIVE.excluding("run-1")).layer_counts()["ENRICHED"] == 0
    assert resolve_view(it, D, EFFECTIVE.only_activities("run-1")).layer_counts()["ENRICHED"] > 0


def test_offering_identical_in_both_views():
    it = make_item(state=ReviewState.ACCEPTED)
    assert resolve_view(it, D, SOURCE_ONLY).offerings == resolve_view(it, D, EFFECTIVE).offerings


def test_snapshot_hash_equal_until_accepted_and_ids_deterministic():
    it = make_item()
    pre = take_snapshot(it, D, SOURCE_ONLY, SnapshotPhase.PRE)
    post = take_snapshot(it, D, EFFECTIVE, SnapshotPhase.POST)
    assert pre.content_hash == post.content_hash                 # nothing accepted yet
    it.review(ReviewState.ACCEPTED)
    post2 = take_snapshot(it, D, EFFECTIVE, SnapshotPhase.POST)
    assert post2.content_hash != pre.content_hash
    again = take_snapshot(it, D, EFFECTIVE, SnapshotPhase.POST)
    assert again.snapshot_id == post2.snapshot_id
    assert take_snapshot(it, D, SOURCE_ONLY, SnapshotPhase.PRE).snapshot_id == pre.snapshot_id


def test_enrichment_state_transitions():
    it = make_item()
    assert make_item(enriched=False).enrichment_state() is EnrichmentState.NOT_ENRICHED
    assert it.enrichment_state() is EnrichmentState.PROPOSED
    it.review(ReviewState.ACCEPTED, where=lambda r: getattr(r, "attribute_id", None) == "a-material")
    assert it.enrichment_state() is EnrichmentState.PARTIALLY_ACCEPTED
    it.review(ReviewState.ACCEPTED)
    assert it.enrichment_state() is EnrichmentState.ACCEPTED


def test_classification_source_kept_when_enriched_not_visible():
    it = make_item()
    rows = resolve_view(it, D, EFFECTIVE).classifications
    assert [(c.taxonomy_id, c.layer) for c in rows] == [(TAX, Layer.SOURCE)]
