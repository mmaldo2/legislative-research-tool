"""Tests for deterministic, non-certifying U8 blocked-status evidence."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

from lab.qualification.canonical import canonical_json_bytes, sha256_digest
from lab.qualification.u8_blocked_status import (
    BLOCKERS,
    U8BlockedStatus,
    build_u8_blocked_status,
    verify_u8_blocked_status,
)

REPO = Path(__file__).resolve().parents[2]
SOURCE_PATH = "lab/qualification/u8_blocked_status.py"


def _head() -> str:
    return subprocess.run(
        ["git", "-C", str(REPO), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _committed_builder_available() -> bool:
    result = subprocess.run(
        ["git", "-C", str(REPO), "show", f"HEAD:{SOURCE_PATH}"],
        check=False,
        capture_output=True,
    )
    return result.returncode == 0 and result.stdout == (REPO / SOURCE_PATH).read_bytes()


@pytest.fixture(scope="module")
def status() -> U8BlockedStatus:
    if not _committed_builder_available():
        pytest.skip("integration requires the builder to be committed as its own authority")
    return build_u8_blocked_status(repo=REPO, implementation_commit_sha=_head())


def test_blocked_record_is_exact_and_non_certifying(status: U8BlockedStatus) -> None:
    assert status.status == "blocked"
    assert status.qualification_state == "draft"
    assert status.blockers == BLOCKERS
    assert status.required_canary_count == 34
    assert status.exactly_classified_canary_count == 0
    assert status.required_mutation_count == 29
    assert status.killed_mutation_count == 0
    assert status.corrected_challenge_exact_count == 8
    assert status.verdicts.external_adapter_lineage_complete is False
    assert status.verdicts.u8_complete is False
    assert status.verdicts.u9_remains_required is True
    assert status.verdicts.claim_eligible is False
    assert status.verdicts.round6_execution_authorized is False
    assert status.reconstruction_provider_calls == 0
    assert status.reconstruction_paid_cost_usd == 0.0
    assert status.verdicts.u8_global_provider_call_status == "not_authenticated_by_local_record"


def test_two_builds_and_verification_are_byte_identical(status: U8BlockedStatus) -> None:
    repeated = build_u8_blocked_status(repo=REPO, implementation_commit_sha=_head())
    payload = canonical_json_bytes(status) + b"\n"
    assert canonical_json_bytes(repeated) + b"\n" == payload
    assert verify_u8_blocked_status(payload, repo=REPO, implementation_commit_sha=_head()) == status


def test_rehashed_claim_or_completion_relabel_is_rejected(status: U8BlockedStatus) -> None:
    payload = status.model_dump(mode="python")
    payload["verdicts"]["claim_eligible"] = True
    payload["verdicts"]["u8_complete"] = True
    payload["status"] = "complete"
    payload["status_sha256"] = sha256_digest(
        {key: value for key, value in payload.items() if key != "status_sha256"}
    )
    with pytest.raises(ValidationError):
        U8BlockedStatus.model_validate(payload)


def test_missing_or_reordered_blocker_is_rejected(status: U8BlockedStatus) -> None:
    payload = status.model_dump(mode="python")
    payload["blockers"] = tuple(reversed(payload["blockers"][:-1]))
    payload["status_sha256"] = sha256_digest(
        {key: value for key, value in payload.items() if key != "status_sha256"}
    )
    with pytest.raises(ValidationError, match="blocker population"):
        U8BlockedStatus.model_validate(payload)

    payload = status.model_dump(mode="python")
    payload["external_lineage_missing_artifact_codes"] = tuple(
        payload["external_lineage_missing_artifact_codes"][:-1]
    )
    payload["status_sha256"] = sha256_digest(
        {key: value for key, value in payload.items() if key != "status_sha256"}
    )
    with pytest.raises(ValidationError, match="missing-artifact population"):
        U8BlockedStatus.model_validate(payload)


def test_wrong_implementation_commit_is_rejected() -> None:
    if not _committed_builder_available():
        pytest.skip("integration requires the builder to be committed as its own authority")
    with pytest.raises(ValueError, match="must equal current HEAD"):
        build_u8_blocked_status(repo=REPO, implementation_commit_sha="0" * 40)
