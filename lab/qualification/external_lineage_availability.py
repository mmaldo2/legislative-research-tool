"""Repository-scoped availability assessment for U8 external adapter lineage.

This module never contacts a model or provider. It records only what the supplied
current Git commit proves: the historical adapters are not the U8 candidate and
the exact artifacts required to invoke the semantic lineage verifier are absent.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import Field, field_validator, model_validator

from .adapter_lineage import (
    AdapterLineageAssessment,
    CandidateIdentity,
    LineageAssessmentStatus,
)
from .canonical import sha256_bytes, sha256_digest
from .models import AuthorityModel

_COMMIT = re.compile(r"^[0-9a-f]{40}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_U8_BLOCKER = "external_adapter_lineage_completeness_unverified"

_R5SFT0_PATH = "tinker://b708d93e-a779-5a3b-8c0b-eb61fdc55ccd:train:0/sampler_weights/r5sft0-ep2"
_R5SFT1_PATH = "tinker://2658f1bb-4f52-5f0f-8219-55805d8a6640:train:0/sampler_weights/r5sft1-ep3"
_HISTORICAL_ADAPTER_IDS = frozenset({"r5sft0-ep2", "r5sft1-ep3"})
_HISTORICAL_ADAPTER_PATHS = frozenset({_R5SFT0_PATH, _R5SFT1_PATH})

_AUTHORITY_PATH = (
    "lab/qualification/external_lineage/round6_candidate/adapter_lineage_authority.json"
)
_CORPUS_PATH = (
    "lab/qualification/external_lineage/round6_candidate/corrected_training_corpus_manifest.json"
)
_PROVIDER_PATH = (
    "lab/qualification/external_lineage/round6_candidate/provider_evidence_envelope.json"
)

MissingArtifactCode = Literal[
    "applicable_canary_evidence_missing",
    "checkpoint_selection_evidence_missing",
    "corrected_corpus_manifest_missing",
    "exact_round6_candidate_identity_missing",
    "immutable_candidate_weight_identity_missing",
    "immutable_checkpoint_identity_missing",
    "provider_endpoint_identity_missing",
    "provider_no_fallback_evidence_missing",
    "provider_signed_binding_evidence_missing",
    "training_configuration_evidence_missing",
]

EXPECTED_MISSING_ARTIFACT_CODES: tuple[MissingArtifactCode, ...] = (
    "applicable_canary_evidence_missing",
    "checkpoint_selection_evidence_missing",
    "corrected_corpus_manifest_missing",
    "exact_round6_candidate_identity_missing",
    "immutable_candidate_weight_identity_missing",
    "immutable_checkpoint_identity_missing",
    "provider_endpoint_identity_missing",
    "provider_no_fallback_evidence_missing",
    "provider_signed_binding_evidence_missing",
    "training_configuration_evidence_missing",
)

_EXPECTED_PATH_BY_CODE: dict[MissingArtifactCode, str] = {
    "applicable_canary_evidence_missing": _PROVIDER_PATH,
    "checkpoint_selection_evidence_missing": _AUTHORITY_PATH,
    "corrected_corpus_manifest_missing": _CORPUS_PATH,
    "exact_round6_candidate_identity_missing": _AUTHORITY_PATH,
    "immutable_candidate_weight_identity_missing": _AUTHORITY_PATH,
    "immutable_checkpoint_identity_missing": _AUTHORITY_PATH,
    "provider_endpoint_identity_missing": _PROVIDER_PATH,
    "provider_no_fallback_evidence_missing": _PROVIDER_PATH,
    "provider_signed_binding_evidence_missing": _PROVIDER_PATH,
    "training_configuration_evidence_missing": _AUTHORITY_PATH,
}

FindingCode = Literal[
    "no_exact_fresh_round6_candidate_identity_in_repository",
    "r5sft0_ep2_withdrawn_and_ineligible",
    "r5sft1_ep3_pre_repair_continuation_not_u8_candidate",
]

_FINDING_STATEMENTS: dict[FindingCode, str] = {
    "no_exact_fresh_round6_candidate_identity_in_repository": (
        "The repository at the verifier commit contains no exact fresh Round-6 "
        "candidate identity; U7 remains blocked and names only a symbolic candidate role."
    ),
    "r5sft0_ep2_withdrawn_and_ineligible": (
        "The repository records r5sft0-ep2 as withdrawn, diagnostic-only historical "
        "evidence that is ineligible to become the Round-6 candidate."
    ),
    "r5sft1_ep3_pre_repair_continuation_not_u8_candidate": (
        "The repository records r5sft1-ep3 as pre-repair Round-5 continuation evidence, "
        "not as the exact U8-bound Round-6 candidate."
    ),
}

_FINDING_SOURCE_PATHS: dict[FindingCode, tuple[str, ...]] = {
    "no_exact_fresh_round6_candidate_identity_in_repository": tuple(
        sorted(
            (
                "lab/qualification/registry/phase1_pairwise2_u7r2_draft.json",
                "lab/qualification/specs/phase1_pairwise2_u7r2_profile.json",
                "lab/qualification/specs/round6_pairwise2_u7r2_experiment.json",
            )
        )
    ),
    "r5sft0_ep2_withdrawn_and_ineligible": tuple(
        sorted(
            (
                "docs/plans/2026-07-10-rev5.3-evaluator-seam-correction.md",
                "lab/experiments/arm_registry.py",
                "lab/qualification/experiment_spec.py",
                "lab/qualification/specs/round6_pairwise2_u7r2_experiment.json",
                "lab/runs/sft_r5sft0.json",
            )
        )
    ),
    "r5sft1_ep3_pre_repair_continuation_not_u8_candidate": tuple(
        sorted(
            (
                "docs/plans/2026-07-08-rev5.2-sft-v2-gate-prereg.md",
                "docs/plans/2026-07-10-rev5.3-evaluator-seam-correction.md",
                "lab/experiments/arm_registry.py",
                "lab/experiments/r5sft_run.py",
                "lab/runs/sft_r5sft1.json",
            )
        )
    ),
}


def validate_repository_relative_path(value: str, label: str) -> str:
    path = PurePosixPath(value)
    if (
        value != path.as_posix()
        or path.is_absolute()
        or not path.parts
        or ".." in path.parts
        or ":" in value
    ):
        raise ValueError(f"{label} must be a normalized repository-relative path")
    return value


def _commit(value: str) -> str:
    if not _COMMIT.fullmatch(value):
        raise ValueError("verifier commit must be a full lowercase Git commit")
    return value


class CommittedArtifactEvidence(AuthorityModel):
    schema_version: Literal["u8-committed-artifact-evidence/v1"] = (
        "u8-committed-artifact-evidence/v1"
    )
    path: str
    sha256: str
    size_bytes: int = Field(gt=0)
    verifier_implementation_commit_sha: str

    @field_validator("path")
    @classmethod
    def _path(cls, value: str) -> str:
        return validate_repository_relative_path(value, "committed evidence path")

    @field_validator("sha256")
    @classmethod
    def _hash(cls, value: str) -> str:
        if not _SHA256.fullmatch(value):
            raise ValueError("committed evidence requires a full lowercase SHA-256")
        return value

    @field_validator("verifier_implementation_commit_sha")
    @classmethod
    def _verifier_commit(cls, value: str) -> str:
        return _commit(value)


class RepositoryLineageFinding(AuthorityModel):
    schema_version: Literal["u8-repository-lineage-finding/v1"] = "u8-repository-lineage-finding/v1"
    code: FindingCode
    statement: str
    evidence: tuple[CommittedArtifactEvidence, ...]

    @model_validator(mode="after")
    def _exact_finding(self) -> RepositoryLineageFinding:
        if self.statement != _FINDING_STATEMENTS[self.code]:
            raise ValueError("repository finding statement differs from its exact code")
        paths = tuple(item.path for item in self.evidence)
        if paths != _FINDING_SOURCE_PATHS[self.code]:
            raise ValueError("repository finding evidence paths differ from the exact sources")
        commits = {item.verifier_implementation_commit_sha for item in self.evidence}
        if len(commits) != 1:
            raise ValueError("repository finding mixes verifier commits")
        return self


class MissingArtifactObservation(AuthorityModel):
    schema_version: Literal["u8-missing-lineage-artifact/v1"] = "u8-missing-lineage-artifact/v1"
    code: MissingArtifactCode
    expected_path: str
    state: Literal["absent_at_verifier_commit"] = "absent_at_verifier_commit"
    verifier_implementation_commit_sha: str
    basis_artifact_sha256s: tuple[str, ...]

    @field_validator("expected_path")
    @classmethod
    def _path(cls, value: str) -> str:
        return validate_repository_relative_path(value, "expected lineage artifact path")

    @field_validator("verifier_implementation_commit_sha")
    @classmethod
    def _verifier_commit(cls, value: str) -> str:
        return _commit(value)

    @field_validator("basis_artifact_sha256s")
    @classmethod
    def _basis_hashes(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if not value or value != tuple(sorted(set(value))):
            raise ValueError("missing-artifact basis hashes must be nonempty, sorted, and unique")
        if any(not _SHA256.fullmatch(item) for item in value):
            raise ValueError("missing-artifact basis requires full lowercase SHA-256s")
        return value

    @model_validator(mode="after")
    def _exact_expected_path(self) -> MissingArtifactObservation:
        if self.expected_path != _EXPECTED_PATH_BY_CODE[self.code]:
            raise ValueError("missing-artifact code differs from its expected path")
        return self


class ExternalLineageAvailabilityAssessment(AuthorityModel):
    schema_version: Literal["u8-external-lineage-availability/v1"] = (
        "u8-external-lineage-availability/v1"
    )
    scope: Literal["repository_evidence_only"] = "repository_evidence_only"
    status: Literal[LineageAssessmentStatus.INCOMPLETE] = LineageAssessmentStatus.INCOMPLETE
    verifier_implementation_commit_sha: str
    findings: tuple[RepositoryLineageFinding, ...]
    missing_artifact_codes: tuple[MissingArtifactCode, ...]
    missing_artifacts: tuple[MissingArtifactObservation, ...]
    lineage_assessment: AdapterLineageAssessment
    provider_calls: Literal[0] = 0
    paid_cost_usd: Literal[0.0] = 0.0
    claim_eligible: Literal[False] = False
    round6_execution_authorized: Literal[False] = False
    assessment_sha256: str

    @field_validator("verifier_implementation_commit_sha")
    @classmethod
    def _verifier_commit(cls, value: str) -> str:
        return _commit(value)

    @field_validator("assessment_sha256")
    @classmethod
    def _assessment_hash(cls, value: str) -> str:
        if not _SHA256.fullmatch(value):
            raise ValueError("assessment identity must be a full lowercase SHA-256")
        return value

    @model_validator(mode="after")
    def _fail_closed_exact_baseline(self) -> ExternalLineageAvailabilityAssessment:
        expected_findings = tuple(sorted(_FINDING_STATEMENTS))
        if tuple(item.code for item in self.findings) != expected_findings:
            raise ValueError("assessment must contain the exact sorted repository findings")
        if self.missing_artifact_codes != EXPECTED_MISSING_ARTIFACT_CODES:
            raise ValueError("assessment must contain the exact sorted missing-artifact codes")
        if tuple(item.code for item in self.missing_artifacts) != self.missing_artifact_codes:
            raise ValueError("missing-artifact observations differ from their exact codes")
        if any(
            item.verifier_implementation_commit_sha != self.verifier_implementation_commit_sha
            for finding in self.findings
            for item in finding.evidence
        ) or any(
            item.verifier_implementation_commit_sha != self.verifier_implementation_commit_sha
            for item in self.missing_artifacts
        ):
            raise ValueError("assessment evidence differs from the verifier commit")
        if (
            self.lineage_assessment.status != LineageAssessmentStatus.INCOMPLETE
            or self.lineage_assessment.reasons != self.missing_artifact_codes
            or self.lineage_assessment.receipt is not None
            or self.lineage_assessment.provider_calls != 0
            or self.lineage_assessment.cost_cents != 0
        ):
            raise ValueError("semantic lineage assessment is not the exact fail-closed result")
        payload = self.model_dump(mode="json", exclude={"assessment_sha256"})
        if self.assessment_sha256 != sha256_digest(payload):
            raise ValueError("availability assessment self identity differs")
        return self


class RepositoryLineageEvidenceError(RuntimeError):
    """Committed repository evidence moved or no longer supports this assessment."""


def _git(repo: Path, *args: str) -> bytes:
    try:
        return subprocess.run(
            ["git", *args],
            cwd=repo,
            check=True,
            capture_output=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        raise RepositoryLineageEvidenceError(
            f"unable to read committed repository evidence: git {' '.join(args)}"
        ) from exc


def _git_show(repo: Path, commit: str, path: str) -> bytes:
    return _git(repo, "show", f"{commit}:{path}")


def _tracked_paths(repo: Path, commit: str) -> frozenset[str]:
    payload = _git(repo, "ls-tree", "-r", "--name-only", "-z", commit)
    return frozenset(item.decode("utf-8") for item in payload.split(b"\0") if item)


def _artifact(
    repo: Path,
    commit: str,
    path: str,
) -> tuple[CommittedArtifactEvidence, bytes]:
    payload = _git_show(repo, commit, path)
    if not payload:
        raise RepositoryLineageEvidenceError(f"committed evidence is empty: {path}")
    return (
        CommittedArtifactEvidence(
            path=path,
            sha256=sha256_bytes(payload),
            size_bytes=len(payload),
            verifier_implementation_commit_sha=commit,
        ),
        payload,
    )


def _json(payload: bytes, path: str) -> dict[str, object]:
    try:
        value = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RepositoryLineageEvidenceError(
            f"committed evidence is not valid JSON: {path}"
        ) from exc
    if not isinstance(value, dict):
        raise RepositoryLineageEvidenceError(f"committed evidence is not a JSON object: {path}")
    return value


def _require_text(payload: bytes, path: str, *needles: str) -> None:
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise RepositoryLineageEvidenceError(f"committed evidence is not UTF-8: {path}") from exc
    missing = tuple(item for item in needles if item not in text)
    if missing:
        raise RepositoryLineageEvidenceError(
            f"committed evidence no longer supports the assessment: {path}: {missing}"
        )


def _validate_repository_statements(payloads: dict[str, bytes]) -> None:
    profile_path = "lab/qualification/specs/phase1_pairwise2_u7r2_profile.json"
    root_path = "lab/qualification/registry/phase1_pairwise2_u7r2_draft.json"
    spec_path = "lab/qualification/specs/round6_pairwise2_u7r2_experiment.json"
    profile = _json(payloads[profile_path], profile_path)
    root = _json(payloads[root_path], root_path)
    spec = _json(payloads[spec_path], spec_path)

    if (
        _U8_BLOCKER not in profile.get("blockers", [])
        or profile.get("claim_eligible") is not False
        or profile.get("round6_execution_authorized") is not False
        or _U8_BLOCKER not in root.get("blockers", [])
        or root.get("claim_eligible") is not False
        or root.get("round6_execution_authorized") is not False
    ):
        raise RepositoryLineageEvidenceError(
            "committed U7 authorities no longer preserve the external-lineage blocker"
        )

    historical = spec.get("historical_evidence")
    cells = spec.get("cells")
    if (
        not isinstance(historical, dict)
        or historical.get("adapter_id") != "r5sft0-ep2"
        or historical.get("permitted_use") != "diagnostic_only"
        or historical.get("statistical_weight") != 0
        or not isinstance(cells, list)
    ):
        raise RepositoryLineageEvidenceError(
            "committed experiment no longer records r5sft0-ep2 as diagnostic-only"
        )
    candidate_cells = tuple(
        cell for cell in cells if isinstance(cell, dict) and cell.get("cell_id") in {"C", "D"}
    )
    if len(candidate_cells) != 2 or any(
        cell.get("weights") != "round6_candidate_adapter"
        or "adapter_id" in cell
        or "provider_sampler_path" in cell
        for cell in candidate_cells
    ):
        raise RepositoryLineageEvidenceError(
            "committed experiment no longer exposes only a symbolic candidate role"
        )

    _require_text(
        payloads["lab/experiments/arm_registry.py"],
        "lab/experiments/arm_registry.py",
        '"r5sft0-ep2"',
        "WITHDRAWN",
        "fresh confirmatory",
        '"r5sft1-ep3"',
        "CONTINUATION-CAPABLE",
        "NOT gate-certified",
    )
    _require_text(
        payloads["lab/qualification/experiment_spec.py"],
        "lab/qualification/experiment_spec.py",
        'PROHIBITED_FAILED_ADAPTER = "r5sft0-ep2"',
        "failed historical adapter, not a Round-6 candidate",
        "cannot be relabelled as a candidate",
    )
    _require_text(
        payloads["docs/plans/2026-07-10-rev5.3-evaluator-seam-correction.md"],
        "docs/plans/2026-07-10-rev5.3-evaluator-seam-correction.md",
        "certification WITHDRAWN",
        "fresh confirmatory gate",
    )
    _require_text(
        payloads["docs/plans/2026-07-08-rev5.2-sft-v2-gate-prereg.md"],
        "docs/plans/2026-07-08-rev5.2-sft-v2-gate-prereg.md",
        "r5sft1-ep3",
        "continuation-capable",
        "not gate-certified",
    )
    _require_text(
        payloads["lab/experiments/r5sft_run.py"],
        "lab/experiments/r5sft_run.py",
        "r5sft1 is the user-ratified",
        "fresh 3-epoch retrain",
    )

    r5sft0 = _json(payloads["lab/runs/sft_r5sft0.json"], "lab/runs/sft_r5sft0.json")
    r5sft1 = _json(payloads["lab/runs/sft_r5sft1.json"], "lab/runs/sft_r5sft1.json")
    if _R5SFT0_PATH not in {
        item[1]
        for item in r5sft0.get("checkpoints", [])
        if isinstance(item, list) and len(item) > 1
    } or _R5SFT1_PATH not in {
        item[1]
        for item in r5sft1.get("checkpoints", [])
        if isinstance(item, list) and len(item) > 1
    }:
        raise RepositoryLineageEvidenceError(
            "historical run manifests no longer bind the exact adapter paths"
        )


def _reject_candidate_claim(candidate: CandidateIdentity) -> None:
    adapter = candidate.adapter
    if (
        adapter.adapter_id in _HISTORICAL_ADAPTER_IDS
        or adapter.provider_sampler_path in _HISTORICAL_ADAPTER_PATHS
    ):
        raise ValueError("historical adapter evidence cannot be relabelled as the U8 candidate")
    raise ValueError(
        "an uncommitted candidate claim cannot substitute for exact committed U8 evidence"
    )


def assess_u8_external_lineage_availability(
    *,
    repo: Path,
    verifier_implementation_commit_sha: str,
    candidate_claim: CandidateIdentity | None = None,
    requested_status: LineageAssessmentStatus = LineageAssessmentStatus.INCOMPLETE,
    allow_ancestor_commit: bool = False,
) -> ExternalLineageAvailabilityAssessment:
    """Assess only committed repository availability without provider calls."""

    repo = repo.resolve()
    commit = _commit(verifier_implementation_commit_sha)
    current_head = _git(repo, "rev-parse", "HEAD").decode("ascii").strip()
    if allow_ancestor_commit:
        _git(repo, "merge-base", "--is-ancestor", commit, current_head)
    elif current_head != commit:
        raise ValueError("verifier commit input must equal the current repository HEAD")
    if requested_status != LineageAssessmentStatus.INCOMPLETE:
        raise ValueError("availability assessment cannot request VERIFIED")
    if candidate_claim is not None:
        _reject_candidate_claim(candidate_claim)

    tracked = _tracked_paths(repo, commit)
    expected_missing_paths = frozenset(_EXPECTED_PATH_BY_CODE.values())
    present = tuple(sorted(expected_missing_paths & tracked))
    if present:
        raise RepositoryLineageEvidenceError(
            "lineage availability baseline changed; run the semantic lineage verifier: "
            + ", ".join(present)
        )

    required_sources = tuple(
        sorted({path for paths in _FINDING_SOURCE_PATHS.values() for path in paths})
    )
    absent_sources = tuple(path for path in required_sources if path not in tracked)
    if absent_sources:
        raise RepositoryLineageEvidenceError(
            "required committed repository evidence is absent: " + ", ".join(absent_sources)
        )

    artifact_by_path: dict[str, CommittedArtifactEvidence] = {}
    payload_by_path: dict[str, bytes] = {}
    for path in required_sources:
        artifact, payload = _artifact(repo, commit, path)
        artifact_by_path[path] = artifact
        payload_by_path[path] = payload
    _validate_repository_statements(payload_by_path)

    findings = tuple(
        RepositoryLineageFinding(
            code=code,
            statement=_FINDING_STATEMENTS[code],
            evidence=tuple(artifact_by_path[path] for path in _FINDING_SOURCE_PATHS[code]),
        )
        for code in sorted(_FINDING_STATEMENTS)
    )
    basis_hashes = tuple(sorted({item.sha256 for finding in findings for item in finding.evidence}))
    missing_artifacts = tuple(
        MissingArtifactObservation(
            code=code,
            expected_path=_EXPECTED_PATH_BY_CODE[code],
            verifier_implementation_commit_sha=commit,
            basis_artifact_sha256s=basis_hashes,
        )
        for code in EXPECTED_MISSING_ARTIFACT_CODES
    )
    lineage_assessment = AdapterLineageAssessment(
        status=LineageAssessmentStatus.INCOMPLETE,
        reasons=EXPECTED_MISSING_ARTIFACT_CODES,
    )
    values = {
        "schema_version": "u8-external-lineage-availability/v1",
        "scope": "repository_evidence_only",
        "status": LineageAssessmentStatus.INCOMPLETE,
        "verifier_implementation_commit_sha": commit,
        "findings": findings,
        "missing_artifact_codes": EXPECTED_MISSING_ARTIFACT_CODES,
        "missing_artifacts": missing_artifacts,
        "lineage_assessment": lineage_assessment,
        "provider_calls": 0,
        "paid_cost_usd": 0.0,
        "claim_eligible": False,
        "round6_execution_authorized": False,
    }
    return ExternalLineageAvailabilityAssessment(
        **values,
        assessment_sha256=sha256_digest(values),
    )


__all__ = [
    "EXPECTED_MISSING_ARTIFACT_CODES",
    "CommittedArtifactEvidence",
    "ExternalLineageAvailabilityAssessment",
    "MissingArtifactObservation",
    "RepositoryLineageEvidenceError",
    "RepositoryLineageFinding",
    "assess_u8_external_lineage_availability",
    "validate_repository_relative_path",
]
