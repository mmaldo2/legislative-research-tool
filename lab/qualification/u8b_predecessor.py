"""Deterministic phase-one record for the unmet U8B predecessor.

This module performs repository and installed-package inspection only.  It never
authenticates to Tinker, contacts a provider, trains a model, or runs inference.
The resulting record deliberately keeps U8B and Round 6 blocked.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import re
import subprocess
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator

from .canonical import (
    canonical_json_bytes,
    sha256_bytes,
    sha256_digest,
    validate_canonical_bytes,
)
from .external_lineage_availability import (
    EXPECTED_MISSING_ARTIFACT_CODES,
    ExternalLineageAvailabilityAssessment,
    MissingArtifactCode,
    RepositoryLineageEvidenceError,
    assess_u8_external_lineage_availability,
    validate_repository_relative_path,
)
from .models import AuthorityModel
from .store import atomic_write

_COMMIT = re.compile(r"^[0-9a-f]{40}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_VERSION = re.compile(r"^[0-9]+(?:\.[0-9]+){1,3}(?:[A-Za-z0-9.+-]*)?$")
_SECRET_MATERIAL = re.compile(
    r"(?:Bearer\s+[A-Za-z0-9._~+/=-]{12,}|TINKER_API_KEY\s*=|sk-[A-Za-z0-9_-]{12,})",
    re.IGNORECASE,
)

_PROPOSITION_BY_CODE: dict[MissingArtifactCode, str] = {
    "applicable_canary_evidence_missing": (
        "An applicable behavioral canary distinguishes the exact candidate endpoint from base "
        "and substituted weights."
    ),
    "checkpoint_selection_evidence_missing": (
        "A preregistered selection commitment chooses the exact fresh candidate checkpoint."
    ),
    "corrected_corpus_manifest_missing": (
        "A canonical manifest binds every corrected training-corpus file, hash, and row count."
    ),
    "exact_round6_candidate_identity_missing": (
        "A fresh Round-6 candidate identity binds the base model, adapter, checkpoint, and run."
    ),
    "immutable_candidate_weight_identity_missing": (
        "The selected candidate adapter has an immutable content identity, not only a label "
        "or path."
    ),
    "immutable_checkpoint_identity_missing": (
        "The selected training checkpoint has an immutable content identity."
    ),
    "provider_endpoint_identity_missing": (
        "Provider evidence binds the sampling endpoint to the exact candidate and base model."
    ),
    "provider_no_fallback_evidence_missing": (
        "Provider evidence explicitly proves that the endpoint cannot silently fall back to "
        "base or other weights."
    ),
    "provider_signed_binding_evidence_missing": (
        "A provider-authenticated package signs the service, endpoint, base, adapter, and "
        "checkpoint binding."
    ),
    "training_configuration_evidence_missing": (
        "A canonical configuration binds the exact fresh-candidate training parameters and runtime."
    ),
}

_EXPECTED_RECEIPT_BY_CODE: dict[MissingArtifactCode, str] = {
    "applicable_canary_evidence_missing": "provider-bound canary challenge and response receipt",
    "checkpoint_selection_evidence_missing": "precommitted checkpoint-selection record",
    "corrected_corpus_manifest_missing": "canonical corrected-corpus manifest",
    "exact_round6_candidate_identity_missing": "fresh training-run and candidate identity record",
    "immutable_candidate_weight_identity_missing": "adapter archive digest bound to provider path",
    "immutable_checkpoint_identity_missing": "checkpoint archive digest bound to provider path",
    "provider_endpoint_identity_missing": "endpoint introspection receipt naming exact model path",
    "provider_no_fallback_evidence_missing": "explicit provider no-fallback attestation",
    "provider_signed_binding_evidence_missing": (
        "provider-signed lineage and service-binding envelope"
    ),
    "training_configuration_evidence_missing": "canonical training configuration and runtime lock",
}

_SDK_PATHS = (
    "tinker/lib/public_interfaces/rest_client.py",
    "tinker/lib/public_interfaces/service_client.py",
    "tinker/types/_pydantic_types/save_weights_for_sampler_response.py",
    "tinker/types/checkpoint.py",
    "tinker/types/checkpoint_archive_url_response.py",
    "tinker/types/save_weights_response.py",
    "tinker/types/training_run.py",
    "tinker/types/weights_info_response.py",
)

_AUDITED_SDK_VERSION = "0.22.7"
_AUDITED_SDK_FILES: dict[str, tuple[str, int]] = {
    "tinker/lib/public_interfaces/rest_client.py": (
        "c3ecb3d665cad7c0c8c667eb74f5a0ba6712840b68ec753b27d70ed47aad3d7c",
        39870,
    ),
    "tinker/lib/public_interfaces/service_client.py": (
        "d67e8d9154e23935d58c8a555343a56993e4e90001452336fc246f6f4de6d6ab",
        20514,
    ),
    "tinker/types/_pydantic_types/save_weights_for_sampler_response.py": (
        "cff8bb2e127e136caaff91a47bb560f44f8eeb636a2b2d882639b3a3468f7163",
        668,
    ),
    "tinker/types/checkpoint.py": (
        "2ff969ce3bdede63ae84b712327050c8dc9e5c618f2c02bc9964dc0a1ee54d50",
        1909,
    ),
    "tinker/types/checkpoint_archive_url_response.py": (
        "cd92095c0733807a201f00fe25087c18618c483f196cfa3129b682adf1ed8433",
        310,
    ),
    "tinker/types/save_weights_response.py": (
        "d90cc5ef56d24b8aff20d916fcfedd3ca350102f3f668729c7260ce0bdd4baf5",
        301,
    ),
    "tinker/types/training_run.py": (
        "ffa42e84e9b745f3314c8c5b60a9c78c059183a4d61021918947e8d83a1d978e",
        1075,
    ),
    "tinker/types/weights_info_response.py": (
        "bd911cf01fc5be3fc323fb1e2a165d9e00da909da6ec3898b6f708c57e451c84",
        353,
    ),
}

_CANDIDATE_CREATION_CAPTURE_REQUIREMENTS = (
    "canonical corrected-corpus manifest with file hashes and row counts",
    "canonical training configuration, dependency lock, and runtime identity",
    "fresh training run, base model, adapter, and checkpoint identifiers",
    "training and sampler checkpoint paths plus downloaded archive content hashes",
    "precommitted checkpoint-selection rule and selected checkpoint receipt",
    "sampling endpoint introspection binding base_model and exact model_path",
    "provider-authenticated service binding and explicit no-fallback evidence, if available",
    "applicable behavioral canary challenge and response bound to the exact endpoint",
)

_PARTIAL_PROVIDER_SURFACES = (
    "checkpoint path and metadata",
    "checkpoint archive download",
    "sampler base_model and model_path introspection",
)

_UNDOCUMENTED_REQUIRED_SURFACES = (
    "provider-authenticated immutable weight digest",
    "provider-signed service and lineage binding package",
    "explicit endpoint no-fallback attestation",
)

_HISTORY_SEARCH_PATTERN = (
    "tinker://|round6_candidate_adapter|immutable_weight_sha256|"
    "provider_sampler_path|candidate_id"
)
_ROUND6_MARKER = re.compile(
    r"(?:round[-_ ]?6|round6_candidate_adapter|\br6[-_/a-z0-9]*)",
    re.IGNORECASE,
)
_TINKER_URI = re.compile(r"tinker://[^\s\"']+", re.IGNORECASE)
_IDENTITY_VALUE = re.compile(
    r"(?:candidate_id|adapter_id)[\"']?\s*[:=]\s*[\"']([^\"']+)",
    re.IGNORECASE,
)
_NON_AUTHORITY_VERIFIER_PATHS = frozenset(
    {
        "lab/qualification/adapter_lineage.py",
        "lab/qualification/specs/u8b_predecessor_blocker.json",
        "lab/qualification/tinker_native_lineage.py",
        "lab/qualification/u8b_predecessor.py",
    }
)

ProviderCapabilityCode = Literal[
    "checkpoint_path_and_metadata_surface",
    "download_archive_surface",
    "sampler_binding_introspection_surface",
    "provider_signed_lineage_surface",
    "explicit_no_fallback_surface",
]

_PROVIDER_CAPABILITY_FINDINGS: dict[ProviderCapabilityCode, tuple[str, str, tuple[str, ...]]] = {
    "checkpoint_path_and_metadata_surface": (
        "documented_partial_support",
        "The public API documents checkpoint paths, IDs, types, timestamps, sizes, visibility, and "
        "expiry, but not a provider-authenticated content digest.",
        (
            "https://tinker-docs.thinkingmachines.ai/tinker/api-reference/restclient/",
            "https://tinker-docs.thinkingmachines.ai/tinker/api-reference/types/",
        ),
    ),
    "download_archive_surface": (
        "documented_partial_support",
        "The public API documents a signed download URL for a checkpoint archive; the URL "
        "signature authorizes download and is not documented as a signature over lineage or "
        "archive content.",
        (
            "https://tinker-docs.thinkingmachines.ai/tinker/api-reference/types/"
            "checkpointarchiveurlresponse/",
            "https://tinker-docs.thinkingmachines.ai/tutorials/core-concepts/weights/",
        ),
    ),
    "sampler_binding_introspection_surface": (
        "documented_partial_support",
        "The public API accepts an exact model_path when creating a sampling client and documents "
        "sampler introspection returning base_model and model_path, but not a signed response.",
        (
            "https://tinker-docs.thinkingmachines.ai/tinker/api-reference/restclient/",
            "https://tinker-docs.thinkingmachines.ai/tinker/api-reference/serviceclient/",
        ),
    ),
    "provider_signed_lineage_surface": (
        "not_publicly_documented",
        "The audited public API and installed response schemas do not document a provider-signed "
        "lineage package binding service, endpoint, base, adapter, and checkpoint.",
        ("https://tinker-docs.thinkingmachines.ai/tinker/api-reference/types/",),
    ),
    "explicit_no_fallback_surface": (
        "not_publicly_documented",
        "The audited public API and installed response schemas do not document an explicit "
        "no-fallback attestation for a sampling endpoint.",
        (
            "https://tinker-docs.thinkingmachines.ai/tinker/compatible-apis/openai/",
            "https://tinker-docs.thinkingmachines.ai/tinker/api-reference/restclient/",
        ),
    ),
}


def _reject_secrets(value: object) -> None:
    serialized = json.dumps(
        value,
        sort_keys=True,
        default=lambda item: item.model_dump(mode="json"),
    )
    if _SECRET_MATERIAL.search(serialized):
        raise ValueError("U8B predecessor record must not contain credentials or secret material")


class InstalledSDKFile(AuthorityModel):
    schema_version: Literal["u8b-installed-sdk-file/v1"] = "u8b-installed-sdk-file/v1"
    path: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    size_bytes: int = Field(gt=0)

    @field_validator("path")
    @classmethod
    def _path(cls, value: str) -> str:
        return validate_repository_relative_path(value, "installed SDK path")


class InstalledSDKObservation(AuthorityModel):
    schema_version: Literal["u8b-installed-sdk-observation/v1"] = (
        "u8b-installed-sdk-observation/v1"
    )
    package: Literal["tinker"] = "tinker"
    version: str
    files: tuple[InstalledSDKFile, ...]
    provider_calls: Literal[0] = 0
    authenticated: Literal[False] = False
    observation_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @field_validator("version")
    @classmethod
    def _version(cls, value: str) -> str:
        if not _VERSION.fullmatch(value):
            raise ValueError("installed SDK version is malformed")
        return value

    @model_validator(mode="after")
    def _exact_observation(self) -> InstalledSDKObservation:
        if self.version != _AUDITED_SDK_VERSION:
            raise ValueError("installed SDK version differs from the audited version")
        if tuple(item.path for item in self.files) != _SDK_PATHS:
            raise ValueError("installed SDK file inventory differs")
        if any(
            (item.sha256, item.size_bytes) != _AUDITED_SDK_FILES[item.path]
            for item in self.files
        ):
            raise ValueError("installed SDK content differs from the audited package")
        payload = self.model_dump(mode="json", exclude={"observation_sha256"})
        if self.observation_sha256 != sha256_digest(payload):
            raise ValueError("installed SDK observation digest differs")
        return self


class ProviderCapabilityObservation(AuthorityModel):
    schema_version: Literal["u8b-provider-capability-observation/v1"] = (
        "u8b-provider-capability-observation/v1"
    )
    code: ProviderCapabilityCode
    status: Literal["documented_partial_support", "not_publicly_documented"]
    finding: str
    official_public_sources: tuple[str, ...]
    accessed_on: Literal["2026-07-16"] = "2026-07-16"
    provider_calls: Literal[0] = 0

    @model_validator(mode="after")
    def _exact_finding(self) -> ProviderCapabilityObservation:
        status, finding, sources = _PROVIDER_CAPABILITY_FINDINGS[self.code]
        if (self.status, self.finding, self.official_public_sources) != (
            status,
            finding,
            sources,
        ):
            raise ValueError("provider capability observation differs from the frozen audit")
        return self


class U8BEvidenceMatrixRow(AuthorityModel):
    schema_version: Literal["u8b-evidence-matrix-row/v1"] = "u8b-evidence-matrix-row/v1"
    reason: MissingArtifactCode
    proposition: str
    expected_local_artifact: str
    local_basis_sha256s: tuple[str, ...]
    local_verifier_commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    evidence_class: Literal["committed_absence_observation"] = (
        "committed_absence_observation"
    )
    authenticates_exact_candidate: Literal[False] = False
    authorized_external_operation: Literal["none_no_candidate"] = "none_no_candidate"
    transmitted_data: Literal["none"] = "none"
    expected_receipt: str
    expected_cost_usd: Literal[0.0] = 0.0
    verdict: Literal["missing_predecessor"] = "missing_predecessor"

    @field_validator("expected_local_artifact")
    @classmethod
    def _artifact_path(cls, value: str) -> str:
        return validate_repository_relative_path(value, "expected lineage artifact path")

    @field_validator("local_basis_sha256s")
    @classmethod
    def _hashes(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if not value or value != tuple(sorted(set(value))):
            raise ValueError("local basis hashes must be nonempty, sorted, and unique")
        if any(not _SHA256.fullmatch(item) for item in value):
            raise ValueError("local basis hashes must be full lowercase SHA-256 values")
        return value

    @model_validator(mode="after")
    def _exact_row(self) -> U8BEvidenceMatrixRow:
        if (
            self.proposition != _PROPOSITION_BY_CODE[self.reason]
            or self.expected_receipt != _EXPECTED_RECEIPT_BY_CODE[self.reason]
        ):
            raise ValueError("U8B evidence row differs from its exact missing proposition")
        return self


class U8BCandidateCreationPredecessor(AuthorityModel):
    schema_version: Literal["u8b-candidate-creation-predecessor/v1"] = (
        "u8b-candidate-creation-predecessor/v1"
    )
    decision: Literal["fresh_candidate_creation_is_smallest_unmet_predecessor"] = (
        "fresh_candidate_creation_is_smallest_unmet_predecessor"
    )
    authorization_required: Literal["separate_training_authorization"] = (
        "separate_training_authorization"
    )
    training_authorized_here: Literal[False] = False
    provider_call_requested_here: Literal[False] = False
    evidence_to_capture_during_authorized_creation: tuple[str, ...] = (
        _CANDIDATE_CREATION_CAPTURE_REQUIREMENTS
    )

    @model_validator(mode="after")
    def _exact_capture_requirements(self) -> U8BCandidateCreationPredecessor:
        if (
            self.evidence_to_capture_during_authorized_creation
            != _CANDIDATE_CREATION_CAPTURE_REQUIREMENTS
        ):
            raise ValueError("candidate-creation evidence requirements differ")
        return self


class U8BProviderContractAssessment(AuthorityModel):
    schema_version: Literal["u8b-provider-contract-assessment/v1"] = (
        "u8b-provider-contract-assessment/v1"
    )
    status: Literal["not_satisfiable_from_publicly_documented_interface"] = (
        "not_satisfiable_from_publicly_documented_interface"
    )
    partial_surfaces: tuple[str, ...] = _PARTIAL_PROVIDER_SURFACES
    undocumented_required_surfaces: tuple[str, ...] = _UNDOCUMENTED_REQUIRED_SURFACES
    provider_impossibility_claimed: Literal[False] = False
    provider_confirmation_or_authority_revision_required: Literal[True] = True

    @model_validator(mode="after")
    def _exact_contract_surfaces(self) -> U8BProviderContractAssessment:
        if (
            self.partial_surfaces != _PARTIAL_PROVIDER_SURFACES
            or self.undocumented_required_surfaces != _UNDOCUMENTED_REQUIRED_SURFACES
        ):
            raise ValueError("provider contract surface inventory differs")
        return self


class ReachableHistoryInventory(AuthorityModel):
    schema_version: Literal["u8b-reachable-history-inventory/v1"] = (
        "u8b-reachable-history-inventory/v1"
    )
    scope: Literal["all_ancestors_of_implementation_commit"] = (
        "all_ancestors_of_implementation_commit"
    )
    search_pattern: Literal[
        "tinker://|round6_candidate_adapter|immutable_weight_sha256|"
        "provider_sampler_path|candidate_id"
    ] = _HISTORY_SEARCH_PATTERN
    examined_blob_count: int = Field(gt=0)
    examined_blob_manifest_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    candidate_like_hits: tuple[str, ...] = ()
    exact_fresh_candidate_found: Literal[False] = False
    inventory_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _fail_closed_inventory(self) -> ReachableHistoryInventory:
        if self.candidate_like_hits:
            raise ValueError("reachable history inventory contains candidate-like evidence")
        payload = self.model_dump(mode="json", exclude={"inventory_sha256"})
        if self.inventory_sha256 != sha256_digest(payload):
            raise ValueError("reachable history inventory digest differs")
        return self


class U8BPredecessorBlockerRecord(AuthorityModel):
    schema_version: Literal["u8b-predecessor-blocker/v1"] = "u8b-predecessor-blocker/v1"
    phase: Literal["U8B-phase-1"] = "U8B-phase-1"
    decision: Literal["A_no_exact_fresh_candidate"] = "A_no_exact_fresh_candidate"
    implementation_commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    repository_assessment: ExternalLineageAvailabilityAssessment
    installed_sdk_observation: InstalledSDKObservation
    provider_capability_observations: tuple[ProviderCapabilityObservation, ...]
    reachable_history_inventory: ReachableHistoryInventory
    evidence_matrix: tuple[U8BEvidenceMatrixRow, ...]
    predecessor: U8BCandidateCreationPredecessor
    provider_contract: U8BProviderContractAssessment
    provider_calls: Literal[0] = 0
    paid_cost_usd: Literal[0.0] = 0.0
    authenticated_provider_operation_occurred: Literal[False] = False
    fresh_round6_candidate_exists: Literal[False] = False
    u8b_complete: Literal[False] = False
    u8_status: Literal["DRAFT/BLOCKED"] = "DRAFT/BLOCKED"
    claim_eligible: Literal[False] = False
    round6_execution_authorized: Literal[False] = False
    u8c_freeze_or_execution_authorized: Literal[False] = False
    u9_started: Literal[False] = False
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _fail_closed_record(self) -> U8BPredecessorBlockerRecord:
        if (
            self.implementation_commit_sha
            != self.repository_assessment.verifier_implementation_commit_sha
        ):
            raise ValueError("U8B record and repository assessment bind different commits")
        if self.repository_assessment.missing_artifact_codes != EXPECTED_MISSING_ARTIFACT_CODES:
            raise ValueError("U8B repository assessment differs from the exact missing set")
        if tuple(item.code for item in self.provider_capability_observations) != tuple(
            sorted(_PROVIDER_CAPABILITY_FINDINGS)
        ):
            raise ValueError("provider capability inventory differs")
        if tuple(item.reason for item in self.evidence_matrix) != EXPECTED_MISSING_ARTIFACT_CODES:
            raise ValueError("U8B evidence matrix differs from the exact missing set")
        observations = {item.code: item for item in self.repository_assessment.missing_artifacts}
        for row in self.evidence_matrix:
            observation = observations[row.reason]
            if (
                row.local_basis_sha256s != observation.basis_artifact_sha256s
                or row.local_verifier_commit_sha != observation.verifier_implementation_commit_sha
                or row.expected_local_artifact != observation.expected_path
            ):
                raise ValueError("U8B evidence row differs from its repository observation")
        payload = self.model_dump(mode="json", exclude={"record_sha256"})
        _reject_secrets(payload)
        if self.record_sha256 != sha256_digest(payload):
            raise ValueError("U8B predecessor record digest differs")
        return self

    @classmethod
    def from_canonical_bytes(cls, payload: bytes) -> U8BPredecessorBlockerRecord:
        record = validate_canonical_bytes(payload, cls)
        if not isinstance(record, cls):
            raise TypeError("canonical validator returned an unexpected model type")
        return record


def inspect_installed_tinker_sdk() -> InstalledSDKObservation:
    """Hash the installed public SDK surfaces without initializing a client."""

    distribution = importlib.metadata.distribution("tinker")
    version = distribution.version
    files: list[InstalledSDKFile] = []
    for path in _SDK_PATHS:
        full_path = Path(distribution.locate_file(path))
        payload = full_path.read_bytes()
        if not payload:
            raise RuntimeError(f"installed Tinker SDK file is empty: {path}")
        files.append(
            InstalledSDKFile(path=path, sha256=sha256_bytes(payload), size_bytes=len(payload))
        )
    values = {
        "schema_version": "u8b-installed-sdk-observation/v1",
        "package": "tinker",
        "version": version,
        "files": tuple(files),
        "provider_calls": 0,
        "authenticated": False,
    }
    return InstalledSDKObservation(**values, observation_sha256=sha256_digest(values))


def _git_optional(repo: Path, *args: str) -> bytes | None:
    try:
        return subprocess.run(
            ["git", *args],
            cwd=repo,
            check=True,
            capture_output=True,
        ).stdout
    except subprocess.CalledProcessError:
        return None
    except OSError as exc:
        raise RepositoryLineageEvidenceError(
            f"unable to inventory reachable history: git {' '.join(args)}"
        ) from exc


def inventory_reachable_candidate_history(
    *, repo: Path, implementation_commit_sha: str
) -> ReachableHistoryInventory:
    """Fail on concrete Round-6 candidate evidence anywhere in reachable text history."""

    repo = repo.resolve()
    log_payload = _git_optional(
        repo,
        "log",
        implementation_commit_sha,
        "--no-renames",
        "-G",
        _HISTORY_SEARCH_PATTERN,
        "--format=@@%H",
        "--name-only",
    )
    if log_payload is None:
        raise RepositoryLineageEvidenceError("unable to enumerate candidate-like history")

    commit: str | None = None
    changed_pairs: set[tuple[str, str]] = set()
    for raw_line in log_payload.decode("utf-8").splitlines():
        line = raw_line.strip()
        if line.startswith("@@"):
            commit = line[2:]
        elif line and commit is not None:
            changed_pairs.add((commit, line))

    examined: set[str] = set()
    hits: set[str] = set()
    for changed_commit, path in sorted(changed_pairs):
        parents_payload = _git_optional(repo, "rev-list", "--parents", "-n", "1", changed_commit)
        if parents_payload is None:
            raise RepositoryLineageEvidenceError("unable to enumerate history parents")
        revisions = parents_payload.decode("ascii").strip().split()
        for revision in revisions:
            blob = _git_optional(repo, "show", f"{revision}:{path}")
            if blob is None:
                continue
            try:
                content = blob.decode("utf-8")
            except UnicodeDecodeError:
                continue
            blob_sha256 = sha256_bytes(blob)
            token = f"{revision}:{path}:{blob_sha256}"
            examined.add(token)
            tinker_uris = _TINKER_URI.findall(content)
            identity_values = _IDENTITY_VALUE.findall(content)
            round6_identity = any(
                _ROUND6_MARKER.search(value) is not None
                for value in (*tinker_uris, *identity_values)
            )
            round6_path = _ROUND6_MARKER.search(path) is not None
            complete_identity_fields = all(
                marker in content
                for marker in (
                    "candidate_id",
                    "immutable_weight_sha256",
                    "provider_sampler_path",
                )
            )
            candidate_like = (
                complete_identity_fields or round6_identity or (round6_path and tinker_uris)
            )
            is_non_authority_source = (
                path.startswith("tests/") or path in _NON_AUTHORITY_VERIFIER_PATHS
            )
            if candidate_like and not is_non_authority_source:
                hits.add(token)

    if hits:
        raise RepositoryLineageEvidenceError(
            "candidate-like Round-6 evidence exists in reachable history: "
            + ", ".join(sorted(hits))
        )
    if not examined:
        raise RepositoryLineageEvidenceError(
            "reachable history inventory examined no candidate-relevant text blobs"
        )
    values = {
        "schema_version": "u8b-reachable-history-inventory/v1",
        "scope": "all_ancestors_of_implementation_commit",
        "search_pattern": _HISTORY_SEARCH_PATTERN,
        "examined_blob_count": len(examined),
        "examined_blob_manifest_sha256": sha256_digest(tuple(sorted(examined))),
        "candidate_like_hits": (),
        "exact_fresh_candidate_found": False,
    }
    return ReachableHistoryInventory(**values, inventory_sha256=sha256_digest(values))


def build_u8b_predecessor_record(
    *,
    repo: Path,
    implementation_commit_sha: str,
    allow_ancestor_commit: bool = False,
) -> U8BPredecessorBlockerRecord:
    """Build the stopping-decision A record from committed evidence only."""

    if not _COMMIT.fullmatch(implementation_commit_sha):
        raise ValueError("implementation commit must be a full lowercase Git commit")
    repository_assessment = assess_u8_external_lineage_availability(
        repo=repo,
        verifier_implementation_commit_sha=implementation_commit_sha,
        allow_ancestor_commit=allow_ancestor_commit,
    )
    history_inventory = inventory_reachable_candidate_history(
        repo=repo,
        implementation_commit_sha=implementation_commit_sha,
    )
    sdk = inspect_installed_tinker_sdk()
    capabilities = tuple(
        ProviderCapabilityObservation(
            code=code,
            status=_PROVIDER_CAPABILITY_FINDINGS[code][0],
            finding=_PROVIDER_CAPABILITY_FINDINGS[code][1],
            official_public_sources=_PROVIDER_CAPABILITY_FINDINGS[code][2],
        )
        for code in sorted(_PROVIDER_CAPABILITY_FINDINGS)
    )
    observations = {item.code: item for item in repository_assessment.missing_artifacts}
    matrix = tuple(
        U8BEvidenceMatrixRow(
            reason=code,
            proposition=_PROPOSITION_BY_CODE[code],
            expected_local_artifact=observations[code].expected_path,
            local_basis_sha256s=observations[code].basis_artifact_sha256s,
            local_verifier_commit_sha=implementation_commit_sha,
            expected_receipt=_EXPECTED_RECEIPT_BY_CODE[code],
        )
        for code in EXPECTED_MISSING_ARTIFACT_CODES
    )
    values = {
        "schema_version": "u8b-predecessor-blocker/v1",
        "phase": "U8B-phase-1",
        "decision": "A_no_exact_fresh_candidate",
        "implementation_commit_sha": implementation_commit_sha,
        "repository_assessment": repository_assessment,
        "installed_sdk_observation": sdk,
        "provider_capability_observations": capabilities,
        "reachable_history_inventory": history_inventory,
        "evidence_matrix": matrix,
        "predecessor": U8BCandidateCreationPredecessor(),
        "provider_contract": U8BProviderContractAssessment(),
        "provider_calls": 0,
        "paid_cost_usd": 0.0,
        "authenticated_provider_operation_occurred": False,
        "fresh_round6_candidate_exists": False,
        "u8b_complete": False,
        "u8_status": "DRAFT/BLOCKED",
        "claim_eligible": False,
        "round6_execution_authorized": False,
        "u8c_freeze_or_execution_authorized": False,
        "u9_started": False,
    }
    return U8BPredecessorBlockerRecord(**values, record_sha256=sha256_digest(values))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--implementation-commit", required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    record = build_u8b_predecessor_record(
        repo=args.repo,
        implementation_commit_sha=args.implementation_commit,
    )
    payload = canonical_json_bytes(record)
    if args.output is None:
        print(payload.decode("utf-8"))
    else:
        atomic_write(args.output, payload)
        print(f"wrote {args.output}: {record.record_sha256}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "InstalledSDKFile",
    "InstalledSDKObservation",
    "ProviderCapabilityObservation",
    "ReachableHistoryInventory",
    "U8BCandidateCreationPredecessor",
    "U8BEvidenceMatrixRow",
    "U8BPredecessorBlockerRecord",
    "U8BProviderContractAssessment",
    "build_u8b_predecessor_record",
    "inspect_installed_tinker_sdk",
    "inventory_reachable_candidate_history",
]
