"""Adversarial tests for repository-scoped U8 lineage availability."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

from lab.qualification.adapter_lineage import (
    AdapterIdentity,
    BaseModelIdentity,
    CandidateIdentity,
    LineageAssessmentStatus,
)
from lab.qualification.canonical import canonical_json_bytes, sha256_bytes
from lab.qualification.external_lineage_availability import (
    EXPECTED_MISSING_ARTIFACT_CODES,
    ExternalLineageAvailabilityAssessment,
    assess_u8_external_lineage_availability,
)

REPO = Path(__file__).resolve().parents[2]
R5SFT0_PATH = "tinker://b708d93e-a779-5a3b-8c0b-eb61fdc55ccd:train:0/sampler_weights/r5sft0-ep2"
R5SFT1_PATH = "tinker://2658f1bb-4f52-5f0f-8219-55805d8a6640:train:0/sampler_weights/r5sft1-ep3"


def _head() -> str:
    return subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=REPO,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.fixture(scope="module")
def assessment() -> ExternalLineageAvailabilityAssessment:
    return assess_u8_external_lineage_availability(
        repo=REPO,
        verifier_implementation_commit_sha=_head(),
    )


def test_current_repository_is_deterministically_incomplete(assessment) -> None:
    repeated = assess_u8_external_lineage_availability(
        repo=REPO,
        verifier_implementation_commit_sha=_head(),
    )

    assert assessment == repeated
    assert canonical_json_bytes(assessment) == canonical_json_bytes(repeated)
    assert assessment.status == LineageAssessmentStatus.INCOMPLETE
    assert assessment.verifier_implementation_commit_sha == _head()
    assert assessment.missing_artifact_codes == EXPECTED_MISSING_ARTIFACT_CODES
    assert assessment.missing_artifact_codes == tuple(
        sorted(set(assessment.missing_artifact_codes))
    )
    assert assessment.lineage_assessment.status == LineageAssessmentStatus.INCOMPLETE
    assert assessment.lineage_assessment.reasons == EXPECTED_MISSING_ARTIFACT_CODES
    assert assessment.lineage_assessment.receipt is None
    assert assessment.provider_calls == 0
    assert assessment.paid_cost_usd == 0.0
    assert assessment.claim_eligible is False
    assert assessment.round6_execution_authorized is False


def test_every_statement_is_bound_to_committed_hashed_evidence(assessment) -> None:
    evidence_hashes = set()
    for finding in assessment.findings:
        assert "repository" in finding.statement.casefold()
        assert finding.evidence
        assert tuple(item.path for item in finding.evidence) == tuple(
            sorted(item.path for item in finding.evidence)
        )
        for item in finding.evidence:
            payload = subprocess.run(
                [
                    "git",
                    "show",
                    f"{assessment.verifier_implementation_commit_sha}:{item.path}",
                ],
                cwd=REPO,
                check=True,
                capture_output=True,
            ).stdout
            assert item.verifier_implementation_commit_sha == (
                assessment.verifier_implementation_commit_sha
            )
            assert item.sha256 == sha256_bytes(payload)
            assert item.size_bytes == len(payload)
            evidence_hashes.add(item.sha256)

    for missing in assessment.missing_artifacts:
        assert missing.verifier_implementation_commit_sha == (
            assessment.verifier_implementation_commit_sha
        )
        assert set(missing.basis_artifact_sha256s) <= evidence_hashes
        tracked = subprocess.run(
            [
                "git",
                "ls-tree",
                "-r",
                "--name-only",
                assessment.verifier_implementation_commit_sha,
                "--",
                missing.expected_path,
            ],
            cwd=REPO,
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        assert tracked == ""


@pytest.mark.parametrize(
    ("adapter_id", "provider_path"),
    [
        ("round6-relabel-r5sft0", R5SFT0_PATH),
        ("round6-relabel-r5sft1", R5SFT1_PATH),
    ],
)
def test_historical_adapters_cannot_be_relabelled_as_u8_candidate(
    adapter_id: str,
    provider_path: str,
) -> None:
    candidate = CandidateIdentity(
        candidate_id=f"candidate-{adapter_id}",
        base_model=BaseModelIdentity(
            model_id="Qwen/Qwen3.5-4B",
            revision="a" * 40,
            weight_sha256="b" * 64,
        ),
        adapter=AdapterIdentity(
            adapter_id=adapter_id,
            immutable_weight_sha256="c" * 64,
            provider_sampler_path=provider_path,
        ),
    )

    with pytest.raises(ValueError, match="historical adapter.*relabelled"):
        assess_u8_external_lineage_availability(
            repo=REPO,
            verifier_implementation_commit_sha=_head(),
            candidate_claim=candidate,
        )


def test_assessment_cannot_be_marked_complete(assessment) -> None:
    with pytest.raises(ValueError, match="cannot request VERIFIED"):
        assess_u8_external_lineage_availability(
            repo=REPO,
            verifier_implementation_commit_sha=_head(),
            requested_status=LineageAssessmentStatus.VERIFIED,
        )

    payload = assessment.model_dump(mode="json")
    payload["status"] = "VERIFIED"
    with pytest.raises(ValidationError):
        ExternalLineageAvailabilityAssessment.model_validate(payload)
