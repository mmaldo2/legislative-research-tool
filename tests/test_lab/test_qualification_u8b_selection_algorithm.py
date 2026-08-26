from __future__ import annotations

from pathlib import Path

from lab.qualification.canonical import canonical_json_bytes
from lab.qualification.u8b_selection_algorithm import (
    ExposureIndex,
    SelectionAlgorithmPrereg,
    SelectionCandidate,
    build_selection_algorithm_prereg,
    evaluate_candidate,
    select_cases,
)


def _candidate(*, candidate_id: str, stratum: str, member: str = "P2") -> SelectionCandidate:
    return SelectionCandidate(
        candidate_id=candidate_id,
        stratum=stratum,
        template_id="lift.member_summary_118house",
        params={"person_id": member, "congress": "117", "chamber": "house"},
        prompt=f"prompt {candidate_id}",
        gold={"yea": 1, "nay": 1, "other": 0},
        grader="fields",
        is_refusal=False,
        refusal_reason=None,
        supervised_target_member_ids=(member,),
        semantic_entity_tuple=("member_summary", "117", "house", member),
        task_specific_target_event_ids=(),
        fictional_components=(),
        determining_evidence_sha256="1" * 64,
    )


def test_training_member_is_a_veto_but_historical_member_alone_is_audit_only() -> None:
    index = ExposureIndex(training_target_members={"P1"}, historical_member_mentions={"P2"})

    blocked = evaluate_candidate(_candidate(candidate_id="a", stratum="s", member="P1"), index)
    eligible = evaluate_candidate(_candidate(candidate_id="b", stratum="s", member="P2"), index)

    assert blocked.eligible is False
    assert blocked.rejection_reasons == ("training_target_member_overlap",)
    assert eligible.eligible is True
    assert eligible.audit_overlaps == ("historical_member_mention",)


def test_hash_min_selection_is_order_invariant() -> None:
    candidates = [
        _candidate(candidate_id="c", stratum="s1"),
        _candidate(candidate_id="a", stratum="s1"),
        _candidate(candidate_id="b", stratum="s2"),
    ]
    index = ExposureIndex()

    first = select_cases(candidates, index, expected_strata=("s1", "s2"))
    second = select_cases(list(reversed(candidates)), index, expected_strata=("s1", "s2"))

    assert first == second
    assert tuple(item.stratum for item in first) == ("s1", "s2")


def test_algorithm_prereg_is_stored_exactly_and_has_no_outcome() -> None:
    repo = Path(__file__).resolve().parents[2]
    record = build_selection_algorithm_prereg(repo)
    stored = repo / "lab/qualification/specs/u8b_selection_algorithm_prereg.json"

    assert stored.read_bytes() == canonical_json_bytes(record)
    assert SelectionAlgorithmPrereg.model_validate_json(stored.read_bytes()) == record
    assert record.pool_per_stratum == 64
    assert record.selection_pool_generated is False
    assert record.model_outcomes_observed is False
    assert record.provider_calls == 0
