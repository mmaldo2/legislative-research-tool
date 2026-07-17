from __future__ import annotations

import copy
from pathlib import Path

import pytest
from pydantic import ValidationError

from lab.qualification.canonical import canonical_json_bytes, sha256_digest
from lab.qualification.u8b_authority_correction import (
    AUTHORITY_COMMIT_SHA,
    assert_authority_precedes,
)
from lab.qualification.u8b_preflight_readiness import (
    BLOCKERS,
    IMPLEMENTATION_COMMIT_SHA,
    U8BPreflightReadiness,
    build_u8b_preflight_readiness,
)


@pytest.fixture(scope="module")
def repo() -> Path:
    return Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def readiness(repo: Path) -> U8BPreflightReadiness:
    return build_u8b_preflight_readiness(repo)


def _rehash(payload: dict[str, object]) -> dict[str, object]:
    payload["record_sha256"] = sha256_digest(
        {key: value for key, value in payload.items() if key != "record_sha256"}
    )
    return payload


def test_readiness_is_complete_but_every_execution_status_stays_false(
    readiness: U8BPreflightReadiness,
) -> None:
    assert readiness.preflight_status == "COMPLETE/BLOCKED_BEFORE_PROVIDER"
    assert readiness.corrected_tinker_native_verifier_ready is True
    assert readiness.candidate_created is False
    assert readiness.real_candidate_evidence_verified is False
    assert readiness.u8_status == "DRAFT/BLOCKED"
    assert readiness.u8_complete is False
    assert readiness.u8b_complete is False
    assert readiness.claim_eligible is False
    assert readiness.round6_execution_authorized is False
    assert readiness.u8c_freeze_or_execution_authorized is False
    assert readiness.u9_started is False
    assert readiness.provider_calls == 0
    assert readiness.external_cost_usd == "0.00"


def test_unavailable_outcomes_remain_null_and_blockers_are_exact(
    readiness: U8BPreflightReadiness,
) -> None:
    assert readiness.corrected_corpus_retained_rows is None
    assert readiness.corrected_corpus_rejected_rows is None
    assert readiness.exact_coverage_shortfalls is None
    assert readiness.selection_set_size is None
    assert readiness.selection_disjointness_proven is False
    assert readiness.smallest_balanced_selection_design_size == 11
    assert readiness.blockers == BLOCKERS


def test_authority_strictly_predates_bound_implementation(repo: Path) -> None:
    assert_authority_precedes(repo, AUTHORITY_COMMIT_SHA, IMPLEMENTATION_COMMIT_SHA)


def test_two_builds_and_committed_record_are_byte_identical(
    repo: Path, readiness: U8BPreflightReadiness
) -> None:
    repeated = build_u8b_preflight_readiness(repo)
    expected = canonical_json_bytes(readiness)
    assert canonical_json_bytes(repeated) == expected
    stored = repo / "lab/qualification/specs/u8b_preflight_readiness.json"
    assert stored.read_bytes() == expected
    assert U8BPreflightReadiness.model_validate_json(stored.read_bytes()) == readiness


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("u8_complete", True),
        ("u8b_complete", True),
        ("claim_eligible", True),
        ("round6_execution_authorized", True),
        ("u8c_freeze_or_execution_authorized", True),
        ("u9_started", True),
        ("provider_calls", 1),
        ("external_cost_usd", "0.01"),
        ("implementation_commit_sha", "0" * 40),
    ],
)
def test_rehashed_false_certification_or_authority_substitution_must_fire(
    readiness: U8BPreflightReadiness, field: str, value: object
) -> None:
    payload = readiness.model_dump(mode="json")
    payload[field] = value
    with pytest.raises(ValidationError):
        U8BPreflightReadiness.model_validate(_rehash(payload))


def test_rehashed_artifact_substitution_must_fire(
    readiness: U8BPreflightReadiness,
) -> None:
    payload = copy.deepcopy(readiness.model_dump(mode="json"))
    payload["artifacts"][0]["bytes_sha256"] = "f" * 64
    with pytest.raises(ValidationError, match="bindings"):
        U8BPreflightReadiness.model_validate_json(canonical_json_bytes(_rehash(payload)))
