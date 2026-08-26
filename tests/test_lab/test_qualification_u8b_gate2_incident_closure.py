from pathlib import Path

from lab.qualification.canonical import canonical_json_bytes, sha256_bytes
from lab.qualification.u8b_gate2_incident_closure import (
    FAILURE_PATH,
    Gate2SuccessorFailureClosure,
    build_failure_closure,
)

REPO = Path(__file__).resolve().parents[2]
JOURNAL = REPO / "lab/runs/u8b_gate2_successor_v1/journal.jsonl"


def test_successor_incident_closes_terminally_without_salvaging_the_episode() -> None:
    before = JOURNAL.read_bytes()
    closure = build_failure_closure(REPO)

    assert closure.journal_sha256 == (
        "815be3e196b4a19498add9f211ce4696084120b4d196e21dc993f68e4d70c05e"
    )
    assert closure.authority_commit_sha == "cdc7ada49bf6a2537e45af72ad7197ba2a125750"
    assert closure.authority_record_sha256 == (
        "052910d37d6141a8e9957715241464a93e2b385bcdd72962ac860db68eb07fba"
    )
    assert closure.normalized_tool_results == 4
    assert closure.recovered_regrade_record_sha256 == (
        "e84915bb55e10af833cb91b8fe671b8ab4a1225fd04ce0cd7371b3964417b257"
    )
    assert closure.diagnostic_model_usage_cost_usd == "0.75453000"
    assert not closure.recovered_verdict_passed
    assert not closure.recovered_corpus_admissible
    assert not closure.certification_possible
    assert closure.historical_teacher_budget.successful_rows_over_cap == 383
    assert JOURNAL.read_bytes() == before
    assert closure.journal_sha256 == sha256_bytes(before)
    assert (
        Gate2SuccessorFailureClosure.model_validate_json(canonical_json_bytes(closure)) == closure
    )


def test_successor_failure_closure_is_deterministic() -> None:
    assert build_failure_closure(REPO) == build_failure_closure(REPO)


def test_stored_successor_failure_closure_is_exact() -> None:
    rebuilt = build_failure_closure(REPO)
    assert (REPO / FAILURE_PATH).read_bytes() == canonical_json_bytes(rebuilt)
