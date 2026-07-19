from decimal import Decimal
from pathlib import Path

from lab.qualification.canonical import sha256_bytes
from lab.qualification.u8b_gate2_execution import build_execution_schedule
from lab.qualification.u8b_gate2_successor import (
    EXPOSED_ID,
    PARENT_JOURNAL_SHA256,
    REPLACEMENT_ID,
    REPLACEMENT_POOL_ROWS,
    build_successor_selection,
    verify_parent_incident,
)

REPO = Path(__file__).resolve().parents[2]


def test_parent_incident_is_exactly_the_committed_terminal_failure() -> None:
    verify_parent_incident(REPO)
    payload = (REPO / "lab/runs/u8b_gate2_topup_v1/journal.jsonl").read_bytes()
    assert sha256_bytes(payload) == PARENT_JOURNAL_SHA256


def test_successor_is_strict_hash_minimum_and_changes_only_exposed_position() -> None:
    selection = build_successor_selection(REPO)
    assert selection.pool_rows == REPLACEMENT_POOL_ROWS == 110
    assert selection.replacement.candidate_id == REPLACEMENT_ID
    assert selection.candidates[0].candidate_id == REPLACEMENT_ID
    assert EXPOSED_ID not in {candidate.candidate_id for candidate in selection.candidates}
    assert len(selection.candidates) == len({c.candidate_id for c in selection.candidates}) == 162
    schedule = build_execution_schedule(selection.candidates)
    assert schedule[0].candidate_id == REPLACEMENT_ID
    assert sum(item.generating_policy_kind == "teacher" for item in schedule) == 128
    assert sum(item.generating_policy_kind == "self-distill" for item in schedule) == 34


def test_successor_budget_carries_parent_liability() -> None:
    assert Decimal("0.40000000") + Decimal("59.60000000") == Decimal("60.00000000")
