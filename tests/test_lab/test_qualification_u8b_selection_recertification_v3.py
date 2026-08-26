from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from lab.qualification.canonical import canonical_json_bytes, sha256_digest
from lab.qualification.u8b_checkpoint_selection_finalize import (
    _assert_candidate_identity_and_axes,
    _index_source_snapshot,
    _verify_candidate_predicates,
)
from lab.qualification.u8b_party_selection_successor import PRE118_FAILURE_CENSUS_SQL
from lab.qualification.u8b_selection_algorithm import SelectionCandidate
from lab.qualification.u8b_selection_recertification_v3 import (
    CORRECTED_PRE118_FAILURE_CENSUS_SQL,
    FROZEN_DATABASE_SNAPSHOT,
    PREREG_PATH,
    V2_FINDINGS,
    V3_FINALIZED_PATH,
    PortableManifestV3,
    SelectionRecertificationV3Prereg,
    build_v3_prereg,
)
from lab.qualification.u8b_v3_verifier_decoder_correction import (
    load_verified_v3_after_decoder_correction,
)

REPO = Path(__file__).resolve().parents[2]


def _candidate(**updates: object) -> SelectionCandidate:
    values: dict[str, object] = {
        "candidate_id": "placeholder",
        "stratum": "member_summary_answerable",
        "template_id": "lift.member_summary_118house",
        "params": {"person_id": "A000001", "congress": "117", "chamber": "house"},
        "prompt": "Across the frozen window, summarize A000001.",
        "gold": {"yea": 1, "nay": 2, "other": 3},
        "grader": "fields",
        "is_refusal": False,
        "refusal_reason": None,
        "supervised_target_member_ids": ("A000001",),
        "semantic_entity_tuple": (
            "lift.member_summary_118house",
            "answerable",
            "A000001",
            "117",
            "house",
        ),
        "determining_evidence_sha256": "1" * 64,
    }
    values.update(updates)
    draft = SelectionCandidate(**values)
    identity = {
        "stratum": draft.stratum,
        "template_id": draft.template_id,
        "params": draft.params,
        "prompt": draft.prompt,
        "gold": draft.gold,
        "grader": draft.grader,
        "is_refusal": draft.is_refusal,
    }
    return draft.model_copy(update={"candidate_id": sha256_digest(identity)})


def test_v3_correction_is_append_only_exact_and_rejects_v2() -> None:
    stored = REPO / PREREG_PATH
    record = build_v3_prereg(REPO)
    assert stored.read_bytes() == canonical_json_bytes(record)
    assert SelectionRecertificationV3Prereg.model_validate_json(stored.read_bytes()) == record
    assert record.v2_status == "REJECTED/VERIFIER_FALSE_PASS"
    assert record.validated_findings == V2_FINDINGS
    assert record.frozen_database_snapshot == FROZEN_DATABASE_SNAPSHOT
    assert record.provider_calls == record.model_calls == record.training_calls == 0


def test_corrected_pre118_sql_carries_asof_party_into_transition_cte() -> None:
    assert "switching_facts AS" in CORRECTED_PRE118_FAILURE_CENSUS_SQL
    assert "MIN(pps.party) AS asof_party" in CORRECTED_PRE118_FAILURE_CENSUS_SQL
    assert "HAVING COUNT(DISTINCT asof_party)>1" in CORRECTED_PRE118_FAILURE_CENSUS_SQL
    assert "switching_facts" not in PRE118_FAILURE_CENSUS_SQL


def test_candidate_id_is_rederived_from_authoritative_fields() -> None:
    candidate = _candidate()
    _assert_candidate_identity_and_axes(candidate)
    with pytest.raises(ValueError, match="candidate_id differs"):
        _assert_candidate_identity_and_axes(candidate.model_copy(update={"candidate_id": "x" * 64}))


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("supervised_target_member_ids", (), "target members differ"),
        ("semantic_entity_tuple", ("wrong",), "semantic tuple differs"),
        ("task_specific_target_event_ids", ("wrong",), "task-event identities differ"),
        ("fictional_components", ("wrong",), "fictional components differ"),
        ("refusal_target_identity", "wrong", "refusal identity differs"),
        ("ambiguity_candidate_ids", ("wrong",), "does not emit ambiguity"),
    ],
)
def test_candidate_side_exposure_axes_are_rederived(
    field: str, value: object, message: str
) -> None:
    candidate = _candidate().model_copy(update={field: value})
    with pytest.raises(ValueError, match=message):
        _assert_candidate_identity_and_axes(candidate)


def _party_source() -> list[dict[str, object]]:
    return [
        {"source_type": "people_universe", "person_id": "K000401", "name": "Rep. Example", "current_party": "D"},
        {"source_type": "vote_event_universe", "vote_event_id": "event-before"},
        {"source_type": "vote_event_universe", "vote_event_id": "event-after"},
        {"source_type": "party_at_vote_candidate_fact", "person_id": "K000401", "vote_event_id": "event-before", "name": "Rep. Example", "vote_date": "2026-01-07", "vote_year": 2026, "congress": "119", "chamber": "house", "asof_party": "R", "snapshot_party": "I", "kind": "switcher"},
        {"source_type": "house_year_party_covering_span", "person_id": "K000401", "vote_event_id": "event-before", "vote_date": "2026-01-07", "vote_year": 2026, "congress": "119", "chamber": "house", "span_start_date": "2025-01-03", "span_end_date": "2026-02-01", "span_party": "R"},
        {"source_type": "house_year_party_covering_span", "person_id": "K000401", "vote_event_id": "event-after", "vote_date": "2026-02-03", "vote_year": 2026, "congress": "119", "chamber": "house", "span_start_date": "2026-02-01", "span_end_date": "2027-01-03", "span_party": "I"},
        {"source_type": "party_snapshot_covering_span", "person_id": "K000401", "snapshot_date": "2026-06-24", "span_start_date": "2026-02-01", "span_end_date": "2027-01-03", "span_party": "I"},
    ]


def _party_candidate(**param_updates: object) -> SelectionCandidate:
    params = {"person_id": "K000401", "vote_event_id": "event-before", "vote_year": 2026, "congress": "119", "chamber": "house", "kind": "switcher"}
    params.update(param_updates)
    return _candidate(
        stratum="party_at_vote_switcher_answerable",
        template_id="lift.party_at_vote",
        params=params,
        prompt="What party was Rep. Example representing when they voted on roll call event-before?",
        gold=["R"],
        grader="set_match",
        supervised_target_member_ids=("K000401",),
        semantic_entity_tuple=("lift.party_at_vote", "answerable", "K000401", "event-before", "119", "house"),
        task_specific_target_event_ids=(json.dumps({"event_id": "event-before", "target_members": ["K000401"], "template_id": "lift.party_at_vote"}, separators=(",", ":"), sort_keys=True),),
    )


@pytest.mark.parametrize(
    ("updates", "message"),
    [
        ({"congress": "118"}, "metadata differs"),
        ({"chamber": "senate"}, "metadata differs"),
        ({"vote_year": 2025}, "source-window predicate"),
        ({"kind": "control"}, "kind/stratum mapping"),
    ],
)
def test_party_scope_and_kind_mutations_fail(updates: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        _verify_candidate_predicates(
            _party_candidate(**updates), _index_source_snapshot(_party_source())
        )


def test_manifest_is_typed_exact_and_rejects_unknown_fields() -> None:
    assert PortableManifestV3.model_config["extra"] == "forbid"
    with pytest.raises(ValidationError):
        PortableManifestV3.model_validate({"schema_version": "u8b-checkpoint-selection-portable/v3", "unknown": True})


@pytest.mark.skipif(
    not (REPO / V3_FINALIZED_PATH).exists(),
    reason="prospectively committed mutation suite activates after the one permitted v3 build",
)
def test_v3_artifact_recertifies_all_bound_fields() -> None:
    record = load_verified_v3_after_decoder_correction(REPO)
    assert record.status == "FINALIZED/V3/RECERTIFIED/OUTCOME_BLIND/LOCAL_ONLY"
    assert record.complete_uncapped_support_archived is True
    assert record.global_hash_min_proved is True
    assert record.database_snapshot == FROZEN_DATABASE_SNAPSHOT
