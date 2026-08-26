"""Append-only U7 experiment-contract evidence models and historical U6 binding.

U7 is a design qualification layer.  It may freeze executable predicates and prove that
the implementation which interprets them is immutable, but it cannot authorize provider
traffic or make a result claim eligible.  The U6 predecessor is referenced by scalar Git
identities so the 58 MB U6 portable bundle is not copied into every later closure.
"""

from __future__ import annotations

import io
import json
import re
import subprocess
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator

from .canonical import sha256_bytes
from .models import ArtifactRef, AuthorityModel, ExecutionMode
from .store import LocalAuthorityStore

TASK_ID = "lift.pairwise2_118house"

U6_EVIDENCE_COMMIT_SHA = "0e5ee6d8efc631993baa4db29a7b983547c1a613"
U6_IMPLEMENTATION_COMMIT_SHA = "5d5ece2f17584a18514c385478e90a8cde0c940e"
U6_ROOT_PATH = "lab/qualification/registry/phase1_pairwise2_u6r1_draft.json"
U6_ROOT_SHA256 = "4c6a6926c00a06d9c210f401f3e2b102d2ee3b3d47a2f86963c9d78f8bc38949"
U6_ROOT_SIZE_BYTES = 844
U6_MANIFEST_SHA256 = "85a36a1b7f1af4837035d4bb3f591f3cdd5578f4fd00df981fefdddfe4a91650"
U6_MANIFEST_SIZE_BYTES = 4505
U6_BUNDLE_PATH = "lab/qualification/portable/phase1_pairwise2_u6r1_draft.zip"
U6_BUNDLE_SHA256 = "968e688709688ee39c5bfb8903843d1d1631e47bb345c08bbc5cb16e9dc0cf0c"
U6_BUNDLE_SIZE_BYTES = 58_775_114

U6_BLOCKERS = (
    "external_adapter_lineage_completeness_unverified",
    "independent_reviewer_approvals_missing",
)
U7_BLOCKERS = (
    "external_adapter_lineage_completeness_unverified",
    "independent_reviewer_approvals_missing",
)
U7_SUCCESSOR_SEQUENCE = (
    "complete_u8",
    "complete_u9",
    "only_then_round6_claim_eligible_evaluation",
)
U7_MUTATION_NAMES = (
    "claim_eligibility_flip",
    "compiled_plan_blocker_deletion",
    "dependency_omission",
    "inherited_blocker_deletion",
    "predecessor_root_substitution",
    "profile_spec_identity_substitution",
    "provider_call_authorization",
    "round6_execution_authorization",
    "successor_sequence_reorder",
)

U6_DEPENDENCY_PATHS = tuple(
    sorted(
        (
            "lab/ablation.py",
            "lab/batch.py",
            "lab/experiments/lift_analysis.py",
            "lab/experiments/sft_corpus.py",
            "lab/graders.py",
            "lab/grounding.py",
            "lab/harness.py",
            "lab/manifest.py",
            "lab/openmodel_driver.py",
            "lab/qualification/admission.py",
            "lab/qualification/build_u6.py",
            "lab/qualification/build_u6_successor.py",
            "lab/qualification/canonical.py",
            "lab/qualification/coverage.py",
            "lab/qualification/health.py",
            "lab/qualification/models.py",
            "lab/qualification/outcomes.py",
            "lab/qualification/registry.py",
            "lab/qualification/replay.py",
            "lab/qualification/store.py",
            "lab/qualification/u5_successor.py",
            "lab/qualification/u6_evidence.py",
            "lab/qualification/u6_successor.py",
            "lab/qualification/verify_u5_successor.py",
            "lab/qualification/verify_u6.py",
            "lab/qualification/verify_u6_successor.py",
            "lab/run.py",
            "lab/scoring.py",
            "lab/solvers.py",
            "lab/trace.py",
            "tests/test_lab/test_qualification_health.py",
            "tests/test_lab/test_qualification_replay.py",
            "tests/test_lab/test_qualification_u6_evidence.py",
            "tests/test_lab/test_qualification_u6_successor.py",
        )
    )
)

U7_DEPENDENCY_PATHS = tuple(
    sorted(
        (
            ".gitattributes",
            "pyproject.toml",
            "uv.lock",
            "lab/ablation.py",
            "lab/experiments/requirements-tinker.txt",
            "lab/harness_frame.py",
            "lab/harness_mechanisms.py",
            "lab/manifest.py",
            "lab/openmodel_driver.py",
            "lab/qualification/admission.py",
            "lab/qualification/build_round6_u7r2_spec.py",
            "lab/qualification/build_u7_experiment_contract.py",
            "lab/qualification/build_u7_experiment_profile.py",
            "lab/qualification/canonical.py",
            "lab/qualification/claim_reporting.py",
            "lab/qualification/coverage.py",
            "lab/qualification/experiment_spec.py",
            "lab/qualification/models.py",
            "lab/qualification/replay.py",
            "lab/qualification/reporting.py",
            "lab/qualification/round6_analysis.py",
            "lab/qualification/round6_execution.py",
            "lab/qualification/round6_executor.py",
            "lab/qualification/round6_production_driver.py",
            "lab/qualification/round6_row_verification.py",
            "lab/qualification/semantic_canary.py",
            "lab/qualification/side_effect_inventory.py",
            "lab/qualification/store.py",
            "lab/qualification/u7_experiment_contract.py",
            "lab/qualification/verify_u7_experiment_contract.py",
            "tests/test_lab/test_ablation.py",
            "tests/test_lab/test_build_round6_u7r2_spec.py",
            "tests/test_lab/test_claim_reporting_u7.py",
            "tests/test_lab/test_harness_frame.py",
            "tests/test_lab/test_manifest.py",
            "tests/test_lab/test_openmodel_driver.py",
            "tests/test_lab/test_qualification_admission.py",
            "tests/test_lab/test_qualification_grounding.py",
            "tests/test_lab/test_qualification_experiment_spec.py",
            "tests/test_lab/test_qualification_replay.py",
            "tests/test_lab/test_qualification_reporting_u7.py",
            "tests/test_lab/test_qualification_round6_analysis.py",
            "tests/test_lab/test_round6_execution_schema_versions.py",
            "tests/test_lab/test_round6_executor.py",
            "tests/test_lab/test_round6_reservation_contract.py",
            "tests/test_lab/test_round6_row_verification.py",
            "tests/test_lab/test_qualification_semantic_canary.py",
            "tests/test_lab/test_round6_production_driver.py",
            "tests/test_lab/test_qualification_side_effect_inventory.py",
            "tests/test_lab/test_qualification_u7_contract.py",
            "tests/test_lab/test_round6_legacy_runner_gate.py",
        )
    )
)


class U7ContractError(ValueError):
    """Raised when U7 authority is partial, substituted, or fail-open."""


class NamedArtifactRef(AuthorityModel):
    name: str = Field(min_length=1)
    artifact: ArtifactRef


def canonical_document_bytes(value) -> bytes:
    """Canonical pretty encoding for committed, human-reviewable authority documents."""

    if isinstance(value, AuthorityModel):
        value = value.model_dump(mode="json", exclude_none=False)
    return (json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")


def _commit(value: str, label: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{40}", value):
        raise ValueError(f"{label} must be an exact lowercase Git commit SHA")
    return value


def _digest(value: str, label: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError(f"{label} must be an exact lowercase SHA-256")
    return value


def git_show(repo: Path, commit: str, path: str) -> bytes:
    try:
        return subprocess.run(
            ["git", "show", f"{commit}:{path}"],
            cwd=repo,
            check=True,
            capture_output=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        raise U7ContractError(f"cannot read {path} from commit {commit}") from exc


def verify_ancestor(repo: Path, older: str, newer: str) -> None:
    try:
        subprocess.run(
            ["git", "merge-base", "--is-ancestor", older, newer],
            cwd=repo,
            check=True,
            capture_output=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise U7ContractError(
            f"commit ordering failed: {older} is not an ancestor of {newer}"
        ) from exc


def _resolve_exact_commit(repo: Path, commit: str) -> None:
    try:
        resolved = subprocess.run(
            ["git", "rev-parse", "--verify", f"{commit}^{{commit}}"],
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError) as exc:
        raise U7ContractError(f"cannot resolve exact U7 commit {commit}") from exc
    if resolved != commit:
        raise U7ContractError(f"U7 commit {commit} did not resolve to its exact identity")


def _verify_strict_ancestor(repo: Path, older: str, newer: str) -> None:
    if older == newer:
        raise U7ContractError("U7 governance boundaries require distinct, strictly ordered commits")
    verify_ancestor(repo, older, newer)


class U6PredecessorDescriptor(AuthorityModel):
    schema_version: Literal["phase1-pairwise2-u6-predecessor/v1"]
    evidence_commit_sha: Literal[U6_EVIDENCE_COMMIT_SHA]
    implementation_commit_sha: Literal[U6_IMPLEMENTATION_COMMIT_SHA]
    root_path: Literal[U6_ROOT_PATH]
    root_sha256: Literal[U6_ROOT_SHA256]
    root_size_bytes: Literal[U6_ROOT_SIZE_BYTES]
    manifest_sha256: Literal[U6_MANIFEST_SHA256]
    manifest_size_bytes: Literal[U6_MANIFEST_SIZE_BYTES]
    bundle_path: Literal[U6_BUNDLE_PATH]
    bundle_sha256: Literal[U6_BUNDLE_SHA256]
    bundle_size_bytes: Literal[U6_BUNDLE_SIZE_BYTES]
    blockers: tuple[str, ...]
    qualification_state: Literal["draft"] = "draft"
    analysis_only: Literal[True] = True
    claim_eligible: Literal[False] = False

    @model_validator(mode="after")
    def _exact_scope(self):
        if self.blockers != U6_BLOCKERS:
            raise ValueError("U6 predecessor descriptor changed the exact inherited blockers")
        return self


class U3PopulationAuthority(AuthorityModel):
    """Exact U3r1 population recovered through the authenticated U6 -> U3 chain."""

    schema_version: Literal["phase1-pairwise2-u3-population-authority/v1"]
    evidence_commit_sha: str
    root_sha256: str
    manifest_sha256: str
    bundle_sha256: str
    instance_inventory: ArtifactRef
    prompt_inventory: ArtifactRef
    dataset_snapshot: ArtifactRef
    answerable_instance_ids: tuple[str, ...]
    ambiguity_twin_instance_ids: tuple[str, ...]
    answerable_holdout_instance_ids: tuple[str, ...]

    @field_validator("evidence_commit_sha")
    @classmethod
    def _evidence_commit(cls, value: str):
        return _commit(value, "U3 population evidence commit")

    @field_validator("root_sha256", "manifest_sha256", "bundle_sha256")
    @classmethod
    def _authority_digests(cls, value: str):
        return _digest(value, "U3 population authority digest")

    @model_validator(mode="after")
    def _exact_population(self):
        groups = (
            (self.answerable_instance_ids, 30),
            (self.ambiguity_twin_instance_ids, 7),
            (self.answerable_holdout_instance_ids, 23),
        )
        for values, expected in groups:
            if (
                len(values) != expected
                or values != tuple(sorted(set(values)))
                or any(not re.fullmatch(r"[0-9a-f]{64}", value) for value in values)
            ):
                raise ValueError("authenticated U3r1 population is partial or substituted")
        flattened = tuple(value for values, _ in groups for value in values)
        if len(flattened) != len(set(flattened)):
            raise ValueError("authenticated U3r1 population cohorts overlap")
        return self


class U7DependencyInventory(AuthorityModel):
    schema_version: Literal["phase1-pairwise2-u7-dependencies/v2"]
    implementation_commit_sha: str
    files: tuple[NamedArtifactRef, ...]

    @field_validator("implementation_commit_sha")
    @classmethod
    def _implementation(cls, value: str):
        return _commit(value, "U7 implementation_commit_sha")

    @model_validator(mode="after")
    def _exact_files(self):
        if tuple(item.name for item in self.files) != U7_DEPENDENCY_PATHS:
            raise ValueError("U7 dependency paths are partial, reordered, or substituted")
        return self


class U7ExperimentProfile(AuthorityModel):
    """Small governing envelope around the full executable experiment spec."""

    schema_version: Literal["phase1-pairwise2-u7-experiment-profile/v2"]
    task_id: Literal["lift.pairwise2_118house"] = TASK_ID
    implementation_commit_sha: str
    spec_commit_sha: str
    spec_path: str = Field(min_length=1)
    spec_file_sha256: str
    spec_semantic_sha256: str
    prereg_path: str = Field(min_length=1)
    prereg_commit_sha: str
    prereg_file_sha256: str
    schedule_path: str = Field(min_length=1)
    schedule_file_sha256: str
    apparatus_smoke_prompt_path: str = Field(min_length=1)
    apparatus_smoke_prompt_file_sha256: str
    apparatus_smoke_gold_path: str = Field(min_length=1)
    apparatus_smoke_gold_file_sha256: str
    predecessor_evidence_commit_sha: Literal[U6_EVIDENCE_COMMIT_SHA]
    predecessor_root_sha256: Literal[U6_ROOT_SHA256]
    predecessor_manifest_sha256: Literal[U6_MANIFEST_SHA256]
    predecessor_bundle_sha256: Literal[U6_BUNDLE_SHA256]
    base_model_id: Literal["Qwen/Qwen3.5-4B"]
    blockers: tuple[str, ...]
    successor_sequence: tuple[str, ...]
    qualification_state: Literal["draft"] = "draft"
    execution_mode: Literal[ExecutionMode.QUALIFICATION_ONLY] = ExecutionMode.QUALIFICATION_ONLY
    provider_calls: Literal[0] = 0
    paid_cost_usd: Literal[0.0] = 0.0
    round6_execution_authorized: Literal[False] = False
    analysis_only: Literal[True] = True
    claim_eligible: Literal[False] = False

    @field_validator("implementation_commit_sha", "spec_commit_sha", "prereg_commit_sha")
    @classmethod
    def _commits(cls, value: str):
        return _commit(value, "U7 profile commit identity")

    @field_validator(
        "spec_file_sha256",
        "spec_semantic_sha256",
        "prereg_file_sha256",
        "schedule_file_sha256",
        "apparatus_smoke_prompt_file_sha256",
        "apparatus_smoke_gold_file_sha256",
    )
    @classmethod
    def _hashes(cls, value: str):
        return _digest(value, "U7 profile spec identity")

    @model_validator(mode="after")
    def _fail_closed(self):
        if self.blockers != U7_BLOCKERS:
            raise ValueError("U7 profile must preserve the exact U7 blocker set")
        if self.successor_sequence != U7_SUCCESSOR_SEQUENCE:
            raise ValueError("U7 profile must preserve U8 -> U9 -> claim eligibility ordering")
        return self


class U7MutationOutcome(AuthorityModel):
    name: str = Field(min_length=1)
    rejection_mode: Literal["schema", "cross_artifact"]
    killed: Literal[True] = True


class U7MutationReport(AuthorityModel):
    schema_version: Literal["phase1-pairwise2-u7-contract-mutations/v1"]
    outcomes: tuple[U7MutationOutcome, ...]

    @model_validator(mode="after")
    def _exact_population(self):
        if tuple(item.name for item in self.outcomes) != U7_MUTATION_NAMES:
            raise ValueError("U7 mutation population is partial, reordered, or substituted")
        return self


class U7EvidenceManifest(AuthorityModel):
    schema_version: Literal["phase1-pairwise2-u7-experiment-contract-evidence/v2"]
    task_id: Literal["lift.pairwise2_118house"] = TASK_ID
    implementation_commit_sha: str
    spec_commit_sha: str
    profile_commit_sha: str
    spec_path: str = Field(min_length=1)
    profile_path: str = Field(min_length=1)
    prereg_path: str = Field(min_length=1)
    schedule_path: str = Field(min_length=1)
    apparatus_smoke_prompt_path: str = Field(min_length=1)
    apparatus_smoke_gold_path: str = Field(min_length=1)
    spec: ArtifactRef
    profile: ArtifactRef
    prereg: ArtifactRef
    schedule: ArtifactRef
    apparatus_smoke_prompt: ArtifactRef
    apparatus_smoke_gold: ArtifactRef
    compiled_plan: ArtifactRef
    claim_mapping: ArtifactRef
    mutation_report: ArtifactRef
    dependency_inventory: ArtifactRef
    predecessor: U6PredecessorDescriptor
    u3_population: U3PopulationAuthority
    blockers: tuple[str, ...]
    successor_sequence: tuple[str, ...]
    qualification_state: Literal["draft"] = "draft"
    execution_mode: Literal[ExecutionMode.QUALIFICATION_ONLY] = ExecutionMode.QUALIFICATION_ONLY
    provider_calls: Literal[0] = 0
    paid_cost_usd: Literal[0.0] = 0.0
    round6_execution_authorized: Literal[False] = False
    analysis_only: Literal[True] = True
    claim_eligible: Literal[False] = False

    @field_validator("implementation_commit_sha", "spec_commit_sha", "profile_commit_sha")
    @classmethod
    def _commits(cls, value: str):
        return _commit(value, "U7 commit identity")

    @model_validator(mode="after")
    def _fail_closed(self):
        if self.blockers != U7_BLOCKERS:
            raise ValueError("U7 must preserve the exact U7 blocker set")
        if self.successor_sequence != U7_SUCCESSOR_SEQUENCE:
            raise ValueError("U7 must preserve U8 -> U9 -> claim eligibility ordering")
        if self.predecessor.blockers != U6_BLOCKERS:
            raise ValueError("U7 predecessor lost its exact historical blocker set")
        return self


class U7EvidenceRoot(AuthorityModel):
    schema_version: Literal["phase1-pairwise2-u7-experiment-contract-root/v2"]
    task_id: Literal["lift.pairwise2_118house"] = TASK_ID
    evidence_manifest: ArtifactRef
    predecessor: U6PredecessorDescriptor
    blockers: tuple[str, ...]
    successor_sequence: tuple[str, ...]
    qualification_state: Literal["draft"] = "draft"
    execution_mode: Literal[ExecutionMode.QUALIFICATION_ONLY] = ExecutionMode.QUALIFICATION_ONLY
    round6_execution_authorized: Literal[False] = False
    analysis_only: Literal[True] = True
    claim_eligible: Literal[False] = False

    @model_validator(mode="after")
    def _fail_closed(self):
        if self.blockers != U7_BLOCKERS or self.predecessor.blockers != U6_BLOCKERS:
            raise ValueError("U7 root lost historical or newly discovered blockers")
        if self.successor_sequence != U7_SUCCESSOR_SEQUENCE:
            raise ValueError("U7 root changed the frozen successor sequence")
        return self


@dataclass(frozen=True)
class BuiltU7Evidence:
    root: U7EvidenceRoot
    manifest: U7EvidenceManifest
    manifest_ref: ArtifactRef
    inventory: U7DependencyInventory
    profile: U7ExperimentProfile


def _artifact_digests(value) -> set[str]:
    found: set[str] = set()
    if isinstance(value, dict):
        if set(("uri", "sha256", "size_bytes", "media_type")).issubset(value):
            _digest(value["sha256"], "artifact digest")
            found.add(value["sha256"])
        for child in value.values():
            found.update(_artifact_digests(child))
    elif isinstance(value, list):
        for child in value:
            found.update(_artifact_digests(child))
    return found


def _historical_u6_objects(bundle: bytes) -> dict[str, bytes]:
    objects: dict[str, bytes] = {}
    try:
        with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
            infos = archive.infolist()
            names = [item.filename for item in infos]
            if not infos or len(names) != len(set(names)):
                raise U7ContractError("historical U6 bundle is empty or has duplicate members")
            if names != sorted(names):
                raise U7ContractError("historical U6 bundle member order is noncanonical")
            for info in infos:
                match = re.fullmatch(r"sha256/([0-9a-f]{2})/([0-9a-f]{64})", info.filename)
                if match is None or match.group(1) != match.group(2)[:2]:
                    raise U7ContractError("historical U6 bundle has a malformed member")
                payload = archive.read(info)
                digest = match.group(2)
                if sha256_bytes(payload) != digest:
                    raise U7ContractError("historical U6 bundle member failed its digest")
                objects[digest] = payload
    except zipfile.BadZipFile as exc:
        raise U7ContractError("historical U6 bundle is not a ZIP archive") from exc
    return objects


def verify_historical_u6_predecessor(repo: Path) -> U6PredecessorDescriptor:
    """Authenticate U6 from Git and validate its dependencies against historical Git bytes."""

    repo = repo.resolve()
    root_bytes = git_show(repo, U6_EVIDENCE_COMMIT_SHA, U6_ROOT_PATH)
    bundle_bytes = git_show(repo, U6_EVIDENCE_COMMIT_SHA, U6_BUNDLE_PATH)
    if len(root_bytes) != U6_ROOT_SIZE_BYTES or sha256_bytes(root_bytes) != U6_ROOT_SHA256:
        raise U7ContractError("historical U6 root differs from the adopted identity")
    if len(bundle_bytes) != U6_BUNDLE_SIZE_BYTES or sha256_bytes(bundle_bytes) != U6_BUNDLE_SHA256:
        raise U7ContractError("historical U6 bundle differs from the adopted identity")
    try:
        root = json.loads(root_bytes)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise U7ContractError("historical U6 root is malformed") from exc
    if canonical_document_bytes(root) != root_bytes:
        raise U7ContractError("historical U6 root is noncanonical")
    manifest_ref = root.get("evidence_manifest", {})
    if (
        manifest_ref.get("sha256") != U6_MANIFEST_SHA256
        or manifest_ref.get("size_bytes") != U6_MANIFEST_SIZE_BYTES
        or root.get("blockers") != list(U6_BLOCKERS)
        or root.get("qualification_state") != "draft"
        or root.get("analysis_only") is not True
        or root.get("claim_eligible") is not False
    ):
        raise U7ContractError("historical U6 root semantics or manifest identity differ")

    objects = _historical_u6_objects(bundle_bytes)
    try:
        manifest_bytes = objects[U6_MANIFEST_SHA256]
    except KeyError as exc:
        raise U7ContractError("historical U6 bundle omits its evidence manifest") from exc
    if len(manifest_bytes) != U6_MANIFEST_SIZE_BYTES:
        raise U7ContractError("historical U6 manifest size differs")
    try:
        manifest = json.loads(manifest_bytes)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise U7ContractError("historical U6 manifest is malformed") from exc
    if canonical_document_bytes(manifest) != manifest_bytes:
        raise U7ContractError("historical U6 manifest is noncanonical")
    if (
        manifest.get("implementation_commit_sha") != U6_IMPLEMENTATION_COMMIT_SHA
        or manifest.get("blockers") != list(U6_BLOCKERS)
        or manifest.get("qualification_state") != "draft"
        or manifest.get("analysis_only") is not True
        or manifest.get("claim_eligible") is not False
    ):
        raise U7ContractError("historical U6 manifest semantics differ")

    inventory_ref = manifest.get("dependency_inventory", {})
    try:
        inventory = json.loads(objects[inventory_ref["sha256"]])
    except (KeyError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise U7ContractError("historical U6 dependency inventory is missing or malformed") from exc
    if canonical_document_bytes(inventory) != objects[inventory_ref["sha256"]]:
        raise U7ContractError("historical U6 dependency inventory is noncanonical")
    if inventory.get("implementation_commit_sha") != U6_IMPLEMENTATION_COMMIT_SHA:
        raise U7ContractError("historical U6 dependency implementation identity differs")
    files = inventory.get("files")
    if (
        not isinstance(files, list)
        or tuple(item.get("name") for item in files) != U6_DEPENDENCY_PATHS
    ):
        raise U7ContractError("historical U6 dependency population is partial or substituted")
    for item in files:
        ref = item.get("artifact", {})
        try:
            adopted = objects[ref["sha256"]]
        except KeyError as exc:
            raise U7ContractError(
                f"historical U6 dependency {item.get('name')} is missing"
            ) from exc
        if adopted != git_show(repo, U6_IMPLEMENTATION_COMMIT_SHA, item["name"]):
            raise U7ContractError(f"historical U6 dependency {item['name']} is substituted")

    expected = _artifact_digests(root) | _artifact_digests(manifest) | _artifact_digests(inventory)
    if set(objects) != expected:
        raise U7ContractError("historical U6 bundle member set is not exact")
    verify_ancestor(repo, U6_IMPLEMENTATION_COMMIT_SHA, U6_EVIDENCE_COMMIT_SHA)
    return U6PredecessorDescriptor(
        schema_version="phase1-pairwise2-u6-predecessor/v1",
        evidence_commit_sha=U6_EVIDENCE_COMMIT_SHA,
        implementation_commit_sha=U6_IMPLEMENTATION_COMMIT_SHA,
        root_path=U6_ROOT_PATH,
        root_sha256=U6_ROOT_SHA256,
        root_size_bytes=U6_ROOT_SIZE_BYTES,
        manifest_sha256=U6_MANIFEST_SHA256,
        manifest_size_bytes=U6_MANIFEST_SIZE_BYTES,
        bundle_path=U6_BUNDLE_PATH,
        bundle_sha256=U6_BUNDLE_SHA256,
        bundle_size_bytes=U6_BUNDLE_SIZE_BYTES,
        blockers=U6_BLOCKERS,
    )


def _canonical_historical_document(payload: bytes, label: str) -> dict:
    try:
        document = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise U7ContractError(f"historical {label} is malformed") from exc
    if not isinstance(document, dict) or canonical_document_bytes(document) != payload:
        raise U7ContractError(f"historical {label} is noncanonical")
    return document


def _historical_ref(document: dict, field: str, expected_sha256: str) -> dict:
    ref = document.get(field)
    if not isinstance(ref, dict) or ref.get("sha256") != expected_sha256:
        raise U7ContractError(f"historical {field} identity is substituted")
    return ref


def _authenticate_nested_evidence(
    *,
    repo: Path,
    parent_objects: dict[str, bytes],
    parent_manifest: dict,
    prefix: str,
    evidence_commit_sha: str,
    root_path: str,
    root_sha256: str,
    bundle_path: str,
    bundle_sha256: str,
    manifest_sha256: str,
) -> tuple[dict, dict[str, bytes]]:
    if (
        parent_manifest.get(f"{prefix}_evidence_commit_sha") != evidence_commit_sha
        or parent_manifest.get(f"{prefix}_root_sha256") != root_sha256
        or parent_manifest.get(f"{prefix}_bundle_sha256") != bundle_sha256
        or parent_manifest.get(f"{prefix}_manifest_sha256") != manifest_sha256
    ):
        raise U7ContractError(f"historical {prefix.upper()} scalar lineage is substituted")
    root_ref = _historical_ref(parent_manifest, f"{prefix}_root", root_sha256)
    bundle_ref = _historical_ref(parent_manifest, f"{prefix}_bundle", bundle_sha256)
    try:
        root_payload = parent_objects[root_ref["sha256"]]
        bundle_payload = parent_objects[bundle_ref["sha256"]]
    except KeyError as exc:
        raise U7ContractError(f"historical {prefix.upper()} evidence is missing") from exc
    if root_payload != git_show(repo, evidence_commit_sha, root_path) or bundle_payload != git_show(
        repo, evidence_commit_sha, bundle_path
    ):
        raise U7ContractError(
            f"historical {prefix.upper()} evidence differs from its adopted commit"
        )
    root = _canonical_historical_document(root_payload, f"{prefix.upper()} root")
    if _historical_ref(root, "evidence_manifest", manifest_sha256).get("sha256") != manifest_sha256:
        raise U7ContractError(f"historical {prefix.upper()} root manifest differs")
    objects = _historical_u6_objects(bundle_payload)
    try:
        manifest_payload = objects[manifest_sha256]
    except KeyError as exc:
        raise U7ContractError(
            f"historical {prefix.upper()} bundle omits its evidence manifest"
        ) from exc
    return _canonical_historical_document(
        manifest_payload, f"{prefix.upper()} evidence manifest"
    ), objects


def _artifact_from_historical_manifest(manifest: dict, field: str) -> ArtifactRef:
    try:
        return ArtifactRef.model_validate(manifest[field])
    except (KeyError, ValueError) as exc:
        raise U7ContractError(f"historical U3r1 {field} authority is missing") from exc


def _u3_population_from_chain(
    *,
    evidence_commit_sha: str,
    root_sha256: str,
    manifest_sha256: str,
    bundle_sha256: str,
    manifest: dict,
    objects: dict[str, bytes],
) -> U3PopulationAuthority:
    instance_inventory = _artifact_from_historical_manifest(manifest, "candidate_ledger")
    prompt_inventory = _artifact_from_historical_manifest(manifest, "regenerated_items")
    dataset_snapshot = _artifact_from_historical_manifest(manifest, "source_snapshot")
    try:
        ledger_payload = objects[instance_inventory.sha256]
        prompt_payload = objects[prompt_inventory.sha256]
    except KeyError as exc:
        raise U7ContractError("historical U3r1 population artifacts are missing") from exc
    ledger = _canonical_historical_document(ledger_payload, "U3r1 candidate ledger")
    try:
        prompts = json.loads(prompt_payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise U7ContractError("historical U3r1 prompt inventory is malformed") from exc
    if canonical_document_bytes(prompts) != prompt_payload or not isinstance(prompts, list):
        raise U7ContractError("historical U3r1 prompt inventory is noncanonical")
    candidates = ledger.get("candidates")
    if not isinstance(candidates, list):
        raise U7ContractError("historical U3r1 candidate population is missing")
    answerable = sorted(
        item["candidate_id"]
        for item in candidates
        if item.get("construction_class") == "answerable_pair"
        and item.get("disposition") == "accepted"
        and item.get("selected") is True
        and item.get("valid") is True
    )
    ambiguity = sorted(
        item["candidate_id"]
        for item in candidates
        if item.get("construction_class") == "ambiguity_twin"
        and item.get("disposition") == "accepted"
        and item.get("selected") is True
        and item.get("valid") is True
    )
    heldout_candidates = sorted(
        (
            (item.get("rank"), item.get("candidate_id"))
            for item in candidates
            if item.get("construction_class") == "answerable_pair"
            and item.get("disposition") == "not_selected"
            and item.get("selected") is False
            and item.get("valid") is True
        ),
        key=lambda item: item[0],
    )
    heldout = sorted(candidate_id for _, candidate_id in heldout_candidates[:23])
    prompt_ids = sorted(item.get("candidate_id") for item in prompts if isinstance(item, dict))
    if (
        len(prompts) != 37
        or prompt_ids != sorted((*answerable, *ambiguity))
        or ledger.get("source_snapshot_sha256") != dataset_snapshot.sha256
    ):
        raise U7ContractError("historical U3r1 prompt/source population is substituted")
    return U3PopulationAuthority(
        schema_version="phase1-pairwise2-u3-population-authority/v1",
        evidence_commit_sha=evidence_commit_sha,
        root_sha256=root_sha256,
        manifest_sha256=manifest_sha256,
        bundle_sha256=bundle_sha256,
        instance_inventory=instance_inventory,
        prompt_inventory=prompt_inventory,
        dataset_snapshot=dataset_snapshot,
        answerable_instance_ids=tuple(answerable),
        ambiguity_twin_instance_ids=tuple(ambiguity),
        answerable_holdout_instance_ids=tuple(heldout),
    )


def verify_historical_u6_lineage(
    repo: Path,
) -> tuple[U6PredecessorDescriptor, U3PopulationAuthority]:
    """Authenticate the adopted U6 -> U5 -> U4 -> U3 chain and recover U3 population."""

    from .u4_successor import U3_BUNDLE_PATH, U3_ROOT_PATH
    from .u5_successor import (
        U4_BUNDLE_PATH,
        U4_BUNDLE_SHA256,
        U4_EVIDENCE_COMMIT_SHA,
        U4_MANIFEST_SHA256,
        U4_ROOT_PATH,
        U4_ROOT_SHA256,
    )
    from .u6_successor import (
        U5_BUNDLE_PATH,
        U5_BUNDLE_SHA256,
        U5_EVIDENCE_COMMIT_SHA,
        U5_MANIFEST_SHA256,
        U5_ROOT_PATH,
        U5_ROOT_SHA256,
    )
    from .verify_u3_successor_runtime import (
        U3_BUNDLE_SHA256,
        U3_EVIDENCE_COMMIT_SHA,
        U3_ROOT_SHA256,
    )

    repo = repo.resolve()
    predecessor = verify_historical_u6_predecessor(repo)
    u6_objects = _historical_u6_objects(git_show(repo, U6_EVIDENCE_COMMIT_SHA, U6_BUNDLE_PATH))
    u6_manifest = _canonical_historical_document(
        u6_objects[U6_MANIFEST_SHA256], "U6 evidence manifest"
    )
    u5_manifest, u5_objects = _authenticate_nested_evidence(
        repo=repo,
        parent_objects=u6_objects,
        parent_manifest=u6_manifest,
        prefix="u5",
        evidence_commit_sha=U5_EVIDENCE_COMMIT_SHA,
        root_path=U5_ROOT_PATH,
        root_sha256=U5_ROOT_SHA256,
        bundle_path=U5_BUNDLE_PATH,
        bundle_sha256=U5_BUNDLE_SHA256,
        manifest_sha256=U5_MANIFEST_SHA256,
    )
    u4_manifest, u4_objects = _authenticate_nested_evidence(
        repo=repo,
        parent_objects=u5_objects,
        parent_manifest=u5_manifest,
        prefix="u4",
        evidence_commit_sha=U4_EVIDENCE_COMMIT_SHA,
        root_path=U4_ROOT_PATH,
        root_sha256=U4_ROOT_SHA256,
        bundle_path=U4_BUNDLE_PATH,
        bundle_sha256=U4_BUNDLE_SHA256,
        manifest_sha256=U4_MANIFEST_SHA256,
    )
    u3_manifest_sha256 = u4_manifest.get("u3_manifest_sha256")
    if not isinstance(u3_manifest_sha256, str):
        raise U7ContractError("historical U4 manifest omits its U3 manifest identity")
    u3_manifest, u3_objects = _authenticate_nested_evidence(
        repo=repo,
        parent_objects=u4_objects,
        parent_manifest=u4_manifest,
        prefix="u3",
        evidence_commit_sha=U3_EVIDENCE_COMMIT_SHA,
        root_path=U3_ROOT_PATH,
        root_sha256=U3_ROOT_SHA256,
        bundle_path=U3_BUNDLE_PATH,
        bundle_sha256=U3_BUNDLE_SHA256,
        manifest_sha256=u3_manifest_sha256,
    )
    verify_ancestor(repo, U3_EVIDENCE_COMMIT_SHA, U4_EVIDENCE_COMMIT_SHA)
    verify_ancestor(repo, U4_EVIDENCE_COMMIT_SHA, U5_EVIDENCE_COMMIT_SHA)
    verify_ancestor(repo, U5_EVIDENCE_COMMIT_SHA, U6_EVIDENCE_COMMIT_SHA)
    return predecessor, _u3_population_from_chain(
        evidence_commit_sha=U3_EVIDENCE_COMMIT_SHA,
        root_sha256=U3_ROOT_SHA256,
        manifest_sha256=u3_manifest_sha256,
        bundle_sha256=U3_BUNDLE_SHA256,
        manifest=u3_manifest,
        objects=u3_objects,
    )


def require_u3_population_lineage(spec, authority: U3PopulationAuthority) -> None:
    """Fail closed unless a Round-6 spec is exactly the authenticated U3r1 population."""

    population = spec.population
    pins = (
        (population.instance_inventory, authority.instance_inventory),
        (population.prompt_inventory, authority.prompt_inventory),
        (population.dataset_snapshot, authority.dataset_snapshot),
    )
    if (
        any(
            (pin.path, pin.sha256, pin.size_bytes)
            != (artifact.uri, artifact.sha256, artifact.size_bytes)
            for pin, artifact in pins
        )
        or population.answerable_instance_ids != authority.answerable_instance_ids
        or population.ambiguity_twin_instance_ids != authority.ambiguity_twin_instance_ids
        or population.answerable_holdout_instance_ids != authority.answerable_holdout_instance_ids
        or spec.stages.apparatus_smoke_instance_id not in authority.answerable_holdout_instance_ids
    ):
        raise U7ContractError("Round-6 spec differs from authenticated U3r1 population lineage")


def build_u7_dependency_inventory(
    repo: Path, store: LocalAuthorityStore, implementation_commit_sha: str
) -> U7DependencyInventory:
    _commit(implementation_commit_sha, "U7 implementation commit")
    files = []
    for relative in U7_DEPENDENCY_PATHS:
        committed = git_show(repo, implementation_commit_sha, relative)
        _verify_clean_u7_dependency(repo, relative)
        media_type = (
            "text/x-python"
            if relative.endswith(".py")
            else "application/toml"
            if relative.endswith(".toml") or relative == "uv.lock"
            else "text/plain"
        )
        files.append(
            NamedArtifactRef(
                name=relative,
                artifact=store.put_bytes(committed, media_type=media_type),
            )
        )
    return U7DependencyInventory(
        schema_version="phase1-pairwise2-u7-dependencies/v2",
        implementation_commit_sha=implementation_commit_sha,
        files=tuple(files),
    )


def verify_u7_dependencies(
    repo: Path, store: LocalAuthorityStore, inventory: U7DependencyInventory
) -> None:
    for item in inventory.files:
        adopted = store.get_bytes(item.artifact)
        committed = git_show(repo, inventory.implementation_commit_sha, item.name)
        if adopted != committed:
            raise U7ContractError(f"U7 dependency {item.name} is substituted")
        _verify_clean_u7_dependency(repo, item.name)


def _verify_clean_u7_dependency(repo: Path, relative: str) -> None:
    try:
        (repo / relative).stat()
        for cached in (False, True):
            command = ["git", "diff"]
            if cached:
                command.append("--cached")
            command.extend(("--quiet", "--", relative))
            subprocess.run(command, cwd=repo, check=True, capture_output=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        raise U7ContractError(
            f"U7 runtime dependency {relative} differs from implementation commit"
        ) from exc


def verify_u7_commit_order(
    repo: Path,
    implementation_commit_sha: str,
    spec_commit_sha: str,
    prereg_commit_sha: str,
    profile_commit_sha: str,
    evidence_commit_sha: str,
) -> None:
    verify_u7_precommit_order(
        repo,
        implementation_commit_sha,
        spec_commit_sha,
        prereg_commit_sha,
        profile_commit_sha,
    )
    _commit(evidence_commit_sha, "U7 commit")
    _resolve_exact_commit(repo, evidence_commit_sha)
    _verify_strict_ancestor(repo, profile_commit_sha, evidence_commit_sha)


def verify_u7_precommit_order(
    repo: Path,
    implementation_commit_sha: str,
    spec_commit_sha: str,
    prereg_commit_sha: str,
    profile_commit_sha: str,
) -> None:
    """Validate every frozen boundary available before evidence bytes are committed."""

    commits = (
        U6_EVIDENCE_COMMIT_SHA,
        implementation_commit_sha,
        spec_commit_sha,
        prereg_commit_sha,
        profile_commit_sha,
    )
    for value in commits:
        _commit(value, "U7 commit")
        _resolve_exact_commit(repo, value)
    _verify_strict_ancestor(repo, U6_EVIDENCE_COMMIT_SHA, implementation_commit_sha)
    _verify_strict_ancestor(repo, implementation_commit_sha, spec_commit_sha)
    # Spec and preregistration are intentionally allowed to share the same freeze commit.
    verify_ancestor(repo, spec_commit_sha, prereg_commit_sha)
    _verify_strict_ancestor(repo, prereg_commit_sha, profile_commit_sha)


def require_u7_compiled_plan_authority(compiled_plan) -> None:
    """Reject a compiled artifact that relaxes the frozen U7 fail-closed state."""

    if (
        tuple(compiled_plan.blockers) != tuple(sorted(U7_BLOCKERS))
        or compiled_plan.runnable
        or compiled_plan.claim_eligible
    ):
        raise U7ContractError("U7 compiled plan authority differs from the frozen contract")


def require_u7_profile_spec_identity(profile: U7ExperimentProfile, spec_bytes: bytes) -> None:
    """Reject a profile whose byte identity no longer names the supplied spec."""

    if profile.spec_file_sha256 != sha256_bytes(spec_bytes):
        raise U7ContractError("U7 profile spec identity differs from the frozen spec bytes")


def _stored_document(store: LocalAuthorityStore, model: AuthorityModel) -> ArtifactRef:
    return store.put_bytes(canonical_document_bytes(model))


def build_u7_mutation_report(
    *,
    predecessor: U6PredecessorDescriptor,
    profile: U7ExperimentProfile,
    inventory: U7DependencyInventory,
    compiled_plan: AuthorityModel,
    spec_bytes: bytes,
) -> U7MutationReport:
    """Execute the semantic mutation checks recorded in the U7 closure."""

    def schema_reject(model_type, payload, label):
        try:
            model_type.model_validate(payload)
        except ValueError:
            return U7MutationOutcome(name=label, rejection_mode="schema")
        raise U7ContractError(f"U7 mutation survived: {label}")

    outcomes = []
    require_u7_compiled_plan_authority(compiled_plan)
    require_u7_profile_spec_identity(profile, spec_bytes)
    outcomes.append(
        schema_reject(
            U7ExperimentProfile,
            {**profile.model_dump(mode="python"), "claim_eligible": True},
            "claim_eligibility_flip",
        )
    )
    mutated_compiled_plan = compiled_plan.model_copy(
        update={"blockers": tuple(sorted(U7_BLOCKERS))[1:]}
    )
    try:
        require_u7_compiled_plan_authority(mutated_compiled_plan)
    except U7ContractError:
        outcomes.append(
            U7MutationOutcome(
                name="compiled_plan_blocker_deletion", rejection_mode="cross_artifact"
            )
        )
    else:
        raise U7ContractError("U7 mutation survived: compiled_plan_blocker_deletion")
    outcomes.append(
        schema_reject(
            U7DependencyInventory,
            {
                **inventory.model_dump(mode="python"),
                "files": inventory.files[:-1],
            },
            "dependency_omission",
        )
    )
    outcomes.append(
        schema_reject(
            U7ExperimentProfile,
            {**profile.model_dump(mode="python"), "blockers": U7_BLOCKERS[:1]},
            "inherited_blocker_deletion",
        )
    )
    outcomes.append(
        schema_reject(
            U6PredecessorDescriptor,
            {**predecessor.model_dump(mode="python"), "root_sha256": "0" * 64},
            "predecessor_root_substitution",
        )
    )
    mutated_profile = profile.model_copy(update={"spec_file_sha256": "0" * 64})
    try:
        require_u7_profile_spec_identity(mutated_profile, spec_bytes)
    except U7ContractError:
        outcomes.append(
            U7MutationOutcome(
                name="profile_spec_identity_substitution", rejection_mode="cross_artifact"
            )
        )
    else:
        raise U7ContractError("U7 mutation survived: profile_spec_identity_substitution")
    outcomes.append(
        schema_reject(
            U7ExperimentProfile,
            {**profile.model_dump(mode="python"), "provider_calls": 1},
            "provider_call_authorization",
        )
    )
    outcomes.append(
        schema_reject(
            U7ExperimentProfile,
            {
                **profile.model_dump(mode="python"),
                "round6_execution_authorized": True,
            },
            "round6_execution_authorization",
        )
    )
    outcomes.append(
        schema_reject(
            U7ExperimentProfile,
            {
                **profile.model_dump(mode="python"),
                "successor_sequence": tuple(reversed(U7_SUCCESSOR_SEQUENCE)),
            },
            "successor_sequence_reorder",
        )
    )
    return U7MutationReport(
        schema_version="phase1-pairwise2-u7-contract-mutations/v1",
        outcomes=tuple(outcomes),
    )


def build_u7_evidence(
    *,
    repo: Path,
    store: LocalAuthorityStore,
    implementation_commit_sha: str,
    spec_path: str,
    spec_commit_sha: str,
    profile_path: str,
    profile_commit_sha: str,
    evidence_commit_sha: str | None,
) -> BuiltU7Evidence:
    repo = repo.resolve()
    predecessor, u3_population = verify_historical_u6_lineage(repo)
    spec_bytes = git_show(repo, spec_commit_sha, spec_path)
    profile_bytes = git_show(repo, profile_commit_sha, profile_path)
    current_spec = (repo / spec_path).read_bytes()
    current_profile = (repo / profile_path).read_bytes()
    if current_spec != spec_bytes:
        raise U7ContractError("U7 spec differs from its governing commit")
    if current_profile != profile_bytes:
        raise U7ContractError("U7 profile differs from its governing commit")
    # A committed byte blob is not enough: parse both governing documents through their
    # strict schemas and require their canonical representation.
    from .experiment_spec import (
        BASE_MODEL_ID,
        Round6ExperimentSpec,
        authenticate_experiment_authority,
        compile_round6_plan,
    )

    spec = Round6ExperimentSpec.model_validate_json(spec_bytes)
    if spec_bytes != canonical_document_bytes(spec):
        raise U7ContractError("U7 experiment spec is not canonical")
    require_u3_population_lineage(spec, u3_population)
    profile = U7ExperimentProfile.model_validate_json(profile_bytes)
    if profile_bytes != canonical_document_bytes(profile):
        raise U7ContractError("U7 experiment profile is not canonical")
    if evidence_commit_sha is None:
        verify_u7_precommit_order(
            repo,
            implementation_commit_sha,
            spec_commit_sha,
            profile.prereg_commit_sha,
            profile_commit_sha,
        )
    else:
        verify_u7_commit_order(
            repo,
            implementation_commit_sha,
            spec_commit_sha,
            profile.prereg_commit_sha,
            profile_commit_sha,
            evidence_commit_sha,
        )
    authenticated_spec, authenticated_spec_bytes, schedule_bytes, authority = (
        authenticate_experiment_authority(
            repo,
            governing_spec_commit_sha=spec_commit_sha,
            governing_spec_path=spec_path,
        )
    )
    prereg_bytes = git_show(repo, profile.prereg_commit_sha, profile.prereg_path)
    smoke_prompt_pin = spec.stages.apparatus_smoke_prompt_authority
    smoke_gold_pin = spec.stages.apparatus_smoke_gold_authority
    smoke_prompt_bytes = git_show(repo, spec_commit_sha, smoke_prompt_pin.path)
    smoke_gold_bytes = git_show(repo, spec_commit_sha, smoke_gold_pin.path)
    current_prereg = (repo / profile.prereg_path).read_bytes()
    if current_prereg != prereg_bytes:
        raise U7ContractError("U7 preregistration differs from its governing commit")
    if (repo / smoke_prompt_pin.path).read_bytes() != smoke_prompt_bytes:
        raise U7ContractError("U7 apparatus-smoke prompt differs from its governing commit")
    if (repo / smoke_gold_pin.path).read_bytes() != smoke_gold_bytes:
        raise U7ContractError("U7 apparatus-smoke gold differs from its governing commit")
    if authenticated_spec != spec or authenticated_spec_bytes != spec_bytes:
        raise U7ContractError("U7 authenticated spec differs from the evidence spec")
    if (
        profile.implementation_commit_sha != implementation_commit_sha
        or profile.spec_commit_sha != spec_commit_sha
        or profile.spec_path != spec_path
        or profile.spec_file_sha256 != sha256_bytes(spec_bytes)
        or profile.spec_semantic_sha256 != spec.digest()
        or profile.prereg_file_sha256 != sha256_bytes(prereg_bytes)
        or profile.schedule_path != spec.randomization.schedule.path
        or profile.schedule_file_sha256 != sha256_bytes(schedule_bytes)
        or len(smoke_prompt_bytes) != smoke_prompt_pin.size_bytes
        or sha256_bytes(smoke_prompt_bytes) != smoke_prompt_pin.sha256
        or profile.apparatus_smoke_prompt_path != smoke_prompt_pin.path
        or profile.apparatus_smoke_prompt_file_sha256 != smoke_prompt_pin.sha256
        or len(smoke_gold_bytes) != smoke_gold_pin.size_bytes
        or sha256_bytes(smoke_gold_bytes) != smoke_gold_pin.sha256
        or profile.apparatus_smoke_gold_path != smoke_gold_pin.path
        or profile.apparatus_smoke_gold_file_sha256 != smoke_gold_pin.sha256
        or profile.blockers != U7_BLOCKERS
        or predecessor.blockers != U6_BLOCKERS
    ):
        raise U7ContractError("U7 profile differs from its spec, implementation, or predecessor")
    compiled_plan = compile_round6_plan(
        spec,
        schedule_payload=schedule_bytes,
        authority=authority,
        base_model_id=BASE_MODEL_ID,
        adapter_binding=None,
    )
    if compiled_plan.runnable or compiled_plan.claim_eligible:
        raise U7ContractError("U7 compiler produced a runnable or claim-eligible plan")
    if compiled_plan.blockers != tuple(sorted(U7_BLOCKERS)):
        raise U7ContractError("U7 compiler failed to preserve the exact U8/U9 blockers")

    inventory = build_u7_dependency_inventory(repo, store, implementation_commit_sha)
    mutation_report = build_u7_mutation_report(
        predecessor=predecessor,
        profile=profile,
        inventory=inventory,
        compiled_plan=compiled_plan,
        spec_bytes=spec_bytes,
    )
    manifest = U7EvidenceManifest(
        schema_version="phase1-pairwise2-u7-experiment-contract-evidence/v2",
        implementation_commit_sha=implementation_commit_sha,
        spec_commit_sha=spec_commit_sha,
        profile_commit_sha=profile_commit_sha,
        spec_path=spec_path,
        profile_path=profile_path,
        prereg_path=profile.prereg_path,
        schedule_path=spec.randomization.schedule.path,
        apparatus_smoke_prompt_path=smoke_prompt_pin.path,
        apparatus_smoke_gold_path=smoke_gold_pin.path,
        spec=store.put_bytes(spec_bytes),
        profile=store.put_bytes(profile_bytes),
        prereg=store.put_bytes(prereg_bytes),
        schedule=store.put_bytes(schedule_bytes),
        apparatus_smoke_prompt=store.put_bytes(smoke_prompt_bytes, media_type="text/plain"),
        apparatus_smoke_gold=store.put_bytes(smoke_gold_bytes),
        compiled_plan=_stored_document(store, compiled_plan),
        claim_mapping=_stored_document(store, spec.claim_license),
        mutation_report=_stored_document(store, mutation_report),
        dependency_inventory=_stored_document(store, inventory),
        predecessor=predecessor,
        u3_population=u3_population,
        blockers=U7_BLOCKERS,
        successor_sequence=U7_SUCCESSOR_SEQUENCE,
    )
    manifest_ref = _stored_document(store, manifest)
    root = U7EvidenceRoot(
        schema_version="phase1-pairwise2-u7-experiment-contract-root/v2",
        evidence_manifest=manifest_ref,
        predecessor=predecessor,
        blockers=U7_BLOCKERS,
        successor_sequence=U7_SUCCESSOR_SEQUENCE,
    )
    return BuiltU7Evidence(
        root=root,
        manifest=manifest,
        manifest_ref=manifest_ref,
        inventory=inventory,
        profile=profile,
    )


__all__ = [
    "BuiltU7Evidence",
    "U3PopulationAuthority",
    "U6PredecessorDescriptor",
    "U6_BLOCKERS",
    "U7_BLOCKERS",
    "U7_DEPENDENCY_PATHS",
    "U7_SUCCESSOR_SEQUENCE",
    "U7ContractError",
    "U7DependencyInventory",
    "U7EvidenceManifest",
    "U7EvidenceRoot",
    "U7ExperimentProfile",
    "U7MutationReport",
    "NamedArtifactRef",
    "build_u7_mutation_report",
    "canonical_document_bytes",
    "build_u7_dependency_inventory",
    "build_u7_evidence",
    "require_u3_population_lineage",
    "require_u7_compiled_plan_authority",
    "require_u7_profile_spec_identity",
    "verify_historical_u6_lineage",
    "verify_historical_u6_predecessor",
    "verify_u7_commit_order",
    "verify_u7_precommit_order",
    "verify_u7_dependencies",
]
