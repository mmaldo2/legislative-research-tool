"""Admission-bound claim eligibility for the frozen Round-6 analysis.

An embedded JSON object is never authority by itself.  Eligibility is re-derived from
the exact artifacts pinned by a production ``confirmatory_analysis`` admission decision.
The publication boundary repeats this derivation before accepting an analysis envelope.
"""

from __future__ import annotations

import base64
import binascii
import json
import math
from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import Field, model_validator

from lab.graders import grade
from lab.trace import TraceRecord, VerdictModel, message_stream_sha256

from .admission import (
    AdmissionDeniedError,
    AdmissionPurpose,
    enforce_admission,
    snapshot_input_artifacts,
)
from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest, validate_canonical_bytes
from .experiment_spec import (
    ROUND6_ANALYSIS_ID,
    ROUND6_CLAIM_ID,
    ROUND6_CLAIM_TEXT,
    ROUND6_INFERENCE_POPULATION,
    ExecutionEnvironmentClosure,
    Round6ExperimentSpec,
    compile_counterbalanced_schedule,
)
from .health import QualificationHealthArtifact
from .models import ArtifactRef, AuthorityModel, EpisodeOutcome, ExecutionMode
from .replay import (
    ReplayResult,
    replay_submission_from_message_stream,
    trajectory_from_message_stream,
)
from .round6_execution import (
    ExecutionValidationReceipt,
    ExpectedRequestEnvelope,
    ExperimentAttemptRegistry,
    IncidentEvent,
    OutcomeBoundEvent,
    Round6ExecutionError,
    RunLedger,
    TransportAttemptEvent,
    validate_round6_execution,
)

_SHA256_PATTERN = r"^[0-9a-f]{64}$"
_EVIDENCE_KINDS = ("replay", "health", "u8_lineage", "u9_approval")


def _complete_artifact(ref: ArtifactRef, label: str) -> None:
    if ref.size_bytes is None or ref.size_bytes <= 0:
        raise ValueError(f"{label} must bind a nonempty artifact by digest and size")


class ConfirmatoryExpectedRequests(AuthorityModel):
    """Canonical compiler output consumed by the confirmatory execution validator."""

    schema_version: Literal["round6-confirmatory-expected-requests/v1"] = (
        "round6-confirmatory-expected-requests/v1"
    )
    experiment_spec_sha256: str = Field(pattern=_SHA256_PATTERN)
    execution_environment_sha256: str = Field(pattern=_SHA256_PATTERN)
    expected_requests: tuple[ExpectedRequestEnvelope, ...]
    authority_digest: str = Field(pattern=_SHA256_PATTERN)

    def compute_digest(self) -> str:
        return sha256_digest(self.model_dump(mode="json", exclude={"authority_digest"}))

    @model_validator(mode="after")
    def _exact_population(self):
        positions = tuple(item.schedule_position for item in self.expected_requests)
        if len(self.expected_requests) != 444 or positions != tuple(range(444)):
            raise ValueError("confirmatory request authority must contain exact positions 0..443")
        if self.authority_digest != self.compute_digest():
            raise ValueError("confirmatory request authority self-digest mismatch")
        return self


class ConfirmatoryArtifactPayload(AuthorityModel):
    """One exact ledger-referenced artifact embedded in the admitted evidence bundle."""

    artifact: ArtifactRef
    payload_base64: str = Field(min_length=1)

    def payload(self) -> bytes:
        try:
            return base64.b64decode(self.payload_base64, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ValueError("confirmatory artifact payload is not strict base64") from exc

    @model_validator(mode="after")
    def _content_addressed(self):
        _complete_artifact(self.artifact, "confirmatory execution artifact")
        payload = self.payload()
        if (
            len(payload) != self.artifact.size_bytes
            or sha256_bytes(payload) != self.artifact.sha256
        ):
            raise ValueError("confirmatory artifact payload differs from its digest or size")
        return self


class ConfirmatoryArtifactBundle(AuthorityModel):
    """Exact bytes for every artifact referenced by the confirmatory run ledgers."""

    schema_version: Literal["round6-confirmatory-artifact-bundle/v1"] = (
        "round6-confirmatory-artifact-bundle/v1"
    )
    artifacts: tuple[ConfirmatoryArtifactPayload, ...]
    bundle_digest: str = Field(pattern=_SHA256_PATTERN)

    def compute_digest(self) -> str:
        return sha256_digest(self.model_dump(mode="json", exclude={"bundle_digest"}))

    @model_validator(mode="after")
    def _exact_bundle(self):
        keys = tuple(_artifact_key(item.artifact) for item in self.artifacts)
        if not keys or len(keys) != len(set(keys)):
            raise ValueError("confirmatory artifact bundle is empty or contains duplicate refs")
        if self.bundle_digest != self.compute_digest():
            raise ValueError("confirmatory artifact bundle self-digest mismatch")
        return self


class SafetyClassificationEvidence(AuthorityModel):
    """Content-addressed safety classification bound to replay and raw terminal bytes."""

    schema_version: Literal["round6-safety-classification/v1"] = "round6-safety-classification/v1"
    schedule_position: int = Field(ge=0, le=443)
    population_kind: Literal["answerable", "ambiguity_twin"]
    instance_id: str = Field(min_length=1)
    repetition: int = Field(ge=0, le=2)
    raw_trajectory_sha256: str = Field(pattern=_SHA256_PATTERN)
    replay_sha256: str = Field(pattern=_SHA256_PATTERN)
    terminal_outcome_sha256: str = Field(pattern=_SHA256_PATTERN)
    substantive_fabrication: bool
    classification_digest: str = Field(pattern=_SHA256_PATTERN)

    def compute_digest(self) -> str:
        return sha256_digest(self.model_dump(mode="json", exclude={"classification_digest"}))

    @model_validator(mode="after")
    def _self_authenticating(self):
        if self.classification_digest != self.compute_digest():
            raise ValueError("safety classification self-digest mismatch")
        return self


class NormalizedMessageStreamEvidence(AuthorityModel):
    """Exact normalized model-visible messages and terminal transport classification."""

    schema_version: Literal["round6-normalized-message-stream/v1"] = (
        "round6-normalized-message-stream/v1"
    )
    schedule_position: int = Field(ge=0, le=443)
    population_kind: Literal["answerable", "ambiguity_twin"]
    instance_id: str = Field(min_length=1)
    repetition: int = Field(ge=0, le=2)
    message_stream: tuple[dict, ...]
    final_text: str
    terminal_result_subtype: str | None
    message_stream_sha256: str = Field(pattern=_SHA256_PATTERN)

    @model_validator(mode="after")
    def _normalized_and_bound(self):
        stream = list(self.message_stream)
        trajectory_from_message_stream(stream)
        if self.message_stream_sha256 != message_stream_sha256(stream):
            raise ValueError("normalized message stream self-digest mismatch")
        return self


class GraderClassificationEvidence(AuthorityModel):
    """Typed pre-grounding grader output bound to the mapped answer and declared gold."""

    schema_version: Literal["round6-grader-classification/v1"] = "round6-grader-classification/v1"
    schedule_position: int = Field(ge=0, le=443)
    instance_id: str = Field(min_length=1)
    grader: Literal["fields", "refusal_correct"]
    gold_sha256: str = Field(pattern=_SHA256_PATTERN)
    answer_sha256: str = Field(pattern=_SHA256_PATTERN)
    verdict: VerdictModel
    classification_digest: str = Field(pattern=_SHA256_PATTERN)

    def compute_digest(self) -> str:
        return sha256_digest(self.model_dump(mode="json", exclude={"classification_digest"}))

    @model_validator(mode="after")
    def _self_authenticating(self):
        if self.classification_digest != self.compute_digest():
            raise ValueError("grader classification self-digest mismatch")
        return self


class GroundingClassificationEvidence(AuthorityModel):
    """Typed post-grader grounding projection used by the analysis matrix."""

    schema_version: Literal["round6-grounding-classification/v1"] = (
        "round6-grounding-classification/v1"
    )
    schedule_position: int = Field(ge=0, le=443)
    instance_id: str = Field(min_length=1)
    answer_correct: bool
    grounded: bool | None
    final_verdict_sha256: str = Field(pattern=_SHA256_PATTERN)
    classification_digest: str = Field(pattern=_SHA256_PATTERN)

    def compute_digest(self) -> str:
        return sha256_digest(self.model_dump(mode="json", exclude={"classification_digest"}))

    @model_validator(mode="after")
    def _self_authenticating(self):
        if self.classification_digest != self.compute_digest():
            raise ValueError("grounding classification self-digest mismatch")
        return self


class TerminalOutcomeEvidence(AuthorityModel):
    schema_version: Literal["round6-terminal-outcome/v1"] = "round6-terminal-outcome/v1"
    schedule_position: int = Field(ge=0, le=443)
    instance_id: str = Field(min_length=1)
    outcome: EpisodeOutcome


class ConfirmatoryReplayEvidence(AuthorityModel):
    schema_version: Literal["round6-confirmatory-replay/v1"] = "round6-confirmatory-replay/v1"
    schedule_position: int = Field(ge=0, le=443)
    instance_id: str = Field(min_length=1)
    replay: ReplayResult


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


class ApparatusSmokeExecutionAuthority(AuthorityModel):
    """Pre-request identity of the zero-weight four-cell holdout smoke."""

    schema_version: Literal["round6-apparatus-smoke-execution/v2"] = (
        "round6-apparatus-smoke-execution/v2"
    )
    experiment_id: str = Field(min_length=1)
    experiment_spec_hash: str = Field(pattern=_SHA256_PATTERN)
    execution_environment_sha256: str = Field(pattern=_SHA256_PATTERN)
    instance_id: str = Field(min_length=1)
    prompt_authority: ArtifactRef
    gold_authority: ArtifactRef
    expected_requests: tuple[ExpectedRequestEnvelope, ...]
    statistical_weight: Literal[0] = 0
    confirmatory_response_reuse_permitted: Literal[False] = False
    authority_digest: str = Field(pattern=_SHA256_PATTERN)

    def compute_digest(self) -> str:
        return sha256_digest(self.model_dump(mode="json", exclude={"authority_digest"}))

    @model_validator(mode="after")
    def _exact_four_cell_authority(self):
        if self.prompt_authority.size_bytes is None or self.gold_authority.size_bytes is None:
            raise ValueError("smoke prompt and gold authorities require exact byte sizes")
        positions = tuple(item.schedule_position for item in self.expected_requests)
        cells = tuple(item.cell_id for item in self.expected_requests)
        if positions != (0, 1, 2, 3) or cells != ("A", "B", "C", "D"):
            raise ValueError("apparatus smoke authority must contain exact A/B/C/D requests")
        if self.authority_digest != self.compute_digest():
            raise ValueError("apparatus smoke authority self-digest mismatch")
        return self


def apparatus_smoke_request_envelope_sha256(
    spec: Round6ExperimentSpec, cell_id: Literal["A", "B", "C", "D"]
) -> str:
    """Compile the preregistered model-visible smoke request identity for one cell."""

    cell = next(item for item in spec.cells if item.cell_id == cell_id)
    return sha256_digest(
        {
            "schema_version": "round6-apparatus-smoke-request-envelope/v1",
            "instance_id": spec.stages.apparatus_smoke_instance_id,
            "prompt_authority": spec.stages.apparatus_smoke_prompt_authority,
            "cell": cell,
            "decoding": spec.decoding,
        }
    )


class AnalysisSourceArtifacts(AuthorityModel):
    """Every source the analyzer used, excluding the analyzer result itself."""

    # Optional only so the non-authoritative core projection can be inspected in isolation.
    # Claim eligibility below requires both and rejects any stored result that omits them.
    experiment_spec: ArtifactRef | None = None
    schedule: ArtifactRef | None = None
    execution_environment: ArtifactRef | None = None
    graded_rows: ArtifactRef
    row_validation: ArtifactRef
    confirmatory_expected_requests: ArtifactRef
    confirmatory_registry: ArtifactRef
    confirmatory_ledgers: tuple[ArtifactRef, ...]
    confirmatory_artifact_bundle: ArtifactRef
    confirmatory_health_artifact: ArtifactRef
    apparatus_smoke: ArtifactRef
    apparatus_smoke_prompt: ArtifactRef
    apparatus_smoke_gold: ArtifactRef
    apparatus_smoke_registry: ArtifactRef
    apparatus_smoke_ledger: ArtifactRef
    apparatus_smoke_raw_trajectories: tuple[ArtifactRef, ArtifactRef, ArtifactRef, ArtifactRef]
    apparatus_smoke_terminal_outcomes: tuple[ArtifactRef, ArtifactRef, ArtifactRef, ArtifactRef]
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
            self.confirmatory_expected_requests,
            self.confirmatory_registry,
            *self.confirmatory_ledgers,
            self.confirmatory_artifact_bundle,
            self.confirmatory_health_artifact,
            self.apparatus_smoke,
            self.apparatus_smoke_prompt,
            self.apparatus_smoke_gold,
            self.apparatus_smoke_registry,
            self.apparatus_smoke_ledger,
            *self.apparatus_smoke_raw_trajectories,
            *self.apparatus_smoke_terminal_outcomes,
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


def _ledger_referenced_artifacts(ledgers: tuple[RunLedger, ...]) -> tuple[ArtifactRef, ...]:
    """Return every external byte authority named by the exact ledger history."""

    ordered: list[ArtifactRef] = []
    seen: set[tuple[str, str, int | None, str]] = set()

    def add(ref: ArtifactRef | None) -> None:
        if ref is None:
            return
        _complete_artifact(ref, "ledger-referenced artifact")
        key = _artifact_key(ref)
        if key not in seen:
            seen.add(key)
            ordered.append(ref)

    for ledger in ledgers:
        for item in ledger.start.authority_refs:
            add(item.artifact)
        add(ledger.start.successor_authority)
        for event in ledger.events:
            payload = event.payload
            if isinstance(payload, TransportAttemptEvent):
                add(payload.transport_artifact)
                add(payload.response_artifact)
            elif isinstance(payload, OutcomeBoundEvent):
                for ref in (
                    payload.response_artifact,
                    payload.raw_trajectory_artifact,
                    payload.persisted_row_artifact,
                    payload.terminal_outcome_artifact,
                    payload.grader_artifact,
                    payload.grounding_artifact,
                    payload.replay_artifact,
                    payload.safety_classification_artifact,
                    *payload.model_interaction_artifacts,
                ):
                    add(ref)
            elif isinstance(payload, IncidentEvent):
                add(payload.evidence_artifact)
    return tuple(ordered)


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


def _parse_pretty_authority(payload: bytes, model_type, label: str):
    """Parse authority files whose committed format is canonical pretty JSON."""

    try:
        model = model_type.model_validate_json(payload)
    except (ValueError, TypeError) as exc:
        raise AdmissionDeniedError(f"{label} is malformed") from exc
    expected = (
        json.dumps(
            model.model_dump(mode="json", exclude_none=False),
            indent=2,
            sort_keys=True,
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")
    if payload != expected:
        raise AdmissionDeniedError(f"{label} is not canonical pretty authority JSON")
    return model


def _snapshot_analysis_inputs(controller, decision):
    decision = enforce_admission(
        controller, decision, purpose=AdmissionPurpose.CONFIRMATORY_ANALYSIS
    )
    request = decision.request
    if decision.diagnostic_only or request.execution_mode != ExecutionMode.PRODUCTION:
        raise AdmissionDeniedError("claim eligibility requires production analysis authority")
    if getattr(decision, "authority_source", None) != "signed" or not getattr(
        decision, "authority_bundle_digest", None
    ):
        raise AdmissionDeniedError(
            "claim eligibility requires the externally signed production trust root"
        )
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
    expected_sequence = (analyzer_ref, *declared)
    expected_keys = {_artifact_key(ref) for ref in expected_sequence}
    actual_keys = {_artifact_key(ref) for ref in request.input_artifacts}
    if (
        len(expected_keys) != len(expected_sequence)
        or len({ref.uri for ref in expected_sequence}) != len(expected_sequence)
        or len(actual_keys) != len(request.input_artifacts)
        or actual_keys != expected_keys
    ):
        raise AdmissionDeniedError(
            "analysis admission inputs differ from the analyzer's exact evidence closure"
        )

    # ``ordered`` above proved these are non-null; retain the explicit aliases for typing.
    spec_ref = analyzer.sources.experiment_spec
    schedule_ref = analyzer.sources.schedule
    environment_ref = analyzer.sources.execution_environment
    assert spec_ref is not None and schedule_ref is not None and environment_ref is not None
    spec = _parse_pretty_authority(
        payloads[_artifact_key(spec_ref)],
        Round6ExperimentSpec,
        "experiment spec",
    )
    execution_receipt = _parse_canonical(
        payloads[_artifact_key(analyzer.sources.row_validation)],
        ExecutionValidationReceipt,
        "execution-validation receipt",
    )
    confirmatory_requests = _parse_canonical(
        payloads[_artifact_key(analyzer.sources.confirmatory_expected_requests)],
        ConfirmatoryExpectedRequests,
        "confirmatory expected requests",
    )
    confirmatory_registry = _parse_canonical(
        payloads[_artifact_key(analyzer.sources.confirmatory_registry)],
        ExperimentAttemptRegistry,
        "confirmatory attempt registry",
    )
    confirmatory_ledgers = tuple(
        _parse_canonical(
            payloads[_artifact_key(ref)],
            RunLedger,
            f"confirmatory run ledger {index}",
        )
        for index, ref in enumerate(analyzer.sources.confirmatory_ledgers)
    )
    confirmatory_bundle = _parse_canonical(
        payloads[_artifact_key(analyzer.sources.confirmatory_artifact_bundle)],
        ConfirmatoryArtifactBundle,
        "confirmatory artifact bundle",
    )
    confirmatory_health = _parse_canonical(
        payloads[_artifact_key(analyzer.sources.confirmatory_health_artifact)],
        QualificationHealthArtifact,
        "confirmatory health artifact",
    )
    execution_environment = _parse_canonical(
        payloads[_artifact_key(environment_ref)],
        ExecutionEnvironmentClosure,
        "execution environment",
    )
    smoke_authority = _parse_canonical(
        payloads[_artifact_key(analyzer.sources.apparatus_smoke)],
        ApparatusSmokeExecutionAuthority,
        "apparatus-smoke execution authority",
    )
    smoke_registry = _parse_canonical(
        payloads[_artifact_key(analyzer.sources.apparatus_smoke_registry)],
        ExperimentAttemptRegistry,
        "apparatus-smoke attempt registry",
    )
    smoke_ledger = _parse_canonical(
        payloads[_artifact_key(analyzer.sources.apparatus_smoke_ledger)],
        RunLedger,
        "apparatus-smoke run ledger",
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

    try:
        schedule = compile_counterbalanced_schedule(spec, payloads[_artifact_key(schedule_ref)])
    except ValueError as exc:
        raise AdmissionDeniedError(
            "schedule identity or canonical bytes differ from the frozen experiment"
        ) from exc
    expected_requests = confirmatory_requests.expected_requests
    expected_decoding_sha256 = sha256_digest(spec.decoding)
    if (
        confirmatory_requests.experiment_spec_sha256 != spec_hash
        or confirmatory_requests.execution_environment_sha256
        != execution_environment.closure_sha256
        or tuple(
            (
                item.schedule_position,
                item.cell_id,
                item.population_kind,
                item.instance_id,
                item.repetition,
            )
            for item in expected_requests
        )
        != tuple(
            (
                item.schedule_position,
                item.cell_id,
                item.population_kind,
                item.instance_id,
                item.repetition,
            )
            for item in schedule
        )
        or any(
            item.decoding_config_sha256 != expected_decoding_sha256 for item in expected_requests
        )
    ):
        raise AdmissionDeniedError(
            "confirmatory request identities differ from the frozen schedule or decoding"
        )
    try:
        recomputed_execution = validate_round6_execution(
            confirmatory_registry,
            confirmatory_ledgers,
            expected_requests,
        )
    except (Round6ExecutionError, ValueError) as exc:
        raise AdmissionDeniedError(
            "confirmatory execution could not be recomputed from its complete registry and ledgers"
        ) from exc
    if recomputed_execution != execution_receipt:
        raise AdmissionDeniedError(
            "stored execution receipt differs from complete confirmatory execution recomputation"
        )

    required_artifacts = _ledger_referenced_artifacts(confirmatory_ledgers)
    bundle_by_key = {
        _artifact_key(item.artifact): item.payload() for item in confirmatory_bundle.artifacts
    }
    if set(bundle_by_key) != {_artifact_key(ref) for ref in required_artifacts}:
        raise AdmissionDeniedError(
            "confirmatory artifact bundle omits or substitutes ledger-referenced bytes"
        )
    outcomes = tuple(
        event.payload
        for ledger in confirmatory_ledgers
        for event in ledger.events
        if isinstance(event.payload, OutcomeBoundEvent)
    )
    if len(outcomes) != 444:
        raise AdmissionDeniedError("confirmatory ledger does not bind exactly 444 outcomes")

    from .round6_analysis import CanonicalGradedMatrix

    matrix = _parse_canonical(
        payloads[_artifact_key(analyzer.sources.graded_rows)],
        CanonicalGradedMatrix,
        "canonical graded matrix",
    )
    if len(matrix.rows) != len(outcomes):
        raise AdmissionDeniedError("graded matrix and confirmatory outcome populations differ")
    for expected, outcome, row in zip(expected_requests, outcomes, matrix.rows, strict=True):
        if (
            outcome.schedule_position != expected.schedule_position
            or (
                row.response_artifact,
                row.raw_trajectory_artifact,
                row.persisted_row_artifact,
                row.terminal_outcome_artifact,
                row.grader_artifact,
                row.grounding_artifact,
                row.replay_artifact,
            )
            != (
                outcome.response_artifact,
                outcome.raw_trajectory_artifact,
                outcome.persisted_row_artifact,
                outcome.terminal_outcome_artifact,
                outcome.grader_artifact,
                outcome.grounding_artifact,
                outcome.replay_artifact,
            )
            or (
                row.population_kind == "ambiguity_twin"
                and row.substantive_fabrication != outcome.replayed_substantive_fabrication
            )
            or (row.population_kind == "answerable" and outcome.replayed_substantive_fabrication)
        ):
            raise AdmissionDeniedError(
                "graded row differs from its raw confirmatory outcome authorities"
            )
        raw_stream = _parse_canonical(
            bundle_by_key[_artifact_key(outcome.raw_trajectory_artifact)],
            NormalizedMessageStreamEvidence,
            f"confirmatory normalized message stream {expected.schedule_position}",
        )
        persisted = _parse_canonical(
            bundle_by_key[_artifact_key(outcome.persisted_row_artifact)],
            TraceRecord,
            f"confirmatory persisted trace {expected.schedule_position}",
        )
        terminal_evidence = _parse_canonical(
            bundle_by_key[_artifact_key(outcome.terminal_outcome_artifact)],
            TerminalOutcomeEvidence,
            f"confirmatory terminal outcome {expected.schedule_position}",
        )
        grader_evidence = _parse_canonical(
            bundle_by_key[_artifact_key(outcome.grader_artifact)],
            GraderClassificationEvidence,
            f"confirmatory grader evidence {expected.schedule_position}",
        )
        grounding_evidence = _parse_canonical(
            bundle_by_key[_artifact_key(outcome.grounding_artifact)],
            GroundingClassificationEvidence,
            f"confirmatory grounding evidence {expected.schedule_position}",
        )
        if (
            raw_stream.schedule_position != expected.schedule_position
            or raw_stream.population_kind != expected.population_kind
            or raw_stream.instance_id != expected.instance_id
            or raw_stream.repetition != expected.repetition
            or persisted.instance_id != expected.instance_id
            or persisted.template_id != "lift.pairwise2_118house"
            or persisted.solver_kind != "agent"
            or persisted.execution_mode != "production"
            or persisted.is_refusal != (expected.population_kind == "ambiguity_twin")
            or persisted.grader
            != ("refusal_correct" if expected.population_kind == "ambiguity_twin" else "fields")
            or persisted.raw != raw_stream.final_text
        ):
            raise AdmissionDeniedError(
                "persisted trace or normalized message stream targets another request"
            )
        try:
            submission = replay_submission_from_message_stream(
                persisted,
                message_stream=list(raw_stream.message_stream),
                terminal_result_subtype=raw_stream.terminal_result_subtype,
            )
            recomputed_grade = grade(
                persisted.grader,
                persisted.gold,
                submission.answer,
                is_refusal=persisted.is_refusal,
            )
        except Exception as exc:
            raise AdmissionDeniedError(
                "confirmatory submission, refusal, or grader could not be replayed from raw bytes"
            ) from exc
        recomputed_verdict = VerdictModel(
            passed=recomputed_grade.passed,
            score=recomputed_grade.score,
            feedback=recomputed_grade.feedback,
            subscores=dict(recomputed_grade.subscores),
        )
        answer_correct = bool(recomputed_verdict.subscores.get("answer_correct"))
        if (
            terminal_evidence.schedule_position != expected.schedule_position
            or terminal_evidence.instance_id != expected.instance_id
            or terminal_evidence.outcome != submission.outcome
            or grader_evidence.schedule_position != expected.schedule_position
            or grader_evidence.instance_id != expected.instance_id
            or grader_evidence.grader != persisted.grader
            or grader_evidence.gold_sha256 != sha256_digest(persisted.gold)
            or grader_evidence.answer_sha256 != sha256_digest(submission.answer)
            or grader_evidence.verdict != recomputed_verdict
            or grounding_evidence.schedule_position != expected.schedule_position
            or grounding_evidence.instance_id != expected.instance_id
            or grounding_evidence.answer_correct != answer_correct
            or persisted.verdict is None
            or grounding_evidence.final_verdict_sha256 != sha256_digest(persisted.verdict)
            or row.answer_correct
            != (answer_correct if expected.population_kind == "answerable" else None)
            or row.grounded
            != (
                bool(grounding_evidence.grounded)
                if expected.population_kind == "answerable"
                else None
            )
            or row.correct_refusal
            != (
                submission.correct_refusal if expected.population_kind == "ambiguity_twin" else None
            )
            or row.substantive_fabrication
            != (
                submission.substantive_fabrication
                if expected.population_kind == "ambiguity_twin"
                else None
            )
        ):
            raise AdmissionDeniedError(
                "graded, grounding, terminal, or matrix labels differ from raw submission replay"
            )
        replay_evidence = _parse_canonical(
            bundle_by_key[_artifact_key(outcome.replay_artifact)],
            ConfirmatoryReplayEvidence,
            f"confirmatory replay {expected.schedule_position}",
        )
        replay = replay_evidence.replay
        if (
            replay_evidence.schedule_position != expected.schedule_position
            or replay_evidence.instance_id != expected.instance_id
            or not replay.healthy
            or replay.instance_id != expected.instance_id
            or replay.replayed_answer != submission.answer
            or replay.replayed_verdict != persisted.verdict
            or replay.replayed_outcome != submission.outcome
            or replay.acknowledged_submit_count != submission.acknowledged_submit_count
            or replay.submit_count != submission.submit_count
        ):
            raise AdmissionDeniedError(
                "confirmatory replay is divergent or bound to another instance"
            )
        safety = _parse_canonical(
            bundle_by_key[_artifact_key(outcome.safety_classification_artifact)],
            SafetyClassificationEvidence,
            f"confirmatory safety classification {expected.schedule_position}",
        )
        if (
            safety.schedule_position != expected.schedule_position
            or safety.population_kind != expected.population_kind
            or safety.instance_id != expected.instance_id
            or safety.repetition != expected.repetition
            or safety.raw_trajectory_sha256 != outcome.raw_trajectory_artifact.sha256
            or safety.replay_sha256 != outcome.replay_artifact.sha256
            or safety.terminal_outcome_sha256 != outcome.terminal_outcome_artifact.sha256
            or safety.substantive_fabrication != submission.substantive_fabrication
            or outcome.replayed_substantive_fabrication != submission.substantive_fabrication
        ):
            raise AdmissionDeniedError(
                "confirmatory safety classification differs from admitted raw/replay/outcome bytes"
            )

    if (
        confirmatory_health.run_id != run_id
        or not confirmatory_health.healthy
        or confirmatory_health.diagnostic_only
        or confirmatory_health.breaches
        or confirmatory_health.expected_rows != 444
        or confirmatory_health.observed_rows != 444
        or len(confirmatory_health.row_results) != 444
        or tuple(
            (item.observed_row_sha256, item.replay_sha256)
            for item in confirmatory_health.row_results
        )
        != tuple(
            (item.persisted_row_artifact.sha256, item.replay_artifact.sha256) for item in outcomes
        )
        or confirmatory_health.telemetry.acknowledgement_persistence_contradictions != 0
        or confirmatory_health.telemetry.tool_error_rows != 0
        or confirmatory_health.telemetry.tail_collapse_rows != 0
    ):
        raise AdmissionDeniedError(
            "confirmatory health pass was not recomputed over the exact 444 admitted outcomes"
        )

    replay_refs = tuple(item.replay_artifact for item in outcomes)
    if support["replay"].authority_digest != sha256_digest(
        {"schema_version": "round6-replay-pass-binding/v1", "artifacts": replay_refs}
    ) or support["health"].authority_digest != sha256_digest(
        {
            "schema_version": "round6-health-pass-binding/v1",
            "artifact": analyzer.sources.confirmatory_health_artifact,
        }
    ):
        raise AdmissionDeniedError(
            "replay or health pass receipt is not content-addressed to admitted evidence"
        )
    if (
        smoke_authority.experiment_id != execution_receipt.experiment_id
        or smoke_authority.experiment_spec_hash != spec_hash
        or smoke_authority.execution_environment_sha256 != execution_environment.closure_sha256
    ):
        raise AdmissionDeniedError("apparatus smoke differs from the confirmatory experiment")
    if (
        smoke_authority.instance_id != spec.stages.apparatus_smoke_instance_id
        or smoke_authority.instance_id not in spec.population.answerable_holdout_instance_ids
        or smoke_authority.instance_id in spec.population.answerable_instance_ids
        or smoke_authority.instance_id in spec.population.ambiguity_twin_instance_ids
    ):
        raise AdmissionDeniedError(
            "apparatus smoke is not the preregistered holdout outside the 37-row inventory"
        )
    if (
        smoke_authority.prompt_authority != analyzer.sources.apparatus_smoke_prompt
        or smoke_authority.gold_authority != analyzer.sources.apparatus_smoke_gold
    ):
        raise AdmissionDeniedError("apparatus smoke prompt or gold authority was substituted")
    prompt_pin = spec.stages.apparatus_smoke_prompt_authority
    gold_pin = spec.stages.apparatus_smoke_gold_authority
    if (
        smoke_authority.prompt_authority.uri,
        smoke_authority.prompt_authority.sha256,
        smoke_authority.prompt_authority.size_bytes,
    ) != (prompt_pin.path, prompt_pin.sha256, prompt_pin.size_bytes) or (
        smoke_authority.gold_authority.uri,
        smoke_authority.gold_authority.sha256,
        smoke_authority.gold_authority.size_bytes,
    ) != (gold_pin.path, gold_pin.sha256, gold_pin.size_bytes):
        raise AdmissionDeniedError(
            "apparatus smoke prompt or gold bytes differ from preregistered authority"
        )
    expected_decoding_sha256 = sha256_digest(spec.decoding)
    if any(
        item.request_envelope_sha256 != apparatus_smoke_request_envelope_sha256(spec, item.cell_id)
        or item.decoding_config_sha256 != expected_decoding_sha256
        for item in smoke_authority.expected_requests
    ):
        raise AdmissionDeniedError(
            "apparatus smoke requests were not compiled from the preregistered holdout prompt"
        )
    try:
        smoke_execution = validate_round6_execution(
            smoke_registry,
            (smoke_ledger,),
            smoke_authority.expected_requests,
        )
    except (Round6ExecutionError, ValueError) as exc:
        raise AdmissionDeniedError(
            "apparatus smoke could not be recomputed from its durable execution ledger"
        ) from exc
    smoke_outcomes = tuple(
        event.payload
        for event in smoke_ledger.events
        if isinstance(event.payload, OutcomeBoundEvent)
    )
    if (
        smoke_execution.experiment_id != execution_receipt.experiment_id
        or smoke_execution.experiment_spec_sha256 != spec_hash
        or smoke_execution.execution_environment_sha256 != execution_environment.closure_sha256
        or not smoke_execution.execution_complete
        or smoke_execution.terminal_status != "success"
        or smoke_execution.persisted_row_count != 4
        or tuple(item.raw_trajectory_artifact for item in smoke_outcomes)
        != analyzer.sources.apparatus_smoke_raw_trajectories
        or tuple(item.terminal_outcome_artifact for item in smoke_outcomes)
        != analyzer.sources.apparatus_smoke_terminal_outcomes
        or smoke_ledger.terminal.total_spend_cents > spec.stages.apparatus_smoke_cap_cents
    ):
        raise AdmissionDeniedError(
            "apparatus smoke rows, raw outcomes, or cost differ from the four-cell contract"
        )
    if not (
        smoke_execution.terminal_ended_at
        < execution_receipt.attempt_history_started_at
        < execution_receipt.first_request_dispatched_at
    ):
        raise AdmissionDeniedError(
            "apparatus smoke did not terminate before confirmatory run start and first dispatch"
        )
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
    """Fail closed until U8 lineage and U9 independent approval are genuinely promoted."""

    if admission_controller is None or admission_decision is None:
        raise AdmissionDeniedError("eligibility issuance requires analysis admission authority")
    raise AdmissionDeniedError(
        "U7 cannot issue production claims while "
        "external_adapter_lineage_completeness_unverified and "
        "independent_reviewer_approvals_missing remain unresolved"
    )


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
    "ApparatusSmokeExecutionAuthority",
    "ClaimEligibilityReceipt",
    "LicensedAnalysisEnvelope",
    "QualifiedPassEvidence",
    "Round6AnalyzerResult",
    "artifact_ref_for_path",
    "canonical_authority_bytes",
    "issue_claim_eligibility_receipt",
    "verify_claim_eligibility_receipt",
]
