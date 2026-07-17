from __future__ import annotations

import copy
import json
import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

from lab.qualification.canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from lab.qualification.u8b_source_authority_correction import (
    EVIDENCE_HIERARCHY,
    HISTORICAL_CORPUS_AUTHORITIES,
    PREDECESSOR_EVIDENCE_SHA256S,
    U8BSourceAuthorityCorrection,
    build_u8b_source_authority_correction,
)


@pytest.fixture(scope="module")
def repo() -> Path:
    return Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def correction(repo: Path) -> U8BSourceAuthorityCorrection:
    return build_u8b_source_authority_correction(repo)


def test_correction_preserves_every_predecessor_record_byte_for_byte(
    repo: Path, correction: U8BSourceAuthorityCorrection
) -> None:
    observed = tuple((item.path, item.sha256) for item in correction.predecessor_evidence)
    assert observed == tuple(PREDECESSOR_EVIDENCE_SHA256S.items())
    for path, expected_sha256 in PREDECESSOR_EVIDENCE_SHA256S.items():
        assert sha256_bytes((repo / path).read_bytes()) == expected_sha256


def test_historical_manifest_bytes_are_bound_to_their_prospective_commits(
    repo: Path, correction: U8BSourceAuthorityCorrection
) -> None:
    observed = tuple(
        (
            item.source_id,
            item.manifest_path,
            item.manifest_commit_sha,
            item.manifest_sha256,
            item.corpus_path,
            item.corpus_hash_datum_level,
        )
        for item in correction.historical_corpus_authority
    )
    expected = tuple(
        (
            item.source_id,
            item.manifest_path,
            item.manifest_commit_sha,
            item.manifest_sha256,
            item.corpus_path,
            item.corpus_hash_datum_level,
        )
        for item in HISTORICAL_CORPUS_AUTHORITIES
    )
    assert observed == expected
    for item in correction.historical_corpus_authority:
        committed = subprocess.run(
            ["git", "show", f"{item.manifest_commit_sha}:{item.manifest_path}"],
            cwd=repo,
            check=True,
            capture_output=True,
        ).stdout
        assert sha256_bytes(committed) == item.manifest_sha256
        assert json.loads(committed) == json.loads((repo / item.manifest_path).read_bytes())


def test_evidence_hierarchy_and_raw_artifact_non_authority_are_exact(
    correction: U8BSourceAuthorityCorrection,
) -> None:
    assert correction.evidence_hierarchy == EVIDENCE_HIERARCHY
    assert correction.training_object == "authenticated_exported_sft_conversation"
    assert correction.raw_trajectory_can_establish_eligibility is False
    assert correction.raw_trajectory_can_establish_correctness is False
    assert correction.raw_trajectory_can_establish_grounding is False
    assert correction.raw_trajectory_can_establish_non_exposure is False
    assert correction.raw_trajectory_may_expand_exposure is True
    assert correction.unknown_generator_support_is_fully_exposed is True


def test_correction_is_pre_outcome_and_cannot_authorize_or_spend(
    correction: U8BSourceAuthorityCorrection,
) -> None:
    assert correction.triggered_by == "local_historical_raw_availability_failure"
    assert correction.before_training is True
    assert correction.before_provider_contact is True
    assert correction.before_candidate_creation is True
    assert correction.before_scientific_outcomes is True
    assert correction.provider_calls == 0
    assert correction.actual_cost_usd == "0.00"
    assert correction.candidate_created is False
    assert correction.u8b_complete is False
    assert correction.round6_execution_authorized is False


def test_correction_is_canonical_deterministic_and_matches_stored_spec(
    repo: Path, correction: U8BSourceAuthorityCorrection
) -> None:
    repeated = build_u8b_source_authority_correction(repo)
    payload = canonical_json_bytes(correction)
    assert canonical_json_bytes(repeated) == payload
    stored = repo / "lab/qualification/specs/u8b_source_authority_correction.json"
    assert stored.read_bytes() == payload
    assert U8BSourceAuthorityCorrection.model_validate_json(payload) == correction


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("correction_is_append_only", False),
        ("raw_trajectory_can_establish_eligibility", True),
        ("unknown_generator_support_is_fully_exposed", False),
        ("candidate_created", True),
        ("round6_execution_authorized", True),
        ("provider_calls", 1),
    ],
)
def test_rehashed_false_authority_or_promotion_must_fire(
    correction: U8BSourceAuthorityCorrection, field: str, value: object
) -> None:
    payload = copy.deepcopy(correction.model_dump(mode="json"))
    payload[field] = value
    payload["record_sha256"] = sha256_digest(
        {key: item for key, item in payload.items() if key != "record_sha256"}
    )
    with pytest.raises(ValidationError):
        U8BSourceAuthorityCorrection.model_validate_json(canonical_json_bytes(payload))
