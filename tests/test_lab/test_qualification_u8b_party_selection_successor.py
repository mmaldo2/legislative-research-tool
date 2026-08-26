from __future__ import annotations

import inspect
from pathlib import Path

from lab.qualification.canonical import canonical_json_bytes
from lab.qualification.u8b_checkpoint_selection_finalize import (
    _extract_exposure_axes,
    _index_source_snapshot,
    _party_rows,
    _verify_candidate_predicates,
)
from lab.qualification.u8b_party_selection_successor import (
    FROZEN_PARTY_CUTOFF,
    FROZEN_PARTY_TRANSITION_YEAR,
    PartySelectionSuccessorPrereg,
    build_party_selection_successor_prereg,
    task_event_identity,
)
from lab.qualification.u8b_selection_algorithm import SelectionCandidate


REPO = Path(__file__).resolve().parents[2]


def _party_candidate(**updates: object) -> SelectionCandidate:
    values: dict[str, object] = {
        "candidate_id": "party-candidate",
        "stratum": "party_at_vote_switcher_answerable",
        "template_id": "lift.party_at_vote",
        "params": {
            "person_id": "K000401",
            "vote_event_id": "event-before",
            "vote_year": 2026,
            "congress": "119",
            "chamber": "house",
            "kind": "switcher",
        },
        "prompt": "What party was Rep. Example representing when they voted on roll call event-before?",
        "gold": ["R"],
        "grader": "set_match",
        "is_refusal": False,
        "refusal_reason": None,
        "supervised_target_member_ids": ("K000401",),
        "semantic_entity_tuple": ("party", "K000401", "event-before"),
        "task_specific_target_event_ids": (
            task_event_identity("lift.party_at_vote", ("K000401",), "event-before"),
        ),
        "determining_evidence_sha256": "1" * 64,
    }
    values.update(updates)
    return SelectionCandidate(**values)


def test_task_event_identity_is_composite_not_bare_event() -> None:
    party = task_event_identity("lift.party_at_vote", ("K000401",), "event-1")
    covoting = task_event_identity(
        "lift.covoting_118house", ("A000001", "B000002"), "event-1"
    )
    another_member = task_event_identity("lift.party_at_vote", ("A000001",), "event-1")

    assert party != covoting != another_member
    assert party != "event-1"


def test_exposure_extractor_indexes_composite_task_event_identities() -> None:
    axes = _extract_exposure_axes(
        {
            "template_id": "lift.party_at_vote",
            "params": {"person_id": "K000401", "vote_event_id": "event-1"},
            "is_refusal": False,
        },
        training=False,
    )
    identities = axes["task_specific_target_event_ids"]
    assert identities == {
        task_event_identity("lift.party_at_vote", ("K000401",), "event-1")
    }
    assert "event-1" not in identities


def test_party_verifier_uses_cutoff_span_not_people_party() -> None:
    source = [
        {
            "source_type": "people_universe",
            "person_id": "K000401",
            "name": "Rep. Example",
            "current_party": "D",
        },
        {"source_type": "vote_event_universe", "vote_event_id": "event-before"},
        {"source_type": "vote_event_universe", "vote_event_id": "event-after"},
        {
            "source_type": "party_at_vote_candidate_fact",
            "person_id": "K000401",
            "vote_event_id": "event-before",
            "vote_date": "2026-01-07",
            "vote_year": 2026,
            "congress": "119",
            "chamber": "house",
        },
        {
            "source_type": "house_year_party_covering_span",
            "person_id": "K000401",
            "vote_event_id": "event-before",
            "vote_date": "2026-01-07",
            "vote_year": 2026,
            "span_start_date": "2025-01-03",
            "span_end_date": "2026-02-01",
            "span_party": "R",
        },
        {
            "source_type": "house_year_party_covering_span",
            "person_id": "K000401",
            "vote_event_id": "event-after",
            "vote_date": "2026-02-03",
            "vote_year": 2026,
            "span_start_date": "2026-02-01",
            "span_end_date": "2027-01-03",
            "span_party": "I",
        },
        {
            "source_type": "party_snapshot_covering_span",
            "person_id": "K000401",
            "snapshot_date": FROZEN_PARTY_CUTOFF,
            "span_start_date": "2026-02-01",
            "span_end_date": "2027-01-03",
            "span_party": "I",
        },
    ]
    _verify_candidate_predicates(_party_candidate(), _index_source_snapshot(source))


def test_party_query_never_uses_people_party_and_freezes_119_cutoff() -> None:
    source = inspect.getsource(_party_rows)
    assert "p.party" not in source
    assert "s.identifier='119'" in source
    assert "2026-06-24" in source
    assert "EXTRACT(YEAR FROM ve.vote_date)::integer=2026" in source


def test_successor_prereg_is_exact_outcome_blind_and_records_failed_census() -> None:
    stored = REPO / "lab/qualification/specs/u8b_party_selection_successor_prereg.json"
    # v2 is immutable historical evidence. Its builder binding is intentionally
    # superseded by append-only v3, so validate the stored record rather than
    # pretending it can be regenerated from the changed builder.
    record = PartySelectionSuccessorPrereg.model_validate_json(stored.read_bytes())
    assert stored.read_bytes() == canonical_json_bytes(record)
    assert record.failed_pre118_switcher_fact_count == 538
    assert record.failed_pre118_switcher_member_count == 3
    assert record.failed_pre118_training_veto_fact_count == 528
    assert record.failed_pre118_exact_prompt_veto_fact_count == 10
    assert record.failed_pre118_eligible_count == 0
    assert record.successor_control_fact_count == 72
    assert record.successor_switcher_fact_count == 92
    assert record.successor_transition_member_count == 1
    assert record.party_transition_year == FROZEN_PARTY_TRANSITION_YEAR
    assert record.model_outcomes_observed is False
    assert record.provider_calls == record.model_calls == record.training_calls == 0
