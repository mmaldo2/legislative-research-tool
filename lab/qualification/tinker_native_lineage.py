"""Offline verifier for corrected, Tinker-native U8B lineage evidence.

The verifier consumes durable evidence captured by a future authorized workflow.  It never
authenticates to Tinker, downloads a checkpoint, runs inference, or promotes U8/U8B itself.
"""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import Field, field_validator, model_validator

from .canonical import (
    canonical_json_bytes,
    sha256_bytes,
    sha256_digest,
    validate_canonical_bytes,
)
from .models import AuthorityModel
from .u8b_authority_correction import (
    AUTHORITY_COMMIT_SHA,
    AUTHORITY_RECORD_BYTES_SHA256,
    AUTHORITY_RECORD_PATH,
    AUTHORITY_RECORD_SHA256,
    U8BAuthorityCorrection,
    assert_authority_precedes,
)

EvidenceClass = Literal["real", "synthetic_fixture"]
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_IDENTIFIER = re.compile(r"^[a-z0-9][a-z0-9._-]{2,127}$")
_RUN_ID_PATTERN = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}:train:[0-9]+"
_RUN_ID = re.compile(rf"^{_RUN_ID_PATTERN}$")
_TINKER_PATH = re.compile(
    rf"^tinker://(?P<run>{_RUN_ID_PATTERN})/"
    r"(?P<kind>sampler_weights|weights)/(?P<checkpoint>[A-Za-z0-9][A-Za-z0-9._-]{2,127})$"
)
_CREDENTIAL = re.compile(
    r"(?i)(?:[?&](?:api[_-]?key|token|signature)=|authorization\s*:|bearer\s+|password=)"
)

_OPERATIONS = (
    "get_training_run",
    "list_checkpoints",
    "get_weights_info_by_tinker_path",
    "get_checkpoint_archive_url",
    "get_sampler",
)


def _utc(value: str) -> datetime:
    if not value.endswith("Z"):
        raise ValueError("timestamp must be canonical UTC with a Z suffix")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise ValueError("timestamp is malformed") from exc
    if parsed.tzinfo != UTC:
        raise ValueError("timestamp must be UTC")
    return parsed


def _tinker_path(value: str, label: str) -> str:
    if not _TINKER_PATH.fullmatch(value):
        raise ValueError(f"{label} must use the exact immutable Tinker path grammar")
    return value


def _repository_path(value: str) -> str:
    path = PurePosixPath(value)
    if value != path.as_posix() or path.is_absolute() or ".." in path.parts:
        raise ValueError("run authority path must be canonical and repository-relative")
    return value


def _without_hash(model: AuthorityModel, field: str) -> dict[str, object]:
    return model.model_dump(mode="json", exclude={field})


class FrozenTrainingAuthority(AuthorityModel):
    schema_version: Literal["u8b-tinker-training-authority/v2"] = "u8b-tinker-training-authority/v2"
    corpus_manifest_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    configuration_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    runtime_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    package_lock_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    epochs: Literal[2] = 2
    lora_rank: Literal[32] = 32
    batch_size: Literal[16] = 16
    batching: Literal["non_interleaved_family_blocked"] = "non_interleaved_family_blocked"
    checkpoint_steps: tuple[int, int]
    sdk_version: Literal["0.22.7"] = "0.22.7"
    api_identity: Literal["tinker-rest-v1"] = "tinker-rest-v1"

    @field_validator("checkpoint_steps")
    @classmethod
    def _steps(cls, value: tuple[int, int]) -> tuple[int, int]:
        if value[0] <= 0 or value[1] <= value[0]:
            raise ValueError("exactly two increasing checkpoint steps are required")
        return value


class CandidateIdentityObservation(AuthorityModel):
    schema_version: Literal["u8b-tinker-candidate-observation/v2"] = (
        "u8b-tinker-candidate-observation/v2"
    )
    evidence_class: EvidenceClass
    candidate_role: Literal["fresh_corrected_round6_candidate"] = "fresh_corrected_round6_candidate"
    historical_adapter_relabelled: Literal[False] = False
    preflight_id: str
    authenticated_access_scope: Literal["owned_training_run"] = "owned_training_run"
    training_run_preflight_id: str
    training_run_is_lora: Literal[True] = True
    training_run_lora_rank: Literal[32] = 32
    training_run_corrupted: Literal[False] = False
    training_run_id: str
    base_model: str
    candidate_id: str
    adapter_path: str
    checkpoint_id: str
    checkpoint_path: str
    model_path: str
    corpus_manifest_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    configuration_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    runtime_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    package_lock_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    archive_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    archive_size_bytes: int = Field(gt=0)

    @field_validator("preflight_id", "candidate_id", "checkpoint_id")
    @classmethod
    def _id(cls, value: str) -> str:
        if not _IDENTIFIER.fullmatch(value):
            raise ValueError("lineage identifier is symbolic or malformed")
        return value

    @field_validator("training_run_id")
    @classmethod
    def _run_id(cls, value: str) -> str:
        if not _RUN_ID.fullmatch(value):
            raise ValueError("training run identity is not an exact Tinker run ID")
        return value

    @field_validator("adapter_path", "checkpoint_path", "model_path")
    @classmethod
    def _path(cls, value: str) -> str:
        return _tinker_path(value, "candidate path")

    @model_validator(mode="after")
    def _exact_paths(self) -> CandidateIdentityObservation:
        sampler = _TINKER_PATH.fullmatch(self.model_path)
        checkpoint = _TINKER_PATH.fullmatch(self.checkpoint_path)
        assert sampler is not None and checkpoint is not None
        if (
            self.training_run_preflight_id != self.preflight_id
            or self.adapter_path != self.model_path
            or sampler.group("kind") != "sampler_weights"
            or checkpoint.group("kind") != "weights"
            or sampler.group("run") != self.training_run_id
            or checkpoint.group("run") != self.training_run_id
            or checkpoint.group("checkpoint") != self.checkpoint_id
        ):
            raise ValueError("candidate sampler/model and training-state checkpoint paths differ")
        return self


class AcquisitionJournalEntry(AuthorityModel):
    schema_version: Literal["u8b-tinker-acquisition-journal-entry/v1"] = (
        "u8b-tinker-acquisition-journal-entry/v1"
    )
    evidence_class: EvidenceClass
    sequence: int = Field(ge=0)
    operation: str
    captured_at: str
    request_nonce: str
    authenticated_context: Literal[True] = True
    request_class: str
    request_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    response_class: str
    response_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    endpoint_identity: str
    sdk_version: Literal["0.22.7"] = "0.22.7"
    api_identity: Literal["tinker-rest-v1"] = "tinker-rest-v1"
    training_run_id: str
    model_path: str
    prior_entry_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    logical_calls: Literal[1] = 1
    model_calls: Literal[0] = 0
    cost_microusd: int = Field(ge=0)
    entry_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @field_validator("captured_at")
    @classmethod
    def _time(cls, value: str) -> str:
        _utc(value)
        return value

    @field_validator("model_path")
    @classmethod
    def _path(cls, value: str) -> str:
        return _tinker_path(value, "journal model path")

    @model_validator(mode="after")
    def _hash(self) -> AcquisitionJournalEntry:
        if self.entry_sha256 != sha256_digest(_without_hash(self, "entry_sha256")):
            raise ValueError("acquisition journal entry is tampered")
        return self


class AcquisitionJournal(AuthorityModel):
    schema_version: Literal["u8b-tinker-acquisition-journal/v1"] = (
        "u8b-tinker-acquisition-journal/v1"
    )
    evidence_class: EvidenceClass
    authorization_window_start: str
    authorization_window_end: str
    entries: tuple[AcquisitionJournalEntry, ...]
    journal_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @field_validator("authorization_window_start", "authorization_window_end")
    @classmethod
    def _time(cls, value: str) -> str:
        _utc(value)
        return value

    @model_validator(mode="after")
    def _chain(self) -> AcquisitionJournal:
        start, end = _utc(self.authorization_window_start), _utc(self.authorization_window_end)
        if start >= end or tuple(item.operation for item in self.entries) != _OPERATIONS:
            raise ValueError("acquisition journal operation sequence differs")
        if tuple(item.sequence for item in self.entries) != tuple(range(len(self.entries))):
            raise ValueError("acquisition journal sequence is gapped or duplicated")
        if len({item.request_nonce for item in self.entries}) != len(self.entries):
            raise ValueError("acquisition journal request nonce was replayed")
        prior = "0" * 64
        prior_time = start
        for item in self.entries:
            captured = _utc(item.captured_at)
            if not start <= captured <= end or captured < prior_time:
                raise ValueError("acquisition journal is stale or time-reordered")
            if item.prior_entry_sha256 != prior:
                raise ValueError("acquisition journal hash chain differs")
            prior, prior_time = item.entry_sha256, captured
        if self.journal_sha256 != sha256_digest(_without_hash(self, "journal_sha256")):
            raise ValueError("acquisition journal is tampered")
        return self


class ArchiveEvidence(AuthorityModel):
    schema_version: Literal["u8b-checkpoint-archive-manifest/v1"] = (
        "u8b-checkpoint-archive-manifest/v1"
    )
    evidence_class: EvidenceClass
    checkpoint_path: str
    archive_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    size_bytes: int = Field(gt=0)
    retained: Literal[True] = True
    storage_key: str
    acquisition_response_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    local_hash_is_provider_signed: Literal[False] = False

    @field_validator("checkpoint_path")
    @classmethod
    def _path(cls, value: str) -> str:
        return _tinker_path(value, "archive checkpoint path")

    @model_validator(mode="after")
    def _storage(self) -> ArchiveEvidence:
        if self.storage_key != f"sha256/{self.archive_sha256[:2]}/{self.archive_sha256}":
            raise ValueError("archive storage key is not content addressed")
        return self


class EndpointBinding(AuthorityModel):
    schema_version: Literal["u8b-endpoint-binding/v1"] = "u8b-endpoint-binding/v1"
    evidence_class: EvidenceClass
    authenticated_context: Literal[True] = True
    sampler_id: str
    base_model: str
    model_path: str
    response_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @field_validator("model_path")
    @classmethod
    def _path(cls, value: str) -> str:
        return _tinker_path(value, "endpoint model path")


class InvalidPathTest(AuthorityModel):
    schema_version: Literal["u8b-invalid-path-test/v1"] = "u8b-invalid-path-test/v1"
    evidence_class: EvidenceClass
    authenticated_context: Literal[True] = True
    invalid_path: str
    expected_failure_class: str
    observed_failure_class: str
    failure_observed: Literal[True] = True
    usable_completion_returned: Literal[False] = False
    base_behavior_returned: Literal[False] = False
    response_or_exception_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    logical_calls: Literal[1] = 1
    model_calls: int = Field(ge=0, le=1)
    cost_microusd: int = Field(ge=0)

    @field_validator("invalid_path")
    @classmethod
    def _path(cls, value: str) -> str:
        return _tinker_path(value, "invalid test path")

    @model_validator(mode="after")
    def _fail_loudly(self) -> InvalidPathTest:
        if self.observed_failure_class != self.expected_failure_class:
            raise ValueError("invalid-path test failed with an unexpected result")
        return self


class BehavioralIdentityEvidence(AuthorityModel):
    schema_version: Literal["u8b-behavioral-identity/v1"] = "u8b-behavioral-identity/v1"
    evidence_class: EvidenceClass
    bound_candidate_id: str
    bound_checkpoint_path: str
    pool_size: Literal[8] = 8
    controls: tuple[
        Literal["selected_candidate"],
        Literal["base_model"],
        Literal["substituted_checkpoint"],
    ] = ("selected_candidate", "base_model", "substituted_checkpoint")
    repeats: Literal[2] = 2
    final_transcript_count: Literal[48] = 48
    final_model_calls: Literal[48] = 48
    discovery_model_calls: int = Field(ge=0)
    replay_model_calls: int = Field(ge=0)
    total_model_calls: int = Field(ge=48)
    cost_microusd: int = Field(ge=0)
    protocol_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    pool_manifest_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    axis_sha256s: tuple[str, ...]
    candidate_signature_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    base_signature_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    substitution_signature_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    distinguishes_base: Literal[True] = True
    distinguishes_substitution: Literal[True] = True
    all_discovery_calls_accounted: Literal[True] = True

    @field_validator("bound_checkpoint_path")
    @classmethod
    def _path(cls, value: str) -> str:
        return _tinker_path(value, "canary checkpoint path")

    @field_validator("axis_sha256s")
    @classmethod
    def _axes(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if not value or value != tuple(sorted(set(value))):
            raise ValueError("canary axis hashes must be nonempty, sorted, and unique")
        if any(not _SHA256.fullmatch(item) for item in value):
            raise ValueError("canary axis hash is malformed")
        return value

    @model_validator(mode="after")
    def _distinguishes(self) -> BehavioralIdentityEvidence:
        signatures = {
            self.candidate_signature_sha256,
            self.base_signature_sha256,
            self.substitution_signature_sha256,
        }
        if len(signatures) != 3:
            raise ValueError("behavioral canaries do not distinguish all controls")
        if self.total_model_calls != (
            self.final_model_calls + self.discovery_model_calls + self.replay_model_calls
        ):
            raise ValueError("behavioral canary call accounting differs")
        protocol = {
            "purpose": "identity_discrimination_only",
            "pool_size": self.pool_size,
            "controls": self.controls,
            "repeats": self.repeats,
            "final_transcript_count": self.final_transcript_count,
            "final_model_calls": self.final_model_calls,
            "discovery_model_calls": self.discovery_model_calls,
            "replay_model_calls": self.replay_model_calls,
            "total_model_calls": self.total_model_calls,
            "cost_microusd": self.cost_microusd,
        }
        if self.protocol_sha256 != sha256_digest(protocol):
            raise ValueError("behavioral canary protocol identity differs")
        return self


class TinkerNativeRunAuthority(AuthorityModel):
    schema_version: Literal["u8b-tinker-native-run-authority/v2"] = (
        "u8b-tinker-native-run-authority/v2"
    )
    evidence_class: Literal["real"] = "real"
    correction_commit_sha: Literal[AUTHORITY_COMMIT_SHA] = AUTHORITY_COMMIT_SHA
    correction_record_sha256: Literal[AUTHORITY_RECORD_SHA256] = AUTHORITY_RECORD_SHA256
    preflight_id: str
    candidate_id: str
    corpus_manifest_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    configuration_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    runtime_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    package_lock_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    canary_protocol_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _hash(self) -> TinkerNativeRunAuthority:
        if self.record_sha256 != sha256_digest(_without_hash(self, "record_sha256")):
            raise ValueError("Tinker-native run authority digest differs")
        return self


class TinkerNativeLineageEvidence(AuthorityModel):
    schema_version: Literal["u8b-tinker-native-lineage-evidence/v2"] = (
        "u8b-tinker-native-lineage-evidence/v2"
    )
    evidence_class: EvidenceClass
    correction_record_sha256: Literal[AUTHORITY_RECORD_SHA256] = AUTHORITY_RECORD_SHA256
    authority_commit_sha: Literal[AUTHORITY_COMMIT_SHA] = AUTHORITY_COMMIT_SHA
    governed_commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    run_authority_commit_sha: str | None = Field(default=None, pattern=r"^[0-9a-f]{40}$")
    run_authority_path: str | None = None
    run_authority_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    training: FrozenTrainingAuthority
    candidate: CandidateIdentityObservation
    archive: ArchiveEvidence
    journal: AcquisitionJournal
    endpoint: EndpointBinding
    invalid_path: InvalidPathTest
    canaries: BehavioralIdentityEvidence
    excluded_axis_sha256s: tuple[str, ...]
    local_evidence_represented_as_provider_signed: Literal[False] = False
    u8_complete: Literal[False] = False
    u8b_complete: Literal[False] = False
    round6_execution_authorized: Literal[False] = False
    u8c_authorized: Literal[False] = False
    u9_started: Literal[False] = False
    evidence_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @field_validator("excluded_axis_sha256s")
    @classmethod
    def _excluded(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if not value or value != tuple(sorted(set(value))):
            raise ValueError("excluded axis hashes must be nonempty, sorted, and unique")
        if any(not _SHA256.fullmatch(item) for item in value):
            raise ValueError("excluded axis hash is malformed")
        return value

    @field_validator("run_authority_path")
    @classmethod
    def _authority_path(cls, value: str | None) -> str | None:
        return None if value is None else _repository_path(value)

    @model_validator(mode="after")
    def _fail_closed(self) -> TinkerNativeLineageEvidence:
        layers = (
            self.candidate.evidence_class,
            self.archive.evidence_class,
            self.journal.evidence_class,
            self.endpoint.evidence_class,
            self.invalid_path.evidence_class,
            self.canaries.evidence_class,
        )
        if any(layer != self.evidence_class for layer in layers):
            raise ValueError("real evidence cannot contain synthetic evidence layers")
        run_authority = (
            self.run_authority_commit_sha,
            self.run_authority_path,
            self.run_authority_sha256,
        )
        if self.evidence_class == "real" and any(item is None for item in run_authority):
            raise ValueError("real evidence requires a committed real run authority")
        if self.evidence_class == "synthetic_fixture" and any(
            item is not None for item in run_authority
        ):
            raise ValueError("synthetic evidence cannot bind a real run authority")
        candidate = self.candidate
        expected_training = (
            self.training.corpus_manifest_sha256,
            self.training.configuration_sha256,
            self.training.runtime_sha256,
            self.training.package_lock_sha256,
        )
        observed_training = (
            candidate.corpus_manifest_sha256,
            candidate.configuration_sha256,
            candidate.runtime_sha256,
            candidate.package_lock_sha256,
        )
        if observed_training != expected_training:
            raise ValueError("corpus manifest or training configuration differs")
        if candidate.training_run_lora_rank != self.training.lora_rank:
            raise ValueError("training-run LoRA rank differs from frozen training authority")
        if any(
            item.training_run_id != candidate.training_run_id
            or item.model_path != candidate.model_path
            or item.sdk_version != self.training.sdk_version
            or item.api_identity != self.training.api_identity
            for item in self.journal.entries
        ):
            raise ValueError("authenticated acquisition context identifies another candidate")
        if (
            self.archive.checkpoint_path != candidate.checkpoint_path
            or self.archive.archive_sha256 != candidate.archive_sha256
            or self.archive.size_bytes != candidate.archive_size_bytes
            or self.endpoint.base_model != candidate.base_model
            or self.endpoint.model_path != candidate.model_path
            or self.canaries.bound_candidate_id != candidate.candidate_id
            or self.canaries.bound_checkpoint_path != candidate.model_path
        ):
            raise ValueError("archive, endpoint, or canary binding identifies another candidate")
        if set(self.canaries.axis_sha256s) & set(self.excluded_axis_sha256s):
            raise ValueError("behavioral canary overlap with a governed population")
        invalid = _TINKER_PATH.fullmatch(self.invalid_path.invalid_path)
        assert invalid is not None
        if (
            invalid.group("run") != candidate.training_run_id
            or self.invalid_path.invalid_path == candidate.checkpoint_path
        ):
            raise ValueError("invalid-path test is not candidate-specific")
        payload = self.model_dump(mode="json")
        serialized = json.dumps(payload, sort_keys=True)
        if _CREDENTIAL.search(serialized):
            raise ValueError("durable lineage evidence contains credential-shaped material")
        payload.pop("evidence_sha256")
        if self.evidence_sha256 != sha256_digest(payload):
            raise ValueError("lineage evidence is tampered or noncanonical")
        return self


class TinkerNativeLineageAssessment(AuthorityModel):
    schema_version: Literal["u8b-tinker-native-lineage-assessment/v2"] = (
        "u8b-tinker-native-lineage-assessment/v2"
    )
    evidence_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    verdict: Literal["VERIFIED", "SYNTHETIC/NOT_VERIFIED"]
    real_verified_receipt: str | None
    captured_acquisition_logical_calls: int = Field(ge=0)
    captured_invalid_path_logical_calls: int = Field(ge=0)
    captured_invalid_path_model_calls: int = Field(ge=0)
    captured_canary_model_calls: int = Field(ge=0)
    captured_total_logical_calls: int = Field(ge=0)
    captured_total_model_calls: int = Field(ge=0)
    captured_cost_microusd: int = Field(ge=0)
    offline_verifier_provider_calls: Literal[0] = 0
    offline_verifier_cost_usd: Literal[0.0] = 0.0

    @model_validator(mode="after")
    def _receipt(self) -> TinkerNativeLineageAssessment:
        if self.verdict == "SYNTHETIC/NOT_VERIFIED" and self.real_verified_receipt is not None:
            raise ValueError("synthetic evidence cannot produce a real verified receipt")
        if self.verdict == "VERIFIED" and self.real_verified_receipt is None:
            raise ValueError("real verification requires a receipt")
        if self.captured_total_logical_calls != (
            self.captured_acquisition_logical_calls
            + self.captured_invalid_path_logical_calls
            + self.captured_canary_model_calls
        ):
            raise ValueError("captured logical-call accounting differs")
        if self.captured_total_model_calls != (
            self.captured_invalid_path_model_calls + self.captured_canary_model_calls
        ):
            raise ValueError("captured model-call accounting differs")
        return self


def _committed_bytes(repo: Path, commit_sha: str, relative_path: str) -> bytes:
    result = subprocess.run(
        ["git", "show", f"{commit_sha}:{relative_path}"],
        cwd=repo,
        check=False,
        capture_output=True,
    )
    if result.returncode != 0:
        raise ValueError("committed authority bytes are unavailable")
    return result.stdout


def _validate_correction_authority(repo: Path) -> U8BAuthorityCorrection:
    payload = _committed_bytes(repo, AUTHORITY_COMMIT_SHA, AUTHORITY_RECORD_PATH)
    if sha256_bytes(payload) != AUTHORITY_RECORD_BYTES_SHA256:
        raise ValueError("committed correction authority bytes differ")
    correction = U8BAuthorityCorrection.from_canonical_bytes(payload)
    if correction.record_sha256 != AUTHORITY_RECORD_SHA256:
        raise ValueError("committed correction authority digest differs")
    return correction


def verify_tinker_native_lineage(
    repo: Path,
    evidence: TinkerNativeLineageEvidence | Mapping[str, object] | bytes,
    *,
    retained_archive_bytes: bytes | None = None,
    run_authority_bytes: bytes | None = None,
) -> TinkerNativeLineageAssessment:
    if isinstance(evidence, bytes):
        if _CREDENTIAL.search(evidence.decode("utf-8")):
            raise ValueError("durable lineage evidence contains credential-shaped material")
        validated = validate_canonical_bytes(evidence, TinkerNativeLineageEvidence)
    else:
        serialized = canonical_json_bytes(evidence)
        if _CREDENTIAL.search(serialized.decode("utf-8")):
            raise ValueError("durable lineage evidence contains credential-shaped material")
        # Fresh validation is deliberate: model_copy/model_construct can bypass validators.
        validated = TinkerNativeLineageEvidence.model_validate_json(serialized)
    if not isinstance(validated, TinkerNativeLineageEvidence):
        raise TypeError("lineage validator returned an unexpected model type")
    evidence = validated
    _validate_correction_authority(repo)
    if retained_archive_bytes is not None and (
        len(retained_archive_bytes) != evidence.archive.size_bytes
        or sha256_bytes(retained_archive_bytes) != evidence.archive.archive_sha256
    ):
        raise ValueError("retained archive content hash or byte size differs")
    acquisition_calls = sum(item.logical_calls for item in evidence.journal.entries)
    captured_cost = (
        sum(item.cost_microusd for item in evidence.journal.entries)
        + evidence.invalid_path.cost_microusd
        + evidence.canaries.cost_microusd
    )
    assessment_values = {
        "evidence_sha256": evidence.evidence_sha256,
        "captured_acquisition_logical_calls": acquisition_calls,
        "captured_invalid_path_logical_calls": evidence.invalid_path.logical_calls,
        "captured_invalid_path_model_calls": evidence.invalid_path.model_calls,
        "captured_canary_model_calls": evidence.canaries.total_model_calls,
        "captured_total_logical_calls": (
            acquisition_calls
            + evidence.invalid_path.logical_calls
            + evidence.canaries.total_model_calls
        ),
        "captured_total_model_calls": (
            evidence.invalid_path.model_calls + evidence.canaries.total_model_calls
        ),
        "captured_cost_microusd": captured_cost,
    }
    if evidence.evidence_class == "synthetic_fixture":
        if run_authority_bytes is not None:
            raise ValueError("synthetic verification cannot consume real run authority")
        return TinkerNativeLineageAssessment(
            **assessment_values,
            verdict="SYNTHETIC/NOT_VERIFIED",
            real_verified_receipt=None,
        )
    if retained_archive_bytes is None:
        raise ValueError("real verification requires exact retained archive bytes")
    if run_authority_bytes is None:
        raise ValueError("real verification requires committed run authority bytes")
    run_authority = validate_canonical_bytes(run_authority_bytes, TinkerNativeRunAuthority)
    if not isinstance(run_authority, TinkerNativeRunAuthority):
        raise TypeError("run authority validator returned an unexpected model type")
    if (
        sha256_bytes(run_authority_bytes) != evidence.run_authority_sha256
        or run_authority.correction_commit_sha != evidence.authority_commit_sha
        or run_authority.correction_record_sha256 != evidence.correction_record_sha256
        or run_authority.preflight_id != evidence.candidate.preflight_id
        or run_authority.candidate_id != evidence.candidate.candidate_id
        or run_authority.corpus_manifest_sha256 != evidence.training.corpus_manifest_sha256
        or run_authority.configuration_sha256 != evidence.training.configuration_sha256
        or run_authority.runtime_sha256 != evidence.training.runtime_sha256
        or run_authority.package_lock_sha256 != evidence.training.package_lock_sha256
        or run_authority.canary_protocol_sha256 != evidence.canaries.protocol_sha256
    ):
        raise ValueError("real run authority does not bind the supplied evidence")
    assert evidence.run_authority_commit_sha is not None
    assert evidence.run_authority_path is not None
    if (
        _committed_bytes(repo, evidence.run_authority_commit_sha, evidence.run_authority_path)
        != run_authority_bytes
    ):
        raise ValueError("supplied run authority differs from committed bytes")
    assert_authority_precedes(repo, AUTHORITY_COMMIT_SHA, evidence.run_authority_commit_sha)
    assert_authority_precedes(repo, evidence.run_authority_commit_sha, evidence.governed_commit_sha)
    receipt = sha256_digest(
        {
            "schema_version": "u8b-tinker-native-lineage-receipt/v2",
            "evidence_sha256": evidence.evidence_sha256,
            "candidate_id": evidence.candidate.candidate_id,
            "checkpoint_path": evidence.candidate.checkpoint_path,
            "correction_commit_sha": AUTHORITY_COMMIT_SHA,
            "correction_record_sha256": AUTHORITY_RECORD_SHA256,
            "run_authority_commit_sha": evidence.run_authority_commit_sha,
            "run_authority_path": evidence.run_authority_path,
            "run_authority_sha256": evidence.run_authority_sha256,
        }
    )
    return TinkerNativeLineageAssessment(
        **assessment_values,
        verdict="VERIFIED",
        real_verified_receipt=receipt,
    )


def _entry(**values: object) -> AcquisitionJournalEntry:
    draft = AcquisitionJournalEntry.model_construct(**values, entry_sha256="0" * 64)
    payload = draft.model_dump(mode="python", exclude={"entry_sha256"})
    return AcquisitionJournalEntry(**payload, entry_sha256=sha256_digest(payload))


def build_synthetic_lineage_fixture(
    *, authority_commit_sha: str, governed_commit_sha: str
) -> TinkerNativeLineageEvidence:
    """Build deterministic structural evidence that is permanently marked synthetic."""
    run = "b708d93e-a779-5a3b-8c0b-eb61fdc55ccd:train:0"
    sampler_path = f"tinker://{run}/sampler_weights/u8b-r6-ep2"
    checkpoint_path = f"tinker://{run}/weights/u8b-r6-state-ep2"
    evidence_class: EvidenceClass = "synthetic_fixture"
    training = FrozenTrainingAuthority(
        corpus_manifest_sha256="1" * 64,
        configuration_sha256="2" * 64,
        runtime_sha256="3" * 64,
        package_lock_sha256="4" * 64,
        checkpoint_steps=(100, 200),
    )
    archive_sha = "e" * 64
    candidate = CandidateIdentityObservation(
        evidence_class=evidence_class,
        preflight_id="preflight-u8b-001",
        training_run_preflight_id="preflight-u8b-001",
        training_run_id=run,
        base_model="Qwen/Qwen3.5-4B",
        candidate_id="u8b-r6-candidate-001",
        adapter_path=sampler_path,
        checkpoint_id="u8b-r6-state-ep2",
        checkpoint_path=checkpoint_path,
        model_path=sampler_path,
        corpus_manifest_sha256=training.corpus_manifest_sha256,
        configuration_sha256=training.configuration_sha256,
        runtime_sha256=training.runtime_sha256,
        package_lock_sha256=training.package_lock_sha256,
        archive_sha256=archive_sha,
        archive_size_bytes=1024,
    )
    entries = []
    prior = "0" * 64
    for sequence, operation in enumerate(_OPERATIONS):
        entry = _entry(
            evidence_class=evidence_class,
            sequence=sequence,
            operation=operation,
            captured_at=f"2026-07-16T00:0{sequence}:00Z",
            request_nonce=f"nonce-{sequence}",
            authenticated_context=True,
            request_class=f"{operation}.request",
            request_sha256=f"{sequence + 5:x}" * 64,
            response_class=f"{operation}.response",
            response_sha256=f"{sequence + 10:x}" * 64,
            endpoint_identity="api.tinker.example",
            sdk_version="0.22.7",
            api_identity="tinker-rest-v1",
            training_run_id=run,
            model_path=sampler_path,
            prior_entry_sha256=prior,
            logical_calls=1,
            model_calls=0,
            cost_microusd=0,
        )
        entries.append(entry)
        prior = entry.entry_sha256
    journal_draft = AcquisitionJournal.model_construct(
        evidence_class=evidence_class,
        authorization_window_start="2026-07-16T00:00:00Z",
        authorization_window_end="2026-07-16T01:00:00Z",
        entries=tuple(entries),
        journal_sha256="0" * 64,
    )
    journal_payload = journal_draft.model_dump(mode="python", exclude={"journal_sha256"})
    journal = AcquisitionJournal(**journal_payload, journal_sha256=sha256_digest(journal_payload))
    values = {
        "evidence_class": evidence_class,
        "correction_record_sha256": (AUTHORITY_RECORD_SHA256),
        "authority_commit_sha": authority_commit_sha,
        "governed_commit_sha": governed_commit_sha,
        "training": training,
        "candidate": candidate,
        "archive": ArchiveEvidence(
            evidence_class=evidence_class,
            checkpoint_path=checkpoint_path,
            archive_sha256=archive_sha,
            size_bytes=1024,
            storage_key=f"sha256/{archive_sha[:2]}/{archive_sha}",
            acquisition_response_sha256=entries[3].response_sha256,
        ),
        "journal": journal,
        "endpoint": EndpointBinding(
            evidence_class=evidence_class,
            sampler_id="sampler-u8b-001",
            base_model=candidate.base_model,
            model_path=sampler_path,
            response_sha256=entries[4].response_sha256,
        ),
        "invalid_path": InvalidPathTest(
            evidence_class=evidence_class,
            invalid_path=f"tinker://{run}/sampler_weights/nonexistent-u8b-r6",
            expected_failure_class="NotFoundError",
            observed_failure_class="NotFoundError",
            response_or_exception_sha256="d" * 64,
            model_calls=0,
            cost_microusd=0,
        ),
        "canaries": BehavioralIdentityEvidence(
            evidence_class=evidence_class,
            bound_candidate_id=candidate.candidate_id,
            bound_checkpoint_path=sampler_path,
            discovery_model_calls=0,
            replay_model_calls=0,
            total_model_calls=48,
            cost_microusd=1_997_429,
            protocol_sha256=sha256_digest(
                {
                    "purpose": "identity_discrimination_only",
                    "pool_size": 8,
                    "controls": (
                        "selected_candidate",
                        "base_model",
                        "substituted_checkpoint",
                    ),
                    "repeats": 2,
                    "final_transcript_count": 48,
                    "final_model_calls": 48,
                    "discovery_model_calls": 0,
                    "replay_model_calls": 0,
                    "total_model_calls": 48,
                    "cost_microusd": 1_997_429,
                }
            ),
            pool_manifest_sha256="c" * 64,
            axis_sha256s=("a" * 64, "b" * 64),
            candidate_signature_sha256="7" * 64,
            base_signature_sha256="8" * 64,
            substitution_signature_sha256="9" * 64,
        ),
        "excluded_axis_sha256s": ("5" * 64, "6" * 64),
    }
    draft = TinkerNativeLineageEvidence.model_construct(**values, evidence_sha256="0" * 64)
    payload = draft.model_dump(mode="python", exclude={"evidence_sha256"})
    return TinkerNativeLineageEvidence(**payload, evidence_sha256=sha256_digest(payload))


__all__ = [
    "TinkerNativeRunAuthority",
    "TinkerNativeLineageEvidence",
    "build_synthetic_lineage_fixture",
    "verify_tinker_native_lineage",
]
