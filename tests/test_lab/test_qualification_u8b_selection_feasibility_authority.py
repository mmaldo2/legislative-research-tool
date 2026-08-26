from __future__ import annotations

from pathlib import Path

from lab.qualification.canonical import canonical_json_bytes
from lab.qualification.u8b_selection_feasibility_authority import (
    U8BSelectionFeasibilityAuthority,
    build_u8b_selection_feasibility_authority,
)


def test_zero_switcher_census_forces_a_prospective_window_rule_correction() -> None:
    repo = Path(__file__).resolve().parents[2]
    record = build_u8b_selection_feasibility_authority(repo)

    assert record.observed_117_house_party_facts == 412513
    assert record.observed_117_house_switcher_facts == 0
    assert record.fixed_window_families == (
        "briefing",
        "member_summary",
        "covoting",
        "pairwise2",
    )
    assert record.fixed_window_congress == "117"
    assert record.party_window_rule == "all_completed_pre_118_house_windows_then_hash_min"
    assert record.selection_seed_changed is False
    assert record.model_outcomes_observed is False


def test_feasibility_authority_is_stored_exactly_and_zero_cost() -> None:
    repo = Path(__file__).resolve().parents[2]
    record = build_u8b_selection_feasibility_authority(repo)
    stored = repo / "lab/qualification/specs/u8b_selection_feasibility_authority.json"

    assert stored.read_bytes() == canonical_json_bytes(record)
    assert U8BSelectionFeasibilityAuthority.model_validate_json(stored.read_bytes()) == record
    assert record.selection_pool_generated is False
    assert record.provider_calls == 0
    assert record.actual_cost_usd == "0.00"
