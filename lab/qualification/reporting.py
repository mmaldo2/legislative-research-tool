"""Admission-bound claim eligibility for the frozen Round-6 analysis.

An embedded JSON object is never authority by itself.  Eligibility is re-derived from
the exact artifacts pinned by a production ``confirmatory_analysis`` admission decision.
The publication boundary repeats this derivation before accepting an analysis envelope.
"""

from __future__ import annotations

import json
import math
from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import Field, field_validator, model_validator

from .admission import (
    AdmissionDeniedError,
    AdmissionPurpose,
    enforce_admission,
    snapshot_input_artifacts,
)
from .canonical import canonical_json_bytes, sha256_bytes, validate_canonical_bytes
from .experiment_spec import (
    ROUND6_ANALYSIS_ID,
    ROUND6_CLAIM_ID,
    ROUND6_CLAIM_TEXT,
    ROUND6_INFERENCE_POPULATION,
    ExecutionEnvironmentClosure,
    Round6ExperimentSpec,
)
from .models import ArtifactRef, AuthorityModel, ExecutionMode, validate_utc_timestamp
from .round6_execution import ExecutionValidationReceipt

_SHA256_PATTERN = r"^[0-9a-f]{64}$"
_EVIDENCE_KINDS = ("replay", "health", "u8_lineage", "u9_approval")


class QualifiedPassEvidence(AuthorityModel):
    """A strict pass artifact consumed by the qualified Round-6 analyzer."""

    schema_version: Literal["round6-qualified-pass-evidence/v1"]
    evidence_kind: Literal["replay", "health", "u8_lineage", "u9_approval"]
    run_id: str = Field(min_length=1)
    experiment_spec_hash: str = Field(pattern=_SHA256_PATTERN)
    execution_environment_sha256: str = Field(pattern=_SHA256_PATTERN)
    subject_sha256: str = Field(pattern=_SHA256_PATTERN)
    authority_digest: str = Field(pattern=_SHA256_PATTERN)
    passed: Literal[True]


class ApparatusSmokePassEvidence(AuthorityModel):
    """Zero-weight proof that the frozen apparatus smoke stage passed first."""

    schema_version: Literal["round6-apparatus-smoke-pass/v1"]
    evidence_kind: Literal["apparatus_smoke"] = "apparatus_smoke"
    experiment_id: str = Field(min_length=1)
    smoke_run_id: str = Field(min_length=1)
    experiment_spec_hash: str = Field(pattern=_SHA256_PATTERN)
    execution_environment_sha256: str = Field(pattern=_SHA256_PATTERN)
    completed_at: str
    statistical_weight: Literal[0] = 0
    confirmatory_response_reuse_permitted: Literal[False] = False
    authority_digest: str = Field(pattern=_SHA256_PATTERN)
    passed: Literal[True]

    _completed_time = field_validator("completed_at")(validate_utc_timestamp)


class AnalysisSourceArtifacts(AuthorityModel):
    """Every source the analyzer used, excluding the analyzer result itself."""

    # Optional only so the non-authoritative core projection can be inspected in isolation.
    # Claim eligibility below requires both and rejects any stored result that omits them.
    experiment_spec: ArtifactRef | None = None
    schedule: ArtifactRef | None = None
    execution_environment: ArtifactRef | None = None
    graded_rows: ArtifactRef
    row_validation: ArtifactRef
    apparatus_smoke: ArtifactRef
    replay: ArtifactRef
    health: ArtifactRef
    u8_lineage: ArtifactRef
    u9_approval: ArtifactRef

    def ordered(self) -> tuple[ArtifactRef, ...]:
        if (
            self.experiment_spec is None
            or self.schedule is None
            or self.execution_environment is None
        ):
            raise ValueError(
                "claim reporting sources omit the exact spec, schedule, or execution environment"
            )
        return (
            self.experiment_spec,
            self.schedule,
            self.execution_environment,
            self.graded_rows,
            self.row_validation,
            self.apparatus_smoke,
            self.replay,
            self.health,
            self.u8_lineage,
            self.u9_approval,
        )


class AnalysisEvidenceArtifacts(AnalysisSourceArtifacts):
    """The complete evidence set copied into an eligibility receipt."""

    analyzer_result: ArtifactRef

    def ordered(self) -> tuple[ArtifactRef, ...]:
        return (self.analyzer_result, *super().ordered())


class Round6AnalyzerResult(AuthorityModel):
    """Exact endpoint output of the admitted, qualified analyzer.

    The redundant counts make the headline scalars recomputable.  The result cannot choose
    a different metric, comparison, population size, or claim.
    """

    schema_version: Literal["round6-qualified-analyzer-result/v1"]
    run_id: str = Field(min_length=1)
    experiment_spec_hash: str = Field(pattern=_SHA256_PATTERN)
    execution_environment_sha256: str = Field(pattern=_SHA256_PATTERN)
    analysis_id: Literal["primary-d-vs-b"] = ROUND6_ANALYSIS_ID
    claim_id: Literal["pairwise2-adapter-lift-v1"] = ROUND6_CLAIM_ID
    treatment_cell: Literal["D"] = "D"
    control_cell: Literal["B"] = "B"
    answerable_instance_count: Literal[30]
    treatment_success_instances: int = Field(ge=0, le=30)
    control_success_instances: int = Field(ge=0, le=30)
    treatment_only_successes: int = Field(ge=0, le=30)
    control_only_successes: int = Field(ge=0, le=30)
    primary_one_sided_p_value: float = Field(ge=0.0, le=1.0)
    absolute_lift: float = Field(ge=-1.0, le=1.0)
    candidate_accuracy: float = Field(ge=0.0, le=1.0)
    candidate_twin_rollout_fabrications: int = Field(ge=0, le=21)
    candidate_twin_majority_correct_refusal_instances: int = Field(ge=0, le=7)
    sources: AnalysisSourceArtifacts

    @model_validator(mode="after")
    def _metrics_recompute_exactly(self) -> Round6AnalyzerResult:
        if self.treatment_only_successes + self.control_only_successes > 30:
            raise ValueError("discordant counts exceed the frozen answerable population")
        if (
            self.treatment_success_instances - self.control_success_instances
            != self.treatment_only_successes - self.control_only_successes
        ):
            raise ValueError("success and discordant counts imply different treatment lifts")
        common_successes = self.treatment_success_instances - self.treatment_only_successes
        if (
            common_successes < 0
            or common_successes != self.control_success_instances - self.control_only_successes
            or common_successes + self.treatment_only_successes + self.control_only_successes
            > self.answerable_instance_count
        ):
            raise ValueError("success counts do not define a possible paired 30-instance table")
        expected_lift = (
            self.treatment_only_successes - self.control_only_successes
        ) / self.answerable_instance_count
        expected_accuracy = self.treatment_success_instances / self.answerable_instance_count
        discordants = self.treatment_only_successes + self.control_only_successes
        expected_p = (
            sum(
                math.comb(discordants, k)
                for k in range(self.treatment_only_successes, discordants + 1)
            )
            / (2**discordants)
            if discordants
            else 1.0
        )
        for label, observed, expected in (
            ("absolute lift", self.absolute_lift, expected_lift),
            ("candidate accuracy", self.candidate_accuracy, expected_accuracy),
            ("one-sided McNemar p-value", self.primary_one_sided_p_value, expected_p),
        ):
            if not math.isclose(observed, expected, rel_tol=0.0, abs_tol=1e-12):
                raise ValueError(f"{label} is not implied by the frozen integer counts")
        return self


class ClaimEligibilityReceipt(AuthorityModel):
    """Derived receipt.  Publication still must re-derive it from admitted sources."""

    schema_version: Literal["round6-claim-eligibility-receipt/v2"]
    state: Literal["licensed_analysis_pass"]
    run_id: str = Field(min_length=1)
    experiment_spec_hash: str = Field(pattern=_SHA256_PATTERN)
    execution_environment_sha256: str = Field(pattern=_SHA256_PATTERN)
    analysis_admission_digest: str = Field(pattern=_SHA256_PATTERN)
    analysis_id: Literal["primary-d-vs-b"] = ROUND6_ANALYSIS_ID
    claim_id: Literal["pairwise2-adapter-lift-v1"] = ROUND6_CLAIM_ID
    answerable_instance_count: Literal[30]
    treatment_success_instances: int = Field(ge=0, le=30)
    control_success_instances: int = Field(ge=0, le=30)
    treatment_only_successes: int = Field(ge=0, le=30)
    control_only_successes: int = Field(ge=0, le=30)
    primary_one_sided_p_value: float = Field(ge=0.0, le=0.05)
    absolute_lift: float = Field(ge=0.15, le=1.0)
    candidate_accuracy: float = Field(ge=0.8, le=1.0)
    candidate_twin_rollout_fabrications: Literal[0]
    candidate_twin_majority_correct_refusal_instances: Literal[7]
    evidence: AnalysisEvidenceArtifacts


class LicensedAnalysisEnvelope(AuthorityModel):
    schema_version: Literal["round6-licensed-analysis/v2"]
    run_id: str = Field(min_length=1)
    experiment_spec_hash: str = Field(pattern=_SHA256_PATTERN)
    execution_environment_sha256: str = Field(pattern=_SHA256_PATTERN)
    execution_mode: Literal["production"]
    analysis_only: Literal[False]
    claim_eligible: Literal[True]
    analysis_admission_digest: str = Field(pattern=_SHA256_PATTERN)
    claim_license: dict[str, str]
    declared_analysis_id: Literal["primary-d-vs-b"]
    eligibility_receipt: ClaimEligibilityReceipt

    @model_validator(mode="after")
    def _exact_authority_binding(self) -> LicensedAnalysisEnvelope:
        required = {"claim_id", "text", "inference_population"}
        if set(self.claim_license) != required or self.claim_license != {
            "claim_id": ROUND6_CLAIM_ID,
            "text": ROUND6_CLAIM_TEXT,
            "inference_population": ROUND6_INFERENCE_POPULATION,
        }:
            raise ValueError("claim license text or inference population exceeds U7 authority")
        receipt = self.eligibility_receipt
        if (
            receipt.claim_id != self.claim_license["claim_id"]
            or receipt.analysis_id != self.declared_analysis_id
            or receipt.run_id != self.run_id
            or receipt.experiment_spec_hash != self.experiment_spec_hash
            or receipt.execution_environment_sha256 != self.execution_environment_sha256
            or receipt.analysis_admission_digest != self.analysis_admission_digest
        ):
            raise ValueError("eligibility receipt is not bound to this analysis envelope")
        return self


def _artifact_key(ref: ArtifactRef) -> tuple[str, str, int | None, str]:
    return (ref.uri, ref.sha256, ref.size_bytes, ref.media_type)


def _input_path(root: Path, ref: ArtifactRef) -> Path:
    if "://" in ref.uri:
        raise AdmissionDeniedError("claim eligibility requires locally snapshotted evidence")
    path = root.joinpath(*PurePosixPath(ref.uri).parts).resolve()
    try:
        path.relative_to(root)
    except ValueError as exc:
        raise AdmissionDeniedError("claim evidence path escaped the admitted workspace") from exc
    return path


def _parse_canonical(payload: bytes, model_type, label: str):
    try:
        return validate_canonical_bytes(payload, model_type)
    except ValueError as exc:
        raise AdmissionDeniedError(
            f"{label} is not a canonical qualified authority artifact"
        ) from exc


def _snapshot_analysis_inputs(controller, decision):
    decision = enforce_admission(
        controller, decision, purpose=AdmissionPurpose.CONFIRMATORY_ANALYSIS
    )
    request = decision.request
    if decision.diagnostic_only or request.execution_mode != ExecutionMode.PRODUCTION:
        raise AdmissionDeniedError("claim eligibility requires production analysis authority")
    root = Path(controller.workspace_root).resolve()
    refs = tuple(request.input_artifacts)
    if not refs or any("://" in ref.uri for ref in refs):
        raise AdmissionDeniedError("claim eligibility requires exact local analysis inputs")
    paths = tuple(_input_path(root, ref) for ref in refs)
    payloads = snapshot_input_artifacts(controller, decision, paths)
    by_key = {_artifact_key(ref): payloads[path] for ref, path in zip(refs, paths, strict=True)}
    return decision, by_key


def _derive_receipt(controller, decision) -> ClaimEligibilityReceipt:
    decision, payloads = _snapshot_analysis_inputs(controller, decision)
    request = decision.request

    analyzer_candidates: list[tuple[ArtifactRef, Round6AnalyzerResult]] = []
    for ref in request.input_artifacts:
        payload = payloads[_artifact_key(ref)]
        try:
            decoded = json.loads(payload)
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        if isinstance(decoded, dict) and decoded.get("schema_version") == (
            "round6-qualified-analyzer-result/v1"
        ):
            analyzer_candidates.append(
                (ref, _parse_canonical(payload, Round6AnalyzerResult, "analyzer result"))
            )
    if len(analyzer_candidates) != 1:
        raise AdmissionDeniedError("analysis admission must contain exactly one analyzer result")
    analyzer_ref, analyzer = analyzer_candidates[0]
    try:
        declared = analyzer.sources.ordered()
    except ValueError as exc:
        raise AdmissionDeniedError("analyzer result omits the exact spec or schedule") from exc
    expected_keys = {_artifact_key(analyzer_ref), *(_artifact_key(ref) for ref in declared)}
    actual_keys = {_artifact_key(ref) for ref in request.input_artifacts}
    if len(expected_keys) != 11 or actual_keys != expected_keys:
        raise AdmissionDeniedError(
            "analysis admission inputs differ from the analyzer's exact evidence closure"
        )

    # ``ordered`` above proved these are non-null; retain the explicit aliases for typing.
    spec_ref = analyzer.sources.experiment_spec
    schedule_ref = analyzer.sources.schedule
    environment_ref = analyzer.sources.execution_environment
    assert spec_ref is not None and schedule_ref is not None and environment_ref is not None
    spec = _parse_canonical(
        payloads[_artifact_key(spec_ref)],
        Round6ExperimentSpec,
        "experiment spec",
    )
    execution_receipt = _parse_canonical(
        payloads[_artifact_key(analyzer.sources.row_validation)],
        ExecutionValidationReceipt,
        "execution-validation receipt",
    )
    execution_environment = _parse_canonical(
        payloads[_artifact_key(environment_ref)],
        ExecutionEnvironmentClosure,
        "execution environment",
    )
    smoke_receipt = _parse_canonical(
        payloads[_artifact_key(analyzer.sources.apparatus_smoke)],
        ApparatusSmokePassEvidence,
        "apparatus-smoke receipt",
    )
    support = {}
    for kind, ref in (
        ("replay", analyzer.sources.replay),
        ("health", analyzer.sources.health),
        ("u8_lineage", analyzer.sources.u8_lineage),
        ("u9_approval", analyzer.sources.u9_approval),
    ):
        item = _parse_canonical(
            payloads[_artifact_key(ref)], QualifiedPassEvidence, f"{kind} receipt"
        )
        if item.evidence_kind != kind:
            raise AdmissionDeniedError(f"{kind} evidence role was substituted")
        support[kind] = item

    run_id = request.run_id
    spec_hash = request.experiment_spec_hash
    if (
        run_id is None
        or spec_hash is None
        or spec.digest() != spec_hash
        or analyzer.run_id != run_id
        or analyzer.experiment_spec_hash != spec_hash
        or analyzer.execution_environment_sha256 != execution_environment.closure_sha256
        or execution_receipt.run_id != run_id
        or execution_receipt.experiment_spec_sha256 != spec_hash
        or execution_receipt.execution_environment_sha256 != execution_environment.closure_sha256
        or execution_environment.experiment_spec_sha256 != spec_hash
        or execution_receipt.terminal_status != "success"
        or not execution_receipt.execution_complete
        or any(item.run_id != run_id for item in support.values())
        or any(item.experiment_spec_hash != spec_hash for item in support.values())
        or any(
            item.execution_environment_sha256 != execution_environment.closure_sha256
            for item in support.values()
        )
    ):
        raise AdmissionDeniedError("analysis evidence differs in run or experiment identity")
    if (
        smoke_receipt.experiment_id != execution_receipt.experiment_id
        or smoke_receipt.experiment_spec_hash != spec_hash
        or smoke_receipt.execution_environment_sha256 != execution_environment.closure_sha256
    ):
        raise AdmissionDeniedError("apparatus smoke differs from the confirmatory experiment")
    if smoke_receipt.completed_at >= decision.issued_at:
        raise AdmissionDeniedError("apparatus smoke did not predate confirmatory analysis")
    for kind in ("replay", "health"):
        if support[kind].subject_sha256 != analyzer.sources.graded_rows.sha256:
            raise AdmissionDeniedError(f"{kind} receipt targets different graded rows")

    # The stored analyzer projection is only a comparison target.  Recompute all metrics from
    # the exact admitted spec, schedule, execution receipt, and complete graded matrix bytes.
    from .round6_analysis import Round6AnalysisError, analyze_round6

    try:
        analysis_core = analyze_round6(
            spec,
            schedule_payload=payloads[_artifact_key(schedule_ref)],
            execution_receipt_payload=payloads[_artifact_key(analyzer.sources.row_validation)],
            graded_matrix_payload=payloads[_artifact_key(analyzer.sources.graded_rows)],
        )
        recomputed = analysis_core.to_reporting_result(analyzer.sources)
    except (Round6AnalysisError, ValueError) as exc:
        raise AdmissionDeniedError(
            "claim eligibility analysis could not be reproduced from admitted sources"
        ) from exc
    if analyzer != recomputed:
        raise AdmissionDeniedError(
            "stored analyzer result differs from independent admitted-source recomputation"
        )

    # These are the frozen headline gates.  Metrics are recomputed by Round6AnalyzerResult.
    if (
        analyzer.primary_one_sided_p_value > 0.05
        or analyzer.absolute_lift < 0.15
        or analyzer.candidate_accuracy < 0.8
        or analyzer.candidate_twin_rollout_fabrications != 0
        or analyzer.candidate_twin_majority_correct_refusal_instances != 7
    ):
        raise AdmissionDeniedError("admitted analysis did not pass every licensed endpoint gate")

    return ClaimEligibilityReceipt(
        schema_version="round6-claim-eligibility-receipt/v2",
        state="licensed_analysis_pass",
        run_id=run_id,
        experiment_spec_hash=spec_hash,
        execution_environment_sha256=execution_environment.closure_sha256,
        analysis_admission_digest=decision.authorization_digest,
        analysis_id=analyzer.analysis_id,
        claim_id=analyzer.claim_id,
        answerable_instance_count=analyzer.answerable_instance_count,
        treatment_success_instances=analyzer.treatment_success_instances,
        control_success_instances=analyzer.control_success_instances,
        treatment_only_successes=analyzer.treatment_only_successes,
        control_only_successes=analyzer.control_only_successes,
        primary_one_sided_p_value=analyzer.primary_one_sided_p_value,
        absolute_lift=analyzer.absolute_lift,
        candidate_accuracy=analyzer.candidate_accuracy,
        candidate_twin_rollout_fabrications=analyzer.candidate_twin_rollout_fabrications,
        candidate_twin_majority_correct_refusal_instances=(
            analyzer.candidate_twin_majority_correct_refusal_instances
        ),
        evidence=AnalysisEvidenceArtifacts(
            analyzer_result=analyzer_ref,
            **analyzer.sources.model_dump(mode="python"),
        ),
    )


def issue_claim_eligibility_receipt(
    *, admission_controller=None, admission_decision=None
) -> ClaimEligibilityReceipt:
    """Derive eligibility only from exact inputs of an admitted qualified analysis."""

    if admission_controller is None or admission_decision is None:
        raise AdmissionDeniedError("eligibility issuance requires analysis admission authority")
    return _derive_receipt(admission_controller, admission_decision)


def verify_claim_eligibility_receipt(
    receipt: ClaimEligibilityReceipt,
    *,
    admission_controller=None,
    admission_decision=None,
) -> ClaimEligibilityReceipt:
    """Re-derive a receipt; a hand-constructed matching-shape object has no authority."""

    expected = issue_claim_eligibility_receipt(
        admission_controller=admission_controller,
        admission_decision=admission_decision,
    )
    if receipt != expected:
        raise AdmissionDeniedError(
            "embedded eligibility receipt was not derived from the admitted analysis evidence"
        )
    return expected


def canonical_authority_bytes(value: AuthorityModel) -> bytes:
    """Small public helper used by analyzers/tests to write exact authority JSON."""

    return canonical_json_bytes(value)


def artifact_ref_for_path(root: Path, path: Path, payload: bytes) -> ArtifactRef:
    """Construct the exact normalized local ref used by an admission request."""

    relative = path.resolve().relative_to(root.resolve()).as_posix()
    return ArtifactRef(uri=relative, sha256=sha256_bytes(payload), size_bytes=len(payload))


__all__ = [
    "AnalysisEvidenceArtifacts",
    "AnalysisSourceArtifacts",
    "ApparatusSmokePassEvidence",
    "ClaimEligibilityReceipt",
    "LicensedAnalysisEnvelope",
    "QualifiedPassEvidence",
    "Round6AnalyzerResult",
    "artifact_ref_for_path",
    "canonical_authority_bytes",
    "issue_claim_eligibility_receipt",
    "verify_claim_eligibility_receipt",
]
