from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

from lab.qualification.canonical import canonical_json_bytes
from lab.qualification.u8b_authority_correction import (
    HISTORICAL_AUTHORITY_SHA256S,
    REQUIRED_TINKER_NATIVE_PREDICATES,
    U8BAuthorityCorrection,
    assert_authority_precedes,
    build_u8b_authority_correction,
)


@pytest.fixture(scope="module")
def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def correction(repo_root: Path) -> U8BAuthorityCorrection:
    return build_u8b_authority_correction(repo_root)


def test_correction_preserves_historical_v1_authority_byte_for_byte(
    correction: U8BAuthorityCorrection,
) -> None:
    observed = {item.path: item.sha256 for item in correction.historical_authority}
    assert observed == HISTORICAL_AUTHORITY_SHA256S
    assert correction.historical_v1_meaning_unchanged is True
    assert correction.correction_is_append_only is True


def test_corrected_standard_is_exactly_tinker_native(
    correction: U8BAuthorityCorrection,
) -> None:
    assert correction.required_future_evidence == REQUIRED_TINKER_NATIVE_PREDICATES
    assert correction.threat_model.provider_assumption == "honest_but_fallible"
    assert correction.threat_model.malicious_provider_protected is False
    assert correction.threat_model.compromised_local_environment_protected is False
    assert correction.local_archive_hash_is_provider_signed is False
    assert correction.authenticated_api_capture_is_provider_signed is False
    assert correction.u9_approval_required_for_u8b is False
    assert correction.u9_role == "later_independent_reconstruction_and_review"


def test_correction_cannot_promote_or_spend(correction: U8BAuthorityCorrection) -> None:
    assert correction.provider_calls == 0
    assert correction.actual_cost_usd == 0.0
    assert correction.u8b_complete is False
    assert correction.round6_execution_authorized is False
    assert correction.u8c_authorized is False
    assert correction.u9_started is False


def test_correction_round_trips_only_as_canonical_bytes(
    correction: U8BAuthorityCorrection,
) -> None:
    payload = canonical_json_bytes(correction)
    assert U8BAuthorityCorrection.from_canonical_bytes(payload) == correction
    with pytest.raises(ValueError, match="noncanonical"):
        U8BAuthorityCorrection.from_canonical_bytes(
            json.dumps(correction.model_dump(mode="json"), indent=2).encode()
        )


def test_committed_correction_record_is_exact(
    repo_root: Path, correction: U8BAuthorityCorrection
) -> None:
    stored = (
        repo_root
        / "lab/qualification/specs/u8b_tinker_native_authority_correction.json"
    ).read_bytes()
    assert stored == canonical_json_bytes(correction)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("u9_approval_required_for_u8b", True),
        ("local_archive_hash_is_provider_signed", True),
        ("u8b_complete", True),
        ("provider_calls", 1),
    ],
)
def test_false_authority_semantics_are_rejected(
    correction: U8BAuthorityCorrection, field: str, value: object
) -> None:
    payload = correction.model_dump(mode="json")
    payload[field] = value
    with pytest.raises(ValidationError):
        U8BAuthorityCorrection.model_validate(payload)


def test_authority_ordering_requires_a_strict_ancestor(repo_root: Path) -> None:
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo_root,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    parent = subprocess.run(
        ["git", "rev-parse", "HEAD^"],
        cwd=repo_root,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    assert_authority_precedes(repo_root, parent, head)
    with pytest.raises(ValueError, match="strictly predate"):
        assert_authority_precedes(repo_root, head, head)
