from pathlib import Path

from lab.qualification.canonical import canonical_json_bytes, sha256_bytes
from lab.qualification.u8b_gate2_v4_execution import (
    PRIMARY_GRANT_V4_PATH,
    PRIMARY_PROPOSAL_V4_PATH,
)
from lab.qualification.u8b_gate2_v4_incident_closure import (
    FAILURE_CLOSURE_PATH,
    V4PrimaryFailureClosure,
    build_v4_failure_closure,
    write_v4_failure_closure,
)

REPO = Path(__file__).resolve().parents[2]
JOURNAL = REPO / "lab/qualification/runs/u8b_gate2_v2_primary/journal.jsonl"


def test_v4_failure_closure_binds_exact_terminal_incident_without_salvage() -> None:
    before = {
        path: path.read_bytes()
        for path in (
            REPO / PRIMARY_PROPOSAL_V4_PATH,
            REPO / PRIMARY_GRANT_V4_PATH,
            JOURNAL,
        )
    }

    closure = build_v4_failure_closure(REPO)

    assert closure.authority_commit_sha == "58ce710c98847765cd22fd9a9b1c172fbf3147fc"
    assert closure.proposal_record_sha256 == (
        "e1450fac9cc3ed9d811e632eb6dd7213c7991dcefd4c2281b5d97053e2541700"
    )
    assert closure.grant_record_sha256 == (
        "d165bb14ac96943dddde39fe8fab4522836aa258fdcc7d814ddc6987aab114d6"
    )
    assert closure.journal_sha256 == (
        "4ea57ba5f3cf5add27cb1807dbf7f3df6fcabec6dd99e50dedfc1573652fd3a8"
    )
    assert closure.journal_tail_record_sha256 == (
        "06e2f623e525d060a314530a3ba64d9faa219bd0c8fcdcda3e78052565e9645d"
    )
    assert closure.provider_calls_claude == 1
    assert closure.provider_calls_tinker == 0
    assert closure.admitted_results == 0
    assert closure.output_available is False
    assert closure.provider_receipt_available is False
    assert closure.actual_provider_usage_available is False
    assert closure.terminal_report_provider_billed_cash_usd == "0.00000000"
    assert closure.zero_cash_record_is_not_zero_usage_evidence is True
    assert closure.cumulative_retained_liability_usd == "1.49000000"
    assert closure.raw_captures_published == 0
    assert closure.primary_closure_published is False
    assert closure.corpus_published is False
    assert closure.retry_authorized is False
    assert closure.resume_authorized is False
    assert closure.certification_possible is False
    assert closure.status == "FAILED/TERMINAL/NO_RESUME/NO_CERTIFICATION"
    assert closure.proposal_path == PRIMARY_PROPOSAL_V4_PATH.as_posix()
    assert closure.grant_path == PRIMARY_GRANT_V4_PATH.as_posix()
    assert closure.journal_path == "lab/qualification/runs/u8b_gate2_v2_primary/journal.jsonl"
    assert all(path.read_bytes() == payload for path, payload in before.items())
    assert closure.journal_sha256 == sha256_bytes(before[JOURNAL])
    assert V4PrimaryFailureClosure.model_validate_json(canonical_json_bytes(closure)) == closure


def test_v4_failure_closure_is_deterministic_and_append_only() -> None:
    first = build_v4_failure_closure(REPO)
    second = build_v4_failure_closure(REPO)
    assert first == second

    destination = REPO / FAILURE_CLOSURE_PATH
    existing = destination.read_bytes() if destination.exists() else None
    written = write_v4_failure_closure(REPO)
    assert written == first
    assert destination.read_bytes() == canonical_json_bytes(first)
    if existing is not None:
        assert destination.read_bytes() == existing
