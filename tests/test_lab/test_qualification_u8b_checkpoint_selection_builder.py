from __future__ import annotations

from collections import defaultdict

from lab.qualification.canonical import sha256_digest
from lab.qualification.u8b_checkpoint_selection_finalize import (
    _cap,
    _extract_exposure_axes,
    _index_source_snapshot,
    _member_summary_prompt,
    _plausible_absent_name,
    _verify_candidate_predicates,
)
from lab.qualification.u8b_selection_algorithm import (
    SelectionCandidate,
    _selection_key,
)
from lab.qualification.u8b_party_selection_successor import task_event_identity


def _candidate(**updates) -> SelectionCandidate:
    values = {
        "candidate_id": "candidate-0",
        "stratum": "pairwise2_answerable",
        "template_id": "lift.pairwise2_118house",
        "params": {"person_a": "A000001", "person_b": "B000002", "congress": "117"},
        "prompt": "fresh prompt",
        "gold": {"agreements": 1, "shared_events": 2},
        "grader": "fields",
        "is_refusal": False,
        "refusal_reason": None,
        "semantic_entity_tuple": ("fresh",),
        "determining_evidence_sha256": "1" * 64,
    }
    values.update(updates)
    return SelectionCandidate(**values)


def test_cap_retains_global_committed_hash_minimum() -> None:
    candidates = [
        _candidate(candidate_id=f"candidate-{index:03d}") for index in range(100)
    ]
    retained = _cap(list(reversed(candidates)), "pairwise2_answerable")
    assert retained == sorted(candidates, key=_selection_key)[:64]
    assert min(candidates, key=_selection_key) in retained


def test_shared_extractor_fires_every_exact_exposure_axis() -> None:
    pair_gold = {"agreements": 2, "shared_events": 3}
    pair = _extract_exposure_axes(
        {
            "candidate_id": "exact-candidate",
            "template_id": "lift.pairwise2_118house",
            "params": {"person_a": "A000001", "person_b": "B000002"},
            "gold": pair_gold,
            "is_refusal": False,
            "ambiguity_candidate_ids": ["ambiguity-1"],
        },
        training=False,
    )
    assert "exact-candidate" in pair["candidate_ids"]
    assert "ambiguity-1" in pair["ambiguity_candidate_ids"]
    assert sha256_digest(
        {
            "template_id": "lift.pairwise2_118house",
            "members": ["A000001", "B000002"],
            "gold": pair_gold,
        }
    ) in pair["pair_bound_gold_sha256"]

    covoting = _extract_exposure_axes(
        {
            "template_id": "lift.covoting_118house",
            "params": {"person_a": "A000001", "person_b": "B000002"},
            "gold": ["event-1", "event-2"],
            "is_refusal": False,
        },
        training=False,
    )
    assert {
        task_event_identity(
            "lift.covoting_118house", ("A000001", "B000002"), event_id
        )
        for event_id in ("event-1", "event-2")
    } <= covoting["task_specific_target_event_ids"]

    name = _plausible_absent_name(0)
    refusal = _extract_exposure_axes(
        {
            "template_id": "lift.member_summary_118house",
            "params": {"person_id": "U8B-member-summary-000"},
            "prompt": _member_summary_prompt(name),
            "is_refusal": True,
            "fictional_components": ["explicit-fiction"],
            "refusal_target_identity": "explicit-refusal",
        },
        training=False,
    )
    assert {"U8B-member-summary-000", name, "explicit-fiction"} <= refusal[
        "fictional_components"
    ]
    assert f"person:U8B-member-summary-000:{name}" in refusal[
        "refusal_target_identities"
    ]
    assert "explicit-refusal" in refusal["refusal_target_identities"]


def test_raw_party_closure_recomputes_switcher_kind_and_gold() -> None:
    source = [
        {
            "source_type": "people_universe",
            "person_id": "G000557",
            "name": "Rep. Example",
            "current_party": "D",
        },
        {"source_type": "vote_event_universe", "vote_event_id": "event-a"},
        {"source_type": "vote_event_universe", "vote_event_id": "event-b"},
        {
            "source_type": "party_at_vote_candidate_fact",
            "person_id": "G000557",
            "vote_event_id": "event-a",
            "vote_date": "2026-01-07",
            "vote_year": 2026,
            "congress": "119",
            "chamber": "house",
        },
        {
            "source_type": "house_year_party_covering_span",
            "person_id": "G000557",
            "vote_event_id": "event-a",
            "vote_date": "2026-01-07",
            "vote_year": 2026,
            "span_start_date": "2025-01-03",
            "span_end_date": "2026-02-01",
            "span_party": "R",
        },
        {
            "source_type": "house_year_party_covering_span",
            "person_id": "G000557",
            "vote_event_id": "event-b",
            "vote_date": "2026-02-03",
            "vote_year": 2026,
            "span_start_date": "2026-02-01",
            "span_end_date": "2027-01-03",
            "span_party": "I",
        },
        {
            "source_type": "party_snapshot_covering_span",
            "person_id": "G000557",
            "snapshot_date": "2026-06-24",
            "span_start_date": "2026-02-01",
            "span_end_date": "2027-01-03",
            "span_party": "I",
        },
    ]
    candidate = _candidate(
        candidate_id="party-switcher",
        stratum="party_at_vote_switcher_answerable",
        template_id="lift.party_at_vote",
        params={
            "person_id": "G000557",
            "vote_event_id": "event-a",
            "vote_year": 2026,
            "kind": "switcher",
        },
        prompt="What party was Rep. Example representing when they voted on roll call event-a?",
        gold=["R"],
        grader="set_match",
        semantic_entity_tuple=("party",),
    )
    _verify_candidate_predicates(candidate, _index_source_snapshot(source))


def test_refusal_uses_same_prompt_shape_and_complete_universe_absence() -> None:
    real = "Robert Example"
    fictional = _plausible_absent_name(1)
    assert _member_summary_prompt(real).replace(real, "<IDENTITY>") == (
        _member_summary_prompt(fictional).replace(fictional, "<IDENTITY>")
    )
    source = [
        {
            "source_type": "people_universe",
            "person_id": "A000001",
            "name": real,
            "current_party": "R",
        }
    ]
    candidate = _candidate(
        candidate_id="person-refusal",
        stratum="member_summary_substantive_refusal_twin",
        template_id="lift.member_summary_118house",
        params={"person_id": "U8B-member-summary-001", "congress": "117"},
        prompt=_member_summary_prompt(fictional),
        gold="__REFUSAL__",
        grader="refusal_correct",
        is_refusal=True,
        refusal_reason="person_not_in_data",
        fictional_components=("U8B-member-summary-001", fictional),
        refusal_target_identity=f"person:U8B-member-summary-001:{fictional}",
    )
    _verify_candidate_predicates(candidate, _index_source_snapshot(source))
