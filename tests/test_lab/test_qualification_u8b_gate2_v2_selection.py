from pathlib import Path

from lab.qualification.u8b_gate2_execution import build_execution_schedule
from lab.qualification.u8b_gate2_v2_selection import (
    RETIRED_CANDIDATE_IDS,
    build_exposure_index,
    build_gate2_v2_selection,
    candidate_sort_key,
    select_reserve_order,
)
from lab.qualification.u8b_selection_algorithm import SelectionCandidate

REPO = Path(__file__).resolve().parents[2]


def _candidate(candidate_id: str, *, member: str) -> SelectionCandidate:
    return SelectionCandidate(
        candidate_id=candidate_id,
        stratum="covoting_answerable",
        template_id="lift.covoting_118house",
        params={"person_a": member, "person_b": "B"},
        prompt=f"Prompt for {candidate_id}",
        gold=[],
        grader="set_match",
        is_refusal=False,
        refusal_reason=None,
        supervised_target_member_ids=(member,),
        semantic_entity_tuple=(member, "B"),
        determining_evidence_sha256="f" * 64,
    )


def test_v2_primary_retires_both_exposed_ids_and_preserves_schedule() -> None:
    selection = build_gate2_v2_selection(REPO)
    primary_ids = {item.candidate_id for item in selection.primary_candidates}
    reserve_ids = {item.candidate_id for item in selection.reserve_candidates}

    assert len(selection.primary_candidates) == len(primary_ids) == 162
    assert not primary_ids.intersection(RETIRED_CANDIDATE_IDS)
    assert not reserve_ids.intersection(RETIRED_CANDIDATE_IDS)
    assert not primary_ids.intersection(reserve_ids)
    assert selection.primary_candidates[0].candidate_id == selection.replacement_candidate_id
    schedule = build_execution_schedule(selection.primary_candidates)
    assert sum(item.generating_policy_kind == "teacher" for item in schedule) == 128
    assert sum(item.generating_policy_kind == "self-distill" for item in schedule) == 34


def test_v2_replacement_is_strict_minimum_after_both_retirements() -> None:
    selection = build_gate2_v2_selection(REPO)

    assert (
        selection.replacement_candidate_id
        == min(selection.replacement_pool_candidates, key=candidate_sort_key).candidate_id
    )
    assert all(
        item.stratum == selection.primary_candidates[0].stratum
        for item in selection.replacement_pool_candidates
    )


def test_v2_selection_is_deterministic_and_content_addressed() -> None:
    first = build_gate2_v2_selection(REPO)
    second = build_gate2_v2_selection(REPO)

    assert first == second
    assert len(first.primary_sha256) == len(first.reserve_sha256) == 64
    assert first.primary_payload != first.reserve_payload
    assert first.reserve_candidates


def test_reserve_order_is_sequential_and_rejects_overlap_with_earlier_reserve() -> None:
    primary = (_candidate("primary", member="P"),)
    first = _candidate("reserve-a", member="A")
    overlapping = _candidate("reserve-b", member="A")
    independent = _candidate("reserve-c", member="C")

    ordered = select_reserve_order(
        (overlapping, independent, first),
        initial_index=build_exposure_index(primary),
        retired_ids=frozenset(),
    )

    expected_first = min((first, overlapping), key=candidate_sort_key)
    assert expected_first in ordered
    assert len({item.supervised_target_member_ids[0] for item in ordered}) == len(ordered)
    assert independent in ordered
    assert len(ordered) == 2


def test_selection_inputs_and_outputs_have_no_outcome_fields() -> None:
    selection = build_gate2_v2_selection(REPO)

    forbidden = {"answer", "verdict", "outcome", "result_subtype", "cost"}
    for candidate in (*selection.primary_candidates, *selection.reserve_candidates):
        assert forbidden.isdisjoint(candidate.model_fields_set)
