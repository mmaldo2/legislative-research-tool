"""Fail-closed semantic qualification for an externally hosted adapter.

The verifier in this module is deliberately local-only.  It consumes canonical,
already-captured evidence and never contacts a provider.  In particular, a caller's
requested adapter path is not evidence that the provider loaded that adapter: a
provider-signed service package, an endpoint binding, no-fallback evidence, and an
applicable canary are all required before a ``VERIFIED`` receipt can exist.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from enum import StrEnum
from pathlib import PurePosixPath
from typing import Literal

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from pydantic import Field, field_validator, model_validator

from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest, validate_canonical_bytes
from .experiment_spec import PROHIBITED_FAILED_ADAPTER, PROHIBITED_FAILED_ADAPTER_SAMPLER_PATH
from .models import AuthorityModel

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_COMMIT = re.compile(r"^[0-9a-f]{40}$")
_IMMUTABLE_ID = re.compile(r"^[a-z0-9][a-z0-9._:-]{7,127}$")
_MUTABLE_ALIASES = frozenset({"current", "default", "latest", "production", "stable"})

ExposureAxis = Literal[
    "model_visible_member_id",
    "vote_event_id",
    "supervised_target_member_id",
    "unordered_pair_construction",
    "normalized_prompt",
    "pair_bound_gold",
    "fictional_component",
]
ExposurePolicy = Literal["permitted_and_enumerated", "forbidden_zero"]
ExposureScope = Literal["evaluation", "training"]

U8_EXPOSURE_AXIS_POLICIES: tuple[tuple[ExposureAxis, ExposurePolicy], ...] = (
    ("model_visible_member_id", "permitted_and_enumerated"),
    ("vote_event_id", "permitted_and_enumerated"),
    ("supervised_target_member_id", "forbidden_zero"),
    ("unordered_pair_construction", "forbidden_zero"),
    ("normalized_prompt", "forbidden_zero"),
    ("pair_bound_gold", "forbidden_zero"),
    ("fictional_component", "forbidden_zero"),
)
_AXES = tuple(axis for axis, _ in U8_EXPOSURE_AXIS_POLICIES)
_POLICY_BY_AXIS = dict(U8_EXPOSURE_AXIS_POLICIES)


def _full_sha256(value: str, label: str) -> str:
    if not _SHA256.fullmatch(value):
        raise ValueError(f"{label} must be a full lowercase SHA-256")
    return value


def _full_commit(value: str, label: str) -> str:
    if not _COMMIT.fullmatch(value):
        raise ValueError(f"{label} must be a full lowercase Git commit")
    return value


def _immutable_identifier(value: str, label: str) -> str:
    if not _IMMUTABLE_ID.fullmatch(value) or value.casefold() in _MUTABLE_ALIASES:
        raise ValueError(f"{label} must be an exact immutable identifier, not an alias")
    return value


def _immutable_provider_path(value: str, label: str) -> str:
    if value == PROHIBITED_FAILED_ADAPTER_SAMPLER_PATH:
        raise ValueError("failed r5sft0-ep2 weights cannot be relabelled")
    if not value.startswith("tinker://"):
        raise ValueError(f"{label} must use the immutable tinker URI scheme")
    suffix = value.removeprefix("tinker://")
    parts = suffix.split("/")
    if (
        not suffix
        or "/sampler_weights/" not in f"/{suffix}"
        or any(part in {"", ".", ".."} for part in parts)
        or any(part.casefold() in _MUTABLE_ALIASES for part in parts)
        or any(character.isspace() or character in "?#" for character in suffix)
    ):
        raise ValueError(f"{label} must be a normalized immutable provider path")
    return value


class BaseModelIdentity(AuthorityModel):
    schema_version: Literal["u8-base-model-identity/v1"] = "u8-base-model-identity/v1"
    model_id: str = Field(min_length=1)
    revision: str
    weight_sha256: str

    @field_validator("model_id")
    @classmethod
    def _model_not_alias(cls, value: str) -> str:
        if value.casefold() in _MUTABLE_ALIASES or "@latest" in value.casefold():
            raise ValueError("base model id cannot be a mutable alias")
        return value

    @field_validator("revision")
    @classmethod
    def _immutable_revision(cls, value: str) -> str:
        if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", value):
            raise ValueError("base model revision must be an immutable full commit or digest")
        return value

    @field_validator("weight_sha256")
    @classmethod
    def _weight_hash(cls, value: str) -> str:
        return _full_sha256(value, "base-model weight identity")


class AdapterIdentity(AuthorityModel):
    schema_version: Literal["u8-adapter-identity/v1"] = "u8-adapter-identity/v1"
    adapter_id: str
    immutable_weight_sha256: str
    provider_sampler_path: str

    @field_validator("adapter_id")
    @classmethod
    def _adapter_id(cls, value: str) -> str:
        if value == PROHIBITED_FAILED_ADAPTER:
            raise ValueError("r5sft0-ep2 is a failed historical adapter")
        return _immutable_identifier(value, "adapter id")

    @field_validator("immutable_weight_sha256")
    @classmethod
    def _weight_hash(cls, value: str) -> str:
        return _full_sha256(value, "adapter weight identity")

    @field_validator("provider_sampler_path")
    @classmethod
    def _provider_path(cls, value: str) -> str:
        return _immutable_provider_path(value, "adapter sampler path")


class CandidateIdentity(AuthorityModel):
    schema_version: Literal["u8-candidate-identity/v1"] = "u8-candidate-identity/v1"
    candidate_id: str
    base_model: BaseModelIdentity
    adapter: AdapterIdentity

    @field_validator("candidate_id")
    @classmethod
    def _candidate_id(cls, value: str) -> str:
        return _immutable_identifier(value, "candidate id")


class CheckpointSelection(AuthorityModel):
    schema_version: Literal["u8-checkpoint-selection/v1"] = "u8-checkpoint-selection/v1"
    rule: Literal["precommitted_exact_checkpoint"] = "precommitted_exact_checkpoint"
    checkpoint_id: str
    checkpoint_step: int = Field(ge=0)
    provider_checkpoint_path: str
    immutable_weight_sha256: str
    selection_commitment_sha256: str

    @field_validator("checkpoint_id")
    @classmethod
    def _checkpoint_id(cls, value: str) -> str:
        return _immutable_identifier(value, "checkpoint id")

    @field_validator("provider_checkpoint_path")
    @classmethod
    def _checkpoint_path(cls, value: str) -> str:
        return _immutable_provider_path(value, "checkpoint path")

    @field_validator("immutable_weight_sha256", "selection_commitment_sha256")
    @classmethod
    def _hashes(cls, value: str) -> str:
        return _full_sha256(value, "checkpoint identity")


class CorpusFileIdentity(AuthorityModel):
    schema_version: Literal["u8-corpus-file/v1"] = "u8-corpus-file/v1"
    path: str
    sha256: str
    size_bytes: int = Field(gt=0)
    record_count: int = Field(gt=0)

    @field_validator("path")
    @classmethod
    def _normalized_path(cls, value: str) -> str:
        path = PurePosixPath(value)
        if (
            value != path.as_posix()
            or path.is_absolute()
            or ".." in path.parts
            or ":" in value
            or path.suffix != ".jsonl"
        ):
            raise ValueError("corpus path must be normalized, relative JSONL")
        return value

    @field_validator("sha256")
    @classmethod
    def _hash(cls, value: str) -> str:
        return _full_sha256(value, "corpus file")


class TrainingCorpusManifest(AuthorityModel):
    schema_version: Literal["u8-training-corpus-manifest/v1"] = (
        "u8-training-corpus-manifest/v1"
    )
    files: tuple[CorpusFileIdentity, ...]
    total_size_bytes: int = Field(gt=0)
    total_record_count: int = Field(gt=0)
    corpus_set_sha256: str

    @field_validator("corpus_set_sha256")
    @classmethod
    def _set_hash(cls, value: str) -> str:
        return _full_sha256(value, "corpus set")

    @model_validator(mode="after")
    def _semantic_manifest(self) -> TrainingCorpusManifest:
        paths = tuple(item.path for item in self.files)
        if not paths or paths != tuple(sorted(paths)):
            raise ValueError("corpus paths must be nonempty and sorted")
        if len({path.casefold() for path in paths}) != len(paths):
            raise ValueError("corpus paths must be unique without case collisions")
        if self.total_size_bytes != sum(item.size_bytes for item in self.files):
            raise ValueError("corpus total bytes differ from per-file identities")
        if self.total_record_count != sum(item.record_count for item in self.files):
            raise ValueError("corpus total records differ from per-file identities")
        if self.corpus_set_sha256 != sha256_digest(self.files):
            raise ValueError("corpus set digest differs from exact per-file identities")
        return self


class TrainingConfiguration(AuthorityModel):
    schema_version: Literal["u8-training-configuration/v1"] = "u8-training-configuration/v1"
    trainer: Literal["tinker_lora_sft"] = "tinker_lora_sft"
    lora_rank: int = Field(gt=0)
    batch_size: int = Field(gt=0)
    epochs: int = Field(gt=0)
    learning_rate_decimal: str
    seed: int = Field(ge=0)
    max_sequence_length: int = Field(gt=0)
    renderer: str
    loss: Literal["next_token_cross_entropy"] = "next_token_cross_entropy"
    configuration_sha256: str

    @field_validator("learning_rate_decimal")
    @classmethod
    def _exact_decimal(cls, value: str) -> str:
        if not re.fullmatch(r"0\.[0-9]*[1-9][0-9]*", value):
            raise ValueError("learning rate must be a canonical positive decimal string below one")
        return value

    @field_validator("renderer")
    @classmethod
    def _renderer(cls, value: str) -> str:
        return _immutable_identifier(value, "renderer")

    @field_validator("configuration_sha256")
    @classmethod
    def _hash(cls, value: str) -> str:
        return _full_sha256(value, "training configuration")

    @model_validator(mode="after")
    def _self_identity(self) -> TrainingConfiguration:
        payload = self.model_dump(mode="json", exclude={"schema_version", "configuration_sha256"})
        if self.configuration_sha256 != sha256_digest(payload):
            raise ValueError("training configuration digest differs from exact fields")
        return self


class DependencyIdentity(AuthorityModel):
    schema_version: Literal["u8-runtime-dependency/v1"] = "u8-runtime-dependency/v1"
    name: str
    version: str
    artifact_sha256: str

    @field_validator("name")
    @classmethod
    def _normalized_name(cls, value: str) -> str:
        if not re.fullmatch(r"[a-z0-9]+(?:[-_.][a-z0-9]+)*", value):
            raise ValueError("dependency name must be normalized lowercase")
        return value

    @field_validator("version")
    @classmethod
    def _immutable_version(cls, value: str) -> str:
        if (
            value.casefold() in _MUTABLE_ALIASES
            or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)+(?:[a-z0-9.-]+)?", value)
        ):
            raise ValueError("dependency requires one exact immutable version")
        return value

    @field_validator("artifact_sha256")
    @classmethod
    def _artifact_hash(cls, value: str) -> str:
        return _full_sha256(value, "dependency artifact")


class RuntimeIdentity(AuthorityModel):
    schema_version: Literal["u8-runtime-identity/v1"] = "u8-runtime-identity/v1"
    python_implementation: Literal["CPython"] = "CPython"
    python_version: str
    platform_identity: str
    dependency_lock_sha256: str
    dependencies: tuple[DependencyIdentity, ...]
    dependency_set_sha256: str
    runtime_sha256: str

    @field_validator("python_version")
    @classmethod
    def _python_version(cls, value: str) -> str:
        if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", value):
            raise ValueError("Python version must be an exact three-component version")
        return value

    @field_validator("platform_identity")
    @classmethod
    def _platform(cls, value: str) -> str:
        return _immutable_identifier(value, "platform identity")

    @field_validator("dependency_lock_sha256", "dependency_set_sha256", "runtime_sha256")
    @classmethod
    def _hashes(cls, value: str) -> str:
        return _full_sha256(value, "runtime identity")

    @model_validator(mode="after")
    def _exact_runtime(self) -> RuntimeIdentity:
        keys = tuple((item.name, item.version, item.artifact_sha256) for item in self.dependencies)
        unique_names = {item.name for item in self.dependencies}
        if not keys or keys != tuple(sorted(keys)) or len(unique_names) != len(keys):
            raise ValueError("runtime dependencies must be nonempty, sorted, and unique by name")
        if self.dependency_set_sha256 != sha256_digest(self.dependencies):
            raise ValueError("runtime dependency-set digest differs")
        payload = self.model_dump(mode="json", exclude={"schema_version", "runtime_sha256"})
        if self.runtime_sha256 != sha256_digest(payload):
            raise ValueError("runtime digest differs from exact environment fields")
        return self


class ExposureRecord(AuthorityModel):
    schema_version: Literal["u8-exposure-record/v1"] = "u8-exposure-record/v1"
    scope: ExposureScope
    axis: ExposureAxis
    identity_sha256: str
    source_identity_sha256: str

    @field_validator("identity_sha256", "source_identity_sha256")
    @classmethod
    def _hashes(cls, value: str) -> str:
        return _full_sha256(value, "exposure identity")

    def sort_key(self) -> tuple[str, str, str, str]:
        return self.scope, self.axis, self.identity_sha256, self.source_identity_sha256


class ScopeAxisCount(AuthorityModel):
    schema_version: Literal["u8-exposure-axis-count/v1"] = "u8-exposure-axis-count/v1"
    scope: ExposureScope
    axis: ExposureAxis
    count: int = Field(ge=0)

    def sort_key(self) -> tuple[str, str]:
        return self.scope, self.axis


class ExposureInventory(AuthorityModel):
    schema_version: Literal["u8-exposure-inventory/v1"] = "u8-exposure-inventory/v1"
    complete_axis_inventory: Literal[True] = True
    records: tuple[ExposureRecord, ...]
    scope_axis_counts: tuple[ScopeAxisCount, ...]
    inventory_sha256: str

    @field_validator("inventory_sha256")
    @classmethod
    def _hash(cls, value: str) -> str:
        return _full_sha256(value, "exposure inventory")

    @model_validator(mode="after")
    def _exact_inventory(self) -> ExposureInventory:
        record_keys = tuple(item.sort_key() for item in self.records)
        if record_keys != tuple(sorted(set(record_keys))):
            raise ValueError("exposure records must be sorted and unique")
        expected_count_keys = tuple(
            sorted(
                (scope, axis)
                for scope in ("evaluation", "training")
                for axis in _AXES
            )
        )
        count_keys = tuple(item.sort_key() for item in self.scope_axis_counts)
        if count_keys != expected_count_keys:
            raise ValueError("exposure inventory must declare both scopes for every frozen axis")
        observed = {(scope, axis): 0 for scope, axis in expected_count_keys}
        for record in self.records:
            observed[(record.scope, record.axis)] += 1
        if any(item.count != observed[item.sort_key()] for item in self.scope_axis_counts):
            raise ValueError("exposure scope-axis counts differ from exact records")
        if self.inventory_sha256 != sha256_digest(self.records):
            raise ValueError("exposure inventory digest differs from exact records")
        return self


class ExposureAxisAudit(AuthorityModel):
    schema_version: Literal["u8-exposure-axis-audit/v1"] = "u8-exposure-axis-audit/v1"
    axis: ExposureAxis
    policy: ExposurePolicy
    training_count: int = Field(ge=0)
    evaluation_count: int = Field(ge=0)
    overlap_count: int = Field(ge=0)
    overlap_set_sha256: str

    @field_validator("overlap_set_sha256")
    @classmethod
    def _hash(cls, value: str) -> str:
        return _full_sha256(value, "exposure overlap set")


def derive_exposure_axis_audits(inventory: ExposureInventory) -> tuple[ExposureAxisAudit, ...]:
    """Recompute every overlap axis from the full semantic inventory."""

    results = []
    for axis, policy in U8_EXPOSURE_AXIS_POLICIES:
        training = {
            item.identity_sha256
            for item in inventory.records
            if item.scope == "training" and item.axis == axis
        }
        evaluation = {
            item.identity_sha256
            for item in inventory.records
            if item.scope == "evaluation" and item.axis == axis
        }
        overlap = tuple(sorted(training & evaluation))
        results.append(
            ExposureAxisAudit(
                axis=axis,
                policy=policy,
                training_count=len(training),
                evaluation_count=len(evaluation),
                overlap_count=len(overlap),
                overlap_set_sha256=sha256_digest(overlap),
            )
        )
    return tuple(results)


class ExposureAudit(AuthorityModel):
    schema_version: Literal["u8-exposure-audit/v1"] = "u8-exposure-audit/v1"
    inventory_sha256: str
    axes: tuple[ExposureAxisAudit, ...]
    audit_sha256: str

    @field_validator("inventory_sha256", "audit_sha256")
    @classmethod
    def _hashes(cls, value: str) -> str:
        return _full_sha256(value, "exposure audit")

    @model_validator(mode="after")
    def _complete_audit(self) -> ExposureAudit:
        if tuple((item.axis, item.policy) for item in self.axes) != U8_EXPOSURE_AXIS_POLICIES:
            raise ValueError("exposure audit must preserve all frozen axis policies")
        if self.audit_sha256 != sha256_digest(self.axes):
            raise ValueError("exposure audit digest differs from exact axis results")
        return self


class ProviderTrustAnchor(AuthorityModel):
    schema_version: Literal["u8-provider-trust-anchor/v1"] = "u8-provider-trust-anchor/v1"
    provider_id: Literal["tinker"] = "tinker"
    signer_key_id: str
    public_key_hex: str
    public_key_sha256: str

    @field_validator("signer_key_id")
    @classmethod
    def _key_id(cls, value: str) -> str:
        return _immutable_identifier(value, "provider signer key id")

    @field_validator("public_key_hex")
    @classmethod
    def _key(cls, value: str) -> str:
        if not re.fullmatch(r"[0-9a-f]{64}", value):
            raise ValueError("provider public key must be an Ed25519 public key")
        return value

    @field_validator("public_key_sha256")
    @classmethod
    def _key_hash(cls, value: str) -> str:
        return _full_sha256(value, "provider public key")

    @model_validator(mode="after")
    def _key_identity(self) -> ProviderTrustAnchor:
        if sha256_bytes(bytes.fromhex(self.public_key_hex)) != self.public_key_sha256:
            raise ValueError("provider public-key digest differs")
        return self


class ProviderServiceBinding(AuthorityModel):
    schema_version: Literal["u8-provider-service-binding/v1"] = (
        "u8-provider-service-binding/v1"
    )
    service_run_id: str
    service_checkpoint_id: str
    service_endpoint_id: str
    bound_adapter_id: str
    bound_adapter_weight_sha256: str
    bound_base_model_id: str
    bound_base_model_revision: str

    @field_validator("service_run_id", "service_checkpoint_id", "service_endpoint_id")
    @classmethod
    def _service_ids(cls, value: str) -> str:
        return _immutable_identifier(value, "service-visible id")

    @field_validator("bound_adapter_id")
    @classmethod
    def _adapter_id(cls, value: str) -> str:
        if value == PROHIBITED_FAILED_ADAPTER:
            raise ValueError("failed historical adapter cannot be bound")
        return _immutable_identifier(value, "bound adapter id")

    @field_validator("bound_adapter_weight_sha256")
    @classmethod
    def _weight(cls, value: str) -> str:
        return _full_sha256(value, "bound adapter weight")

    @field_validator("bound_base_model_revision")
    @classmethod
    def _revision(cls, value: str) -> str:
        if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", value):
            raise ValueError("bound base model revision must be immutable")
        return value


class NoFallbackEvidence(AuthorityModel):
    schema_version: Literal["u8-no-fallback-evidence/v1"] = "u8-no-fallback-evidence/v1"
    evidence_source: Literal["provider_endpoint_introspection"] = (
        "provider_endpoint_introspection"
    )
    requested_endpoint_id: str
    observed_endpoint_id: str
    requested_adapter_weight_sha256: str
    observed_adapter_weight_sha256: str
    fallback_detected: bool

    @field_validator("requested_endpoint_id", "observed_endpoint_id")
    @classmethod
    def _endpoint_ids(cls, value: str) -> str:
        return _immutable_identifier(value, "no-fallback endpoint id")

    @field_validator("requested_adapter_weight_sha256", "observed_adapter_weight_sha256")
    @classmethod
    def _hashes(cls, value: str) -> str:
        return _full_sha256(value, "no-fallback adapter identity")


class ApplicableCanaryEvidence(AuthorityModel):
    schema_version: Literal["u8-applicable-canary-evidence/v1"] = (
        "u8-applicable-canary-evidence/v1"
    )
    canary_kind: Literal["adapter_behavioral_fingerprint"] = "adapter_behavioral_fingerprint"
    challenge_sha256: str
    expected_response_sha256: str
    observed_response_sha256: str
    endpoint_id: str
    applicable_adapter_weight_sha256: str
    verdict: Literal["pass", "fail"]

    @field_validator(
        "challenge_sha256",
        "expected_response_sha256",
        "observed_response_sha256",
        "applicable_adapter_weight_sha256",
    )
    @classmethod
    def _hashes(cls, value: str) -> str:
        return _full_sha256(value, "applicable canary")

    @field_validator("endpoint_id")
    @classmethod
    def _endpoint(cls, value: str) -> str:
        return _immutable_identifier(value, "canary endpoint id")


class ProviderServiceEvidence(AuthorityModel):
    schema_version: Literal["u8-provider-service-evidence/v1"] = (
        "u8-provider-service-evidence/v1"
    )
    evidence_origin: Literal["provider_signed_service_response"] = (
        "provider_signed_service_response"
    )
    request_echo_only: Literal[False] = False
    provider_id: Literal["tinker"] = "tinker"
    service_response_id: str
    response_body_sha256: str
    candidate: CandidateIdentity
    checkpoint: CheckpointSelection
    corpus_manifest_sha256: str
    training_configuration_sha256: str
    training_code_commit_sha: str
    runtime_identity_sha256: str
    dependency_set_sha256: str
    exposure_inventory_sha256: str
    exposure_audit_sha256: str
    binding: ProviderServiceBinding
    no_fallback: NoFallbackEvidence
    canary: ApplicableCanaryEvidence

    @field_validator("service_response_id")
    @classmethod
    def _response_id(cls, value: str) -> str:
        return _immutable_identifier(value, "provider response id")

    @field_validator(
        "response_body_sha256",
        "corpus_manifest_sha256",
        "training_configuration_sha256",
        "runtime_identity_sha256",
        "dependency_set_sha256",
        "exposure_inventory_sha256",
        "exposure_audit_sha256",
    )
    @classmethod
    def _hashes(cls, value: str) -> str:
        return _full_sha256(value, "provider service evidence")

    @field_validator("training_code_commit_sha")
    @classmethod
    def _commit(cls, value: str) -> str:
        return _full_commit(value, "training code")


class ProviderEvidenceEnvelope(AuthorityModel):
    schema_version: Literal["u8-provider-evidence-envelope/v1"] = (
        "u8-provider-evidence-envelope/v1"
    )
    package: ProviderServiceEvidence
    signer_key_id: str
    signature_hex: str

    @field_validator("signer_key_id")
    @classmethod
    def _key_id(cls, value: str) -> str:
        return _immutable_identifier(value, "provider signer key id")

    @field_validator("signature_hex")
    @classmethod
    def _signature(cls, value: str) -> str:
        if not re.fullmatch(r"[0-9a-f]{128}", value):
            raise ValueError("provider signature must be a 64-byte Ed25519 signature")
        return value


class AdapterLineageAuthority(AuthorityModel):
    """The externally pinned, exact authority against which evidence is compared."""

    schema_version: Literal["u8-adapter-lineage-authority/v1"] = (
        "u8-adapter-lineage-authority/v1"
    )
    candidate: CandidateIdentity
    checkpoint: CheckpointSelection
    corpus_manifest_sha256: str
    training_configuration: TrainingConfiguration
    training_code_commit_sha: str
    runtime: RuntimeIdentity
    exposure_inventory_sha256: str
    exposure_audit_sha256: str
    provider_evidence_sha256: str
    provider_trust: ProviderTrustAnchor
    applicable_canary_challenge_sha256: str

    @field_validator(
        "corpus_manifest_sha256",
        "exposure_inventory_sha256",
        "exposure_audit_sha256",
        "provider_evidence_sha256",
        "applicable_canary_challenge_sha256",
    )
    @classmethod
    def _hashes(cls, value: str) -> str:
        return _full_sha256(value, "adapter lineage authority")

    @field_validator("training_code_commit_sha")
    @classmethod
    def _commit(cls, value: str) -> str:
        return _full_commit(value, "training code")

    @model_validator(mode="after")
    def _candidate_checkpoint_match(self) -> AdapterLineageAuthority:
        if (
            self.checkpoint.immutable_weight_sha256
            != self.candidate.adapter.immutable_weight_sha256
            or self.checkpoint.provider_checkpoint_path
            != self.candidate.adapter.provider_sampler_path
        ):
            raise ValueError("checkpoint selection does not identify the exact candidate adapter")
        return self


class VerifiedAdapterLineageReceipt(AuthorityModel):
    schema_version: Literal["u8-verified-adapter-lineage-receipt/v1"] = (
        "u8-verified-adapter-lineage-receipt/v1"
    )
    verdict: Literal["VERIFIED"] = "VERIFIED"
    authority_sha256: str
    candidate_sha256: str
    checkpoint_sha256: str
    corpus_manifest_sha256: str
    training_configuration_sha256: str
    runtime_identity_sha256: str
    exposure_inventory_sha256: str
    exposure_audit_sha256: str
    provider_evidence_sha256: str
    provider_signer_key_sha256: str
    verifier_implementation_commit_sha: str
    provider_calls: Literal[0] = 0
    cost_cents: Literal[0] = 0
    receipt_sha256: str

    @field_validator(
        "authority_sha256",
        "candidate_sha256",
        "checkpoint_sha256",
        "corpus_manifest_sha256",
        "training_configuration_sha256",
        "runtime_identity_sha256",
        "exposure_inventory_sha256",
        "exposure_audit_sha256",
        "provider_evidence_sha256",
        "provider_signer_key_sha256",
        "receipt_sha256",
    )
    @classmethod
    def _hashes(cls, value: str) -> str:
        return _full_sha256(value, "verified lineage receipt")

    @field_validator("verifier_implementation_commit_sha")
    @classmethod
    def _commit(cls, value: str) -> str:
        return _full_commit(value, "lineage verifier")

    @model_validator(mode="after")
    def _self_identity(self) -> VerifiedAdapterLineageReceipt:
        payload = self.model_dump(mode="json", exclude={"receipt_sha256"})
        if self.receipt_sha256 != sha256_digest(payload):
            raise ValueError("lineage receipt self identity differs")
        return self


class LineageAssessmentStatus(StrEnum):
    VERIFIED = "VERIFIED"
    INCOMPLETE = "INCOMPLETE"


class AdapterLineageAssessment(AuthorityModel):
    schema_version: Literal["u8-adapter-lineage-assessment/v1"] = (
        "u8-adapter-lineage-assessment/v1"
    )
    status: LineageAssessmentStatus
    reasons: tuple[str, ...]
    receipt: VerifiedAdapterLineageReceipt | None = None
    provider_calls: Literal[0] = 0
    cost_cents: Literal[0] = 0

    @model_validator(mode="after")
    def _fail_closed(self) -> AdapterLineageAssessment:
        if self.status == LineageAssessmentStatus.VERIFIED:
            if self.reasons or self.receipt is None:
                raise ValueError("VERIFIED requires one receipt and no failures")
        elif not self.reasons or self.receipt is not None:
            raise ValueError("INCOMPLETE requires failures and cannot carry a verified receipt")
        if self.reasons != tuple(sorted(set(self.reasons))):
            raise ValueError("assessment reasons must be sorted and unique")
        return self


def _parse_canonical[ModelT: AuthorityModel](
    payload: bytes | None,
    model_type: type[ModelT],
    missing_reason: str,
    invalid_reason: str,
    reasons: list[str],
) -> ModelT | None:
    if payload is None:
        reasons.append(missing_reason)
        return None
    try:
        return validate_canonical_bytes(payload, model_type)  # type: ignore[return-value]
    except (TypeError, ValueError):
        reasons.append(invalid_reason)
        return None


def _corpus_payloads_match(
    manifest: TrainingCorpusManifest, corpus_files: Mapping[str, bytes]
) -> bool:
    if set(corpus_files) != {item.path for item in manifest.files}:
        return False
    for identity in manifest.files:
        payload = corpus_files[identity.path]
        if len(payload) != identity.size_bytes or sha256_bytes(payload) != identity.sha256:
            return False
        if not payload.endswith(b"\n"):
            return False
        lines = payload.splitlines()
        if len(lines) != identity.record_count or any(not line for line in lines):
            return False
        try:
            rows = tuple(json.loads(line) for line in lines)
        except (UnicodeDecodeError, json.JSONDecodeError):
            return False
        if any(not isinstance(row, dict) for row in rows):
            return False
    return True


def _incomplete(reasons: list[str]) -> AdapterLineageAssessment:
    return AdapterLineageAssessment(
        status=LineageAssessmentStatus.INCOMPLETE,
        reasons=tuple(sorted(set(reasons))),
    )


def assess_adapter_lineage(
    *,
    authority_payload: bytes,
    expected_authority_sha256: str,
    corpus_manifest_payload: bytes | None,
    corpus_files: Mapping[str, bytes],
    exposure_inventory_payload: bytes | None,
    exposure_audit_payload: bytes | None,
    provider_evidence_payload: bytes | None,
    verifier_implementation_commit_sha: str,
) -> AdapterLineageAssessment:
    """Assess captured evidence without network/provider/model calls.

    ``expected_authority_sha256`` is the preregistered external pin.  Supplying a
    different authority together with internally consistent evidence therefore
    cannot turn a substitution into a verified lineage.
    """

    reasons: list[str] = []
    if not _SHA256.fullmatch(expected_authority_sha256):
        reasons.append("authority_identity_invalid")
    authority = _parse_canonical(
        authority_payload,
        AdapterLineageAuthority,
        "authority_missing",
        "authority_invalid",
        reasons,
    )
    if authority is None:
        return _incomplete(reasons)
    if sha256_bytes(authority_payload) != expected_authority_sha256:
        reasons.append("authority_substitution")
    try:
        _full_commit(verifier_implementation_commit_sha, "lineage verifier")
    except ValueError:
        reasons.append("verifier_identity_invalid")

    corpus = _parse_canonical(
        corpus_manifest_payload,
        TrainingCorpusManifest,
        "corpus_manifest_missing",
        "corpus_manifest_invalid",
        reasons,
    )
    if (
        corpus_manifest_payload is not None
        and sha256_bytes(corpus_manifest_payload) != authority.corpus_manifest_sha256
    ):
        reasons.append("corpus_manifest_substitution")
    if corpus is not None and not _corpus_payloads_match(corpus, corpus_files):
        reasons.append("corpus_content_mismatch")

    inventory = _parse_canonical(
        exposure_inventory_payload,
        ExposureInventory,
        "exposure_inventory_missing",
        "exposure_inventory_invalid",
        reasons,
    )
    if (
        exposure_inventory_payload is not None
        and sha256_bytes(exposure_inventory_payload) != authority.exposure_inventory_sha256
    ):
        reasons.append("exposure_inventory_substitution")
    audit = _parse_canonical(
        exposure_audit_payload,
        ExposureAudit,
        "exposure_audit_missing",
        "exposure_audit_invalid",
        reasons,
    )
    if (
        exposure_audit_payload is not None
        and sha256_bytes(exposure_audit_payload) != authority.exposure_audit_sha256
    ):
        reasons.append("exposure_audit_substitution")
    if inventory is not None and audit is not None:
        expected_axes = derive_exposure_axis_audits(inventory)
        if (
            audit.inventory_sha256 != sha256_bytes(exposure_inventory_payload or b"")
            or audit.axes != expected_axes
            or any(
                item.policy == "forbidden_zero" and item.overlap_count != 0
                for item in expected_axes
            )
        ):
            reasons.append("exposure_audit_substitution")

    envelope = _parse_canonical(
        provider_evidence_payload,
        ProviderEvidenceEnvelope,
        "provider_evidence_missing",
        "provider_evidence_invalid",
        reasons,
    )
    if (
        provider_evidence_payload is not None
        and sha256_bytes(provider_evidence_payload) != authority.provider_evidence_sha256
    ):
        reasons.append("provider_evidence_substitution")

    if envelope is not None:
        package = envelope.package
        trust = authority.provider_trust
        if (
            package.provider_id != trust.provider_id
            or envelope.signer_key_id != trust.signer_key_id
        ):
            reasons.append("provider_signer_substitution")
        else:
            try:
                Ed25519PublicKey.from_public_bytes(bytes.fromhex(trust.public_key_hex)).verify(
                    bytes.fromhex(envelope.signature_hex), canonical_json_bytes(package)
                )
            except (InvalidSignature, ValueError):
                reasons.append("provider_signature_invalid")

        if package.candidate.base_model != authority.candidate.base_model:
            reasons.append("provider_base_model_substitution")
        if (
            package.candidate.adapter != authority.candidate.adapter
            or package.candidate.candidate_id != authority.candidate.candidate_id
        ):
            reasons.append("provider_adapter_substitution")
        if package.checkpoint != authority.checkpoint:
            reasons.append("provider_checkpoint_substitution")
        if package.corpus_manifest_sha256 != authority.corpus_manifest_sha256:
            reasons.append("provider_corpus_substitution")
        if package.training_configuration_sha256 != sha256_digest(authority.training_configuration):
            reasons.append("provider_training_configuration_substitution")
        if package.training_code_commit_sha != authority.training_code_commit_sha:
            reasons.append("provider_training_code_substitution")
        if package.runtime_identity_sha256 != sha256_digest(authority.runtime):
            reasons.append("provider_runtime_substitution")
        if package.dependency_set_sha256 != authority.runtime.dependency_set_sha256:
            reasons.append("provider_dependency_substitution")
        if (
            package.exposure_inventory_sha256 != authority.exposure_inventory_sha256
            or package.exposure_audit_sha256 != authority.exposure_audit_sha256
        ):
            reasons.append("provider_exposure_substitution")

        binding = package.binding
        if (
            binding.service_checkpoint_id != authority.checkpoint.checkpoint_id
            or binding.bound_adapter_id != authority.candidate.adapter.adapter_id
            or binding.bound_adapter_weight_sha256
            != authority.candidate.adapter.immutable_weight_sha256
            or binding.bound_base_model_id != authority.candidate.base_model.model_id
            or binding.bound_base_model_revision != authority.candidate.base_model.revision
        ):
            reasons.append("provider_binding_substitution")

        no_fallback = package.no_fallback
        if (
            no_fallback.fallback_detected
            or no_fallback.requested_endpoint_id != binding.service_endpoint_id
            or no_fallback.observed_endpoint_id != binding.service_endpoint_id
            or no_fallback.requested_adapter_weight_sha256
            != authority.candidate.adapter.immutable_weight_sha256
            or no_fallback.observed_adapter_weight_sha256
            != authority.candidate.adapter.immutable_weight_sha256
        ):
            reasons.append("provider_no_fallback_substitution")

        canary = package.canary
        if (
            canary.verdict != "pass"
            or canary.challenge_sha256 != authority.applicable_canary_challenge_sha256
            or canary.expected_response_sha256 != canary.observed_response_sha256
            or canary.endpoint_id != binding.service_endpoint_id
            or canary.applicable_adapter_weight_sha256
            != authority.candidate.adapter.immutable_weight_sha256
        ):
            reasons.append("applicable_canary_failed")

    if reasons:
        return _incomplete(reasons)

    assert corpus_manifest_payload is not None
    assert exposure_inventory_payload is not None
    assert exposure_audit_payload is not None
    assert provider_evidence_payload is not None
    receipt_values = {
        "verdict": "VERIFIED",
        "authority_sha256": expected_authority_sha256,
        "candidate_sha256": sha256_digest(authority.candidate),
        "checkpoint_sha256": sha256_digest(authority.checkpoint),
        "corpus_manifest_sha256": sha256_bytes(corpus_manifest_payload),
        "training_configuration_sha256": sha256_digest(authority.training_configuration),
        "runtime_identity_sha256": sha256_digest(authority.runtime),
        "exposure_inventory_sha256": sha256_bytes(exposure_inventory_payload),
        "exposure_audit_sha256": sha256_bytes(exposure_audit_payload),
        "provider_evidence_sha256": sha256_bytes(provider_evidence_payload),
        "provider_signer_key_sha256": authority.provider_trust.public_key_sha256,
        "verifier_implementation_commit_sha": verifier_implementation_commit_sha,
        "provider_calls": 0,
        "cost_cents": 0,
    }
    unsigned_receipt = VerifiedAdapterLineageReceipt.model_construct(
        **receipt_values,
        receipt_sha256="0" * 64,
    )
    receipt_payload = unsigned_receipt.model_dump(mode="json", exclude={"receipt_sha256"})
    receipt = VerifiedAdapterLineageReceipt(
        **receipt_values,
        receipt_sha256=sha256_digest(receipt_payload),
    )
    return AdapterLineageAssessment(
        status=LineageAssessmentStatus.VERIFIED,
        reasons=(),
        receipt=receipt,
    )
