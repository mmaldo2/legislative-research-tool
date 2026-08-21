from datetime import date, timedelta

import pytest

from lab.eval_v2.bill_case_brief import HistoricalStage
from lab.eval_v2.bill_case_brief_inventory import (
    ARCHETYPE_QUOTA,
    Archetype,
    CandidateFeatures,
    Qualification,
    allocate_inventory,
    materialize_inventories,
)


def _candidate(
    index: int,
    *archetypes: Archetype,
) -> CandidateFeatures:
    qualifications = tuple(
        Qualification(
            archetype=archetype,
            cutoff=date(2023, 1, 1) + timedelta(days=index),
            historical_stage=HistoricalStage.IN_COMMITTEE,
            evidence_count=(index % 12) + 1,
            complexity=(index % 7) + 1,
        )
        for archetype in archetypes
    )
    prefix = "S" if index % 2 else "HR"
    return CandidateFeatures(
        bill_id=f"bill-{index:04d}",
        jurisdiction_id="us",
        session_id="us-118",
        identifier=f"{prefix}{index + 1}",
        qualifications=qualifications,
    )


def _disjoint_pool() -> list[CandidateFeatures]:
    candidates = []
    index = 0
    for archetype in Archetype:
        for _ in range(24):
            candidates.append(_candidate(index, archetype))
            index += 1
    return candidates


def test_allocator_proves_unique_selections_and_replacement_reserves_and_is_order_stable():
    candidates = _disjoint_pool()

    left, report = allocate_inventory(candidates)
    right, _ = allocate_inventory(reversed(candidates))

    assert left == right
    assert len(left) == 6 * ARCHETYPE_QUOTA
    selected_ids = {roster.selected.bill_id for roster in left}
    reserve_ids = {candidate.bill_id for roster in left for candidate in roster.substitutes}
    assert len(selected_ids) == 48
    assert len(reserve_ids) == 12
    assert selected_ids.isdisjoint(reserve_ids)
    assert report["global_selected_assignment_feasible"] is True
    assert report["single_replacement_coverage_valid"] is True
    assert set(report["census"].values()) == {24}


def test_allocator_handles_multi_qualified_candidates_without_double_counting():
    candidates = _disjoint_pool()
    candidates.extend(_candidate(500 + index, *tuple(Archetype)) for index in range(30))

    rosters, report = allocate_inventory(candidates)

    selected_ids = [roster.selected.bill_id for roster in rosters]
    assert len(selected_ids) == len(set(selected_ids)) == 48
    assert report["global_unique_selected_size"] == 48
    assert report["global_unique_reserve_size"] == 12


def test_per_archetype_census_can_pass_while_global_matching_fails():
    overlapping = [_candidate(index, *tuple(Archetype)) for index in range(24)]

    with pytest.raises(ValueError, match="global unique roster assignment is infeasible"):
        allocate_inventory(overlapping)


def test_materialization_interleaves_four_balanced_batches_without_operator_labels():
    rosters, _ = allocate_inventory(_disjoint_pool())

    operator, runtime = materialize_inventories(
        rosters,
        construction_pool_sha256="a" * 64,
    )

    assert len(runtime["cases"]) == 48
    assert len({case["bill_id"] for case in runtime["cases"]}) == 48
    for batch in range(1, 5):
        cases = [case for case in runtime["cases"] if case["batch"] == batch]
        assert len(cases) == 12
        counts = {
            archetype.value: sum(case["primary_archetype"] == archetype.value for case in cases)
            for archetype in Archetype
        }
        assert counts == {archetype.value: 2 for archetype in Archetype}
    assert all("substitute_bill_ids" not in case for case in runtime["cases"])
    assert all("historical_stage" not in case for case in runtime["cases"])
    assert len(operator["rosters"]) == 48


def test_rejecting_one_selection_uses_prescribed_unique_substitute():
    rosters, _ = allocate_inventory(_disjoint_pool())
    selected = {roster.selected.bill_id for roster in rosters}

    for roster in rosters:
        replacement = roster.substitutes[0].bill_id
        remaining = selected - {roster.selected.bill_id}
        assert replacement not in remaining
        assert replacement != roster.substitutes[1].bill_id
