"""Append-only terminal closure for the failed Gate 2 V4 primary execution."""

from __future__ import annotations

import subprocess
from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from lab.qualification.canonical import (
    canonical_json_bytes,
    sha256_bytes,
    sha256_digest,
    validate_canonical_bytes,
)
from lab.qualification.models import AuthorityModel
from lab.qualification.store import atomic_write
from lab.qualification.u8b_gate2_v2_runtime import Gate2V2Journal, replay_runtime
from lab.qualification.u8b_gate2_v4_execution import (
    PRIMARY_GRANT_V4_PATH,
    PRIMARY_PROPOSAL_V4_PATH,
    ExecutionGrantV4,
    PrimaryExecutionProposalV4,
)

FAILURE_CLOSURE_PATH = Path(
    "lab/qualification/runs/u8b_gate2_v2_primary/failure_closure.json"
)
JOURNAL_PATH = Path("lab/qualification/runs/u8b_gate2_v2_primary/journal.jsonl")
PROPOSAL_PATH_TEXT = PRIMARY_PROPOSAL_V4_PATH.as_posix()
GRANT_PATH_TEXT = PRIMARY_GRANT_V4_PATH.as_posix()
JOURNAL_PATH_TEXT = JOURNAL_PATH.as_posix()
AUTHORITY_COMMIT_SHA = "58ce710c98847765cd22fd9a9b1c172fbf3147fc"
PROPOSAL_RECORD_SHA256 = "e1450fac9cc3ed9d811e632eb6dd7213c7991dcefd4c2281b5d97053e2541700"
GRANT_RECORD_SHA256 = "d165bb14ac96943dddde39fe8fab4522836aa258fdcc7d814ddc6987aab114d6"
PROPOSAL_FILE_SHA256 = "8b2badd0f3557d2c5e256be0e3ee1b1b1239b1c3c5dfb05e93ffc5b295bcb36e"
GRANT_FILE_SHA256 = "9ee762d474cd633e52f4f2723f14d69b7d2ff8d13e732e6e210520aab3859d1f"
JOURNAL_SHA256 = "4ea57ba5f3cf5add27cb1807dbf7f3df6fcabec6dd99e50dedfc1573652fd3a8"
JOURNAL_TAIL_SHA256 = "06e2f623e525d060a314530a3ba64d9faa219bd0c8fcdcda3e78052565e9645d"
CANDIDATE_ID = "32fc39a4133b953ab49e3b017b82654362b4dc121994cbb6b8f8596dac506f8f"
INCIDENT = "<agent error: ValueError: raw provider capture contains credential material>"
EXPECTED_EVENTS = (
    "run_started",
    "spend_reserved",
    "provider_dispatched",
    "provider_unknown",
    "incident",
)
_ZERO_SHA256 = "0" * 64


class V4PrimaryFailureClosure(AuthorityModel):
    schema_version: Literal["u8b-gate2-v2-primary-failure/v4"] = (
        "u8b-gate2-v2-primary-failure/v4"
    )
    authority_commit_sha: Literal[AUTHORITY_COMMIT_SHA] = AUTHORITY_COMMIT_SHA
    proposal_path: Literal[PROPOSAL_PATH_TEXT] = PROPOSAL_PATH_TEXT
    proposal_record_sha256: Literal[PROPOSAL_RECORD_SHA256] = PROPOSAL_RECORD_SHA256
    proposal_file_sha256: Literal[PROPOSAL_FILE_SHA256] = PROPOSAL_FILE_SHA256
    grant_path: Literal[GRANT_PATH_TEXT] = GRANT_PATH_TEXT
    grant_record_sha256: Literal[GRANT_RECORD_SHA256] = GRANT_RECORD_SHA256
    grant_file_sha256: Literal[GRANT_FILE_SHA256] = GRANT_FILE_SHA256
    journal_path: Literal[JOURNAL_PATH_TEXT] = JOURNAL_PATH_TEXT
    journal_sha256: Literal[JOURNAL_SHA256] = JOURNAL_SHA256
    journal_records: Literal[5] = 5
    journal_events: tuple[str, ...]
    journal_tail_record_sha256: Literal[JOURNAL_TAIL_SHA256] = JOURNAL_TAIL_SHA256
    journal_preserved_byte_for_byte: Literal[True] = True
    schedule_position: Literal[0] = 0
    candidate_id: Literal[CANDIDATE_ID] = CANDIDATE_ID
    incident: Literal[INCIDENT] = INCIDENT
    provider_calls_claude: Literal[1] = 1
    provider_calls_tinker: Literal[0] = 0
    admitted_results: Literal[0] = 0
    published_regrades: Literal[0] = 0
    output_available: Literal[False] = False
    provider_receipt_available: Literal[False] = False
    actual_provider_usage_available: Literal[False] = False
    terminal_report_provider_billed_cash_usd: Literal["0.00000000"] = "0.00000000"
    terminal_report_cash_source: Literal[
        "executor_summary_without_provider_receipt"
    ] = "executor_summary_without_provider_receipt"
    zero_cash_record_is_not_zero_usage_evidence: Literal[True] = True
    diagnostic_usage_usd: None = None
    retained_parent_liability_usd: Literal["0.80000000"] = "0.80000000"
    failed_position_conservative_debit_usd: Literal["0.69000000"] = "0.69000000"
    cumulative_retained_liability_usd: Literal["1.49000000"] = "1.49000000"
    raw_captures_published: Literal[0] = 0
    primary_closure_published: Literal[False] = False
    corpus_published: Literal[False] = False
    retry_authorized: Literal[False] = False
    resume_authorized: Literal[False] = False
    replacement_authorized: Literal[False] = False
    certification_possible: Literal[False] = False
    training_authorized: Literal[False] = False
    external_calls_during_closure: Literal[0] = 0
    status: Literal["FAILED/TERMINAL/NO_RESUME/NO_CERTIFICATION"] = (
        "FAILED/TERMINAL/NO_RESUME/NO_CERTIFICATION"
    )
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> V4PrimaryFailureClosure:
        if self.journal_events != EXPECTED_EVENTS:
            raise ValueError("V4 failure event sequence differs")
        expected = sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
        if self.record_sha256 != expected:
            raise ValueError("V4 failure closure digest differs")
        return self


def _last_commit_for(repo: Path, path: Path) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), "log", "-1", "--format=%H", "--", path.as_posix()],
        capture_output=True,
        check=True,
    )
    return result.stdout.decode().strip()


def build_v4_failure_closure(repo: Path) -> V4PrimaryFailureClosure:
    repo = repo.resolve()
    proposal_payload = (repo / PRIMARY_PROPOSAL_V4_PATH).read_bytes()
    grant_payload = (repo / PRIMARY_GRANT_V4_PATH).read_bytes()
    journal_path = repo / JOURNAL_PATH
    journal_payload = journal_path.read_bytes()

    proposal = validate_canonical_bytes(proposal_payload, PrimaryExecutionProposalV4)
    grant = validate_canonical_bytes(grant_payload, ExecutionGrantV4)
    if (
        proposal.record_sha256 != PROPOSAL_RECORD_SHA256
        or grant.record_sha256 != GRANT_RECORD_SHA256
        or grant.proposal_record_sha256 != proposal.record_sha256
        or sha256_bytes(proposal_payload) != PROPOSAL_FILE_SHA256
        or sha256_bytes(grant_payload) != GRANT_FILE_SHA256
        or _last_commit_for(repo, PRIMARY_GRANT_V4_PATH) != AUTHORITY_COMMIT_SHA
    ):
        raise ValueError("V4 proposal or grant authority differs")

    journal = Gate2V2Journal(journal_path)
    if (
        sha256_bytes(journal_payload) != JOURNAL_SHA256
        or len(journal.records) != 5
        or tuple(record.event_type for record in journal.records) != EXPECTED_EVENTS
        or journal.records[-1].record_sha256 != JOURNAL_TAIL_SHA256
    ):
        raise ValueError("V4 failed journal differs")
    started, reserved, dispatched, unknown, incident = journal.records
    if (
        started.payload.get("retained_liability_usd") != "0.80000000"
        or reserved.payload.get("maximum_debit_usd") != "0.69"
        or reserved.payload.get("schedule_position") != 0
        or dispatched.payload.get("candidate_id") != CANDIDATE_ID
        or dispatched.payload.get("family") != "claude"
        or unknown.payload.get("conservative_debit_usd") != "0.69"
        or unknown.payload.get("reason") != INCIDENT
        or incident.payload.get("reason") != INCIDENT
        or any(record.event_type == "episode_result" for record in journal.records)
    ):
        raise ValueError("V4 terminal incident details differ")
    replay = replay_runtime(journal_path, hard_cap_usd="110.04631040")
    if (
        replay.conservative_experiment_debit_usd != Decimal("1.49")
        or replay.unknown_usage_episodes != 1
        or replay.billed_cash_unavailable_episodes != 0
    ):
        raise ValueError("V4 retained-liability replay differs")

    run_dir = journal_path.parent
    raw_dir = run_dir / "raw"
    if raw_dir.exists() and any(raw_dir.iterdir()):
        raise ValueError("V4 unexpectedly contains a raw provider capture")
    if (run_dir / "closure.json").exists() or any(run_dir.glob("corpus*")):
        raise ValueError("V4 unexpectedly published a result or corpus closure")

    values = {"journal_events": EXPECTED_EVENTS}
    draft = V4PrimaryFailureClosure.model_construct(**values, record_sha256=_ZERO_SHA256)
    body = draft.model_dump(mode="python", exclude={"record_sha256"})
    closure = V4PrimaryFailureClosure(**body, record_sha256=sha256_digest(body))
    if (
        (repo / PRIMARY_PROPOSAL_V4_PATH).read_bytes() != proposal_payload
        or (repo / PRIMARY_GRANT_V4_PATH).read_bytes() != grant_payload
        or journal_path.read_bytes() != journal_payload
    ):
        raise RuntimeError("V4 authority or failed journal changed during closure")
    return closure


def write_v4_failure_closure(repo: Path) -> V4PrimaryFailureClosure:
    repo = repo.resolve()
    closure = build_v4_failure_closure(repo)
    payload = canonical_json_bytes(closure)
    destination = repo / FAILURE_CLOSURE_PATH
    if destination.exists() and destination.read_bytes() != payload:
        raise ValueError("refusing to replace divergent V4 failure closure")
    if not destination.exists():
        atomic_write(destination, payload)
    return closure


__all__ = [
    "FAILURE_CLOSURE_PATH",
    "V4PrimaryFailureClosure",
    "build_v4_failure_closure",
    "write_v4_failure_closure",
]
