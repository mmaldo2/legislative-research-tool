"""Strict immutable schemas for the qualification authority boundary."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class AuthorityModel(BaseModel):
    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        strict=True,
        validate_default=True,
    )


class ComponentKind(StrEnum):
    TASK = "task"
    SOURCE = "source"
    GOLD = "gold"
    TOOL = "tool"
    TOOL_SURFACE = "tool_surface"
    SUBMISSION_SCHEMA = "submission_schema"
    EVALUATOR = "evaluator"
    GROUNDING = "grounding"
    ANALYZER = "analyzer"
    BACKEND = "backend"
    MODEL = "model"
    MODEL_ADAPTER = "model_adapter"
    HARNESS_CONFIG = "harness_config"


class QualificationState(StrEnum):
    DRAFT = "draft"
    QUALIFIED = "qualified"
    SUSPENDED = "suspended"
    RETIRED = "retired"


class ExecutionMode(StrEnum):
    QUALIFICATION_ONLY = "qualification_only"
    PRODUCTION = "production"


class EvidenceStatus(StrEnum):
    MISSING = "missing"
    PRESENT = "present"
    FAILED = "failed"
    STALE = "stale"


class AttestationResult(StrEnum):
    PASS = "pass"
    FAIL = "fail"


class ApprovalDecision(StrEnum):
    APPROVED = "approved"
    REJECTED = "rejected"


def validate_utc_timestamp(value: str) -> str:
    if not value.endswith("Z"):
        raise ValueError("timestamp must be canonical UTC ending in Z")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise ValueError("timestamp must be valid RFC3339 UTC") from exc
    if parsed.tzinfo != UTC or parsed.microsecond:
        raise ValueError("timestamp must use UTC with whole-second precision")
    if parsed.strftime("%Y-%m-%dT%H:%M:%SZ") != value:
        raise ValueError("timestamp must use canonical YYYY-MM-DDTHH:MM:SSZ form")
    return value


class ComponentIdentity(AuthorityModel):
    kind: ComponentKind
    name: str = Field(min_length=1)
    version: str = Field(min_length=1)


class ArtifactRef(AuthorityModel):
    uri: str = Field(min_length=1)
    sha256: str
    size_bytes: int | None = Field(default=None, ge=0)
    media_type: str = "application/json"

    @field_validator("sha256")
    @classmethod
    def _full_sha256(cls, value: str) -> str:
        if not _SHA256.fullmatch(value):
            raise ValueError("sha256 must be 64 lowercase hexadecimal characters")
        return value

    @model_validator(mode="after")
    def _uri_matches_digest(self) -> ArtifactRef:
        if self.uri.startswith("cas://sha256/") and self.uri.rsplit("/", 1)[-1] != self.sha256:
            raise ValueError("CAS URI digest does not match sha256")
        return self


class EvidenceBinding(AuthorityModel):
    key: str = Field(min_length=1)
    status: EvidenceStatus
    artifact: ArtifactRef | None = None
    note: str | None = None

    @model_validator(mode="after")
    def _artifact_matches_status(self) -> EvidenceBinding:
        if self.status == EvidenceStatus.PRESENT and self.artifact is None:
            raise ValueError("present evidence requires an artifact")
        if self.status != EvidenceStatus.PRESENT and self.artifact is not None:
            raise ValueError("non-present evidence cannot bind an artifact")
        return self


class ComponentRef(AuthorityModel):
    component: ComponentIdentity
    record: ArtifactRef


class ApprovalBinding(AuthorityModel):
    key: str = Field(min_length=1)
    artifact: ArtifactRef


class VerifierTrust(AuthorityModel):
    component_kind: ComponentKind
    dimension: str = Field(min_length=1)
    implementation_sha256: str

    @field_validator("implementation_sha256")
    @classmethod
    def _implementation_hash(cls, value: str) -> str:
        if not _SHA256.fullmatch(value):
            raise ValueError("implementation_sha256 must be a full lowercase SHA-256")
        return value


class ReviewerTrust(AuthorityModel):
    approval_kind: str = Field(min_length=1)
    reviewer_id: str = Field(min_length=1)
    public_key_hex: str

    @field_validator("public_key_hex")
    @classmethod
    def _ed25519_key(cls, value: str) -> str:
        if not re.fullmatch(r"[0-9a-f]{64}", value):
            raise ValueError("public_key_hex must encode a 32-byte Ed25519 public key")
        return value


class QualificationTrustPolicy(AuthorityModel):
    schema_version: str = "qualification-trust-policy/v1"
    verifiers: tuple[VerifierTrust, ...]
    reviewers: tuple[ReviewerTrust, ...]

    @model_validator(mode="after")
    def _canonical_trust(self) -> QualificationTrustPolicy:
        verifier_keys = [
            (item.component_kind.value, item.dimension, item.implementation_sha256)
            for item in self.verifiers
        ]
        reviewer_keys = [
            (item.approval_kind, item.reviewer_id, item.public_key_hex)
            for item in self.reviewers
        ]
        if verifier_keys != sorted(set(verifier_keys)) or not verifier_keys:
            raise ValueError("verifier trust entries must be nonempty, sorted, and unique")
        if reviewer_keys != sorted(set(reviewer_keys)) or not reviewer_keys:
            raise ValueError("reviewer trust entries must be nonempty, sorted, and unique")
        return self


class EvidenceAttestation(AuthorityModel):
    schema_version: str = "qualification-evidence-attestation/v1"
    component: ComponentIdentity
    policy: ArtifactRef
    dimension: str = Field(min_length=1)
    result: AttestationResult
    verifier: str = Field(min_length=1)
    verifier_implementation: ArtifactRef
    inspected_artifacts: tuple[ArtifactRef, ...]
    result_artifact: ArtifactRef
    produced_at: str

    _produced_at = field_validator("produced_at")(validate_utc_timestamp)

    @model_validator(mode="after")
    def _has_inspected_material(self) -> EvidenceAttestation:
        if not self.inspected_artifacts:
            raise ValueError("evidence attestation must identify inspected artifacts")
        return self


class ReviewerApproval(AuthorityModel):
    schema_version: str = "qualification-reviewer-approval/v1"
    component: ComponentIdentity
    policy: ArtifactRef
    approval_kind: str = Field(min_length=1)
    candidate_digest: str
    reviewer_id: str = Field(min_length=1)
    reviewer_key_sha256: str
    reviewer_role: str = Field(min_length=1)
    independent_from: tuple[str, ...]
    disclosed_conflicts: tuple[str, ...]
    instructions: ArtifactRef
    reviewed_artifacts: tuple[ArtifactRef, ...]
    decision: ApprovalDecision
    approved_at: str
    expires_at: str
    signature_artifact: ArtifactRef

    _approval_times = field_validator("approved_at", "expires_at")(validate_utc_timestamp)

    @field_validator("candidate_digest", "reviewer_key_sha256")
    @classmethod
    def _candidate_sha256(cls, value: str) -> str:
        if not _SHA256.fullmatch(value):
            raise ValueError("candidate_digest must be a full lowercase SHA-256")
        return value

    @model_validator(mode="after")
    def _approval_order(self) -> ReviewerApproval:
        if self.expires_at <= self.approved_at:
            raise ValueError("approval expiry must be after approval time")
        if not self.independent_from:
            raise ValueError("approval must disclose an independence chain")
        if not self.reviewed_artifacts:
            raise ValueError("approval must identify reviewed artifacts")
        return self


class QualificationPolicy(AuthorityModel):
    schema_version: str = "qualification-policy/v1"
    component_kind: ComponentKind
    required_evidence: tuple[str, ...]
    required_approvals: tuple[str, ...]

    @model_validator(mode="after")
    def _canonical_dimensions(self) -> QualificationPolicy:
        for label, values in (
            ("required_evidence", self.required_evidence),
            ("required_approvals", self.required_approvals),
        ):
            if not values:
                raise ValueError(f"{label} cannot be empty")
            if tuple(sorted(set(values))) != values:
                raise ValueError(f"{label} must be sorted and unique")
        return self


class QualificationRecord(AuthorityModel):
    schema_version: str = "qualification-record/v1"
    component: ComponentIdentity
    execution_mode: ExecutionMode
    policy: ArtifactRef | None = None
    trust_policy: ArtifactRef | None = None
    dependencies: tuple[ComponentRef, ...] = ()
    evidence: tuple[EvidenceBinding, ...] = ()
    approvals: tuple[ApprovalBinding, ...] = ()
    supersedes_record: ComponentRef | None = None
    expires_at: str | None = None
    metadata: tuple[tuple[str, str | int | bool | None], ...] = ()

    @model_validator(mode="after")
    def _unique_bindings(self) -> QualificationRecord:
        keys = [binding.key for binding in self.evidence]
        if len(keys) != len(set(keys)):
            raise ValueError("evidence keys must be unique")
        components = [ref.component for ref in self.dependencies]
        identities = [(item.kind, item.name, item.version) for item in components]
        if len(identities) != len(set(identities)):
            raise ValueError("dependency component identities must be unique")
        approval_keys = [binding.key for binding in self.approvals]
        if tuple(sorted(keys)) != tuple(keys):
            raise ValueError("evidence bindings must be sorted by key")
        if tuple(sorted(approval_keys)) != tuple(approval_keys) or len(approval_keys) != len(
            set(approval_keys)
        ):
            raise ValueError("approval bindings must be sorted and unique by key")
        dependency_keys = [(item.kind.value, item.name, item.version) for item in components]
        if tuple(sorted(dependency_keys)) != tuple(dependency_keys):
            raise ValueError("dependency bindings must be sorted by component identity")
        if tuple(sorted(self.metadata)) != self.metadata or len(dict(self.metadata)) != len(
            self.metadata
        ):
            raise ValueError("metadata must be sorted and unique by key")
        return self

    @field_validator("expires_at")
    @classmethod
    def _expiry(cls, value: str | None) -> str | None:
        return validate_utc_timestamp(value) if value is not None else None

    def missing_evidence(self) -> tuple[str, ...]:
        return tuple(
            binding.key for binding in self.evidence if binding.status != EvidenceStatus.PRESENT
        )


class QualificationEvent(AuthorityModel):
    schema_version: str = "qualification-event/v1"
    sequence: int = Field(ge=0)
    component: ComponentIdentity
    target_state: QualificationState
    record: ArtifactRef
    actor: str = Field(min_length=1)
    reason: str = Field(min_length=1)
    timestamp: str = Field(min_length=1)
    operation_id: str
    previous_event_hash: str | None = None
    event_hash: str

    @field_validator("operation_id", "previous_event_hash", "event_hash")
    @classmethod
    def _event_sha256(cls, value: str | None) -> str | None:
        if value is not None and not _SHA256.fullmatch(value):
            raise ValueError("event hashes must be full lowercase SHA-256")
        return value

    @field_validator("timestamp")
    @classmethod
    def _utc_timestamp(cls, value: str) -> str:
        return validate_utc_timestamp(value)


class RegistryIndexEntry(AuthorityModel):
    component: ComponentIdentity
    event_hash: str
    state: QualificationState
    record_sha256: str

    @field_validator("event_hash", "record_sha256")
    @classmethod
    def _index_sha256(cls, value: str) -> str:
        if not _SHA256.fullmatch(value):
            raise ValueError("index hashes must be full lowercase SHA-256")
        return value


class RegistryHead(AuthorityModel):
    component: ComponentIdentity
    sequence: int = Field(ge=0)
    event_hash: str
    event_object: ArtifactRef

    @field_validator("event_hash")
    @classmethod
    def _head_sha256(cls, value: str) -> str:
        if not _SHA256.fullmatch(value):
            raise ValueError("head event_hash must be a full lowercase SHA-256")
        return value


class QualificationHeadBinding(AuthorityModel):
    component: ComponentIdentity
    event_hash: str
    record_sha256: str

    @field_validator("event_hash", "record_sha256")
    @classmethod
    def _binding_hashes(cls, value: str) -> str:
        if not _SHA256.fullmatch(value):
            raise ValueError("head binding hashes must be full lowercase SHA-256")
        return value


class ResolvedQualificationClosure(AuthorityModel):
    schema_version: str = "resolved-qualification-closure/v1"
    root: ComponentIdentity
    as_of: str
    records: tuple[ComponentRef, ...]
    heads: tuple[QualificationHeadBinding, ...]

    _as_of = field_validator("as_of")(validate_utc_timestamp)

    @model_validator(mode="after")
    def _canonical_records(self) -> ResolvedQualificationClosure:
        keys = [
            (item.component.kind.value, item.component.name, item.component.version)
            for item in self.records
        ]
        if keys != sorted(set(keys)):
            raise ValueError("resolved records must be sorted and unique")
        head_keys = [
            (item.component.kind.value, item.component.name, item.component.version)
            for item in self.heads
        ]
        if head_keys != keys:
            raise ValueError("resolved heads must exactly match resolved record components")
        return self
