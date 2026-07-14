"""Append-only U6r1 replay and exact-population qualification evidence.

U6r1 consumes the adopted U5r1 portable closure, exercises the production replay and
population-health paths without provider calls, and preserves every inherited blocker.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import field_validator, model_validator

from .build_u6 import _build_canary, _compact_artifact, _mutation_report, _pretty_artifact
from .canonical import sha256_bytes
from .coverage import _registry_from_verified_u5
from .health import QualificationHealthArtifact
from .models import ArtifactRef, AuthorityModel, ExecutionMode
from .replay import ReplayResult
from .source_snapshot import NamedArtifactRef, canonical_document_bytes
from .store import LocalAuthorityStore
from .u6_evidence import U6MutationReport
from .verify_u5_successor import restore_portable_bundle as restore_u5_bundle
from .verify_u5_successor import verify_u5_successor_evidence_root

TASK_ID = "lift.pairwise2_118house"
PROFILE_PATH = "lab/qualification/specs/phase1_pairwise2_u6r1_profile.json"
SUCCESSOR_ROOT_PATH = "lab/qualification/registry/phase1_pairwise2_u6r1_draft.json"
SUCCESSOR_BUNDLE_PATH = "lab/qualification/portable/phase1_pairwise2_u6r1_draft.zip"
U5_ROOT_PATH = "lab/qualification/registry/phase1_pairwise2_u5r1_draft.json"
U5_BUNDLE_PATH = "lab/qualification/portable/phase1_pairwise2_u5r1_draft.zip"

U5_EVIDENCE_COMMIT_SHA = "3bb6a318dffdf243f753fcd9d35eb6f74dc5e399"
U5_ROOT_SHA256 = "95d7cf7e455826cb134aebf538b390d0794247d3621423f3446c520478dcfa22"
U5_BUNDLE_SHA256 = "94f2f0891cd08ed90e3826ff33534090cb356e619d57c473a2b39830dc10cd8d"
U5_MANIFEST_SHA256 = "e41128d012333d09cfe6049f9978ed5185bb7b4f917400d90cfdba2558dcedd9"

U6_BLOCKERS = (
    "external_adapter_lineage_completeness_unverified",
    "independent_reviewer_approvals_missing",
)
U6_SUCCESSOR_SEQUENCE = (
    "complete_u7",
    "complete_u8",
    "complete_u9",
    "only_then_round6_claim_eligible_evaluation",
)
U6_SUCCESSOR_DEPENDENCY_PATHS = tuple(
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


class U6SuccessorError(ValueError):
    """Raised when U6r1 authority is incomplete or substituted."""


def _commit_sha(value: str, label: str) -> str:
    if len(value) != 40 or any(char not in "0123456789abcdef" for char in value):
        raise ValueError(f"{label} must be an exact lowercase Git commit SHA")
    return value


def _sha256(value: str, label: str) -> str:
    if len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
        raise ValueError(f"{label} must be an exact lowercase SHA-256")
    return value


class U6SuccessorProfile(AuthorityModel):
    schema_version: Literal["phase1-pairwise2-u6-successor-profile/v1"]
    task_id: Literal["lift.pairwise2_118house"]
    implementation_commit_sha: str
    u5_evidence_commit_sha: Literal[U5_EVIDENCE_COMMIT_SHA]
    u5_root_path: Literal["lab/qualification/registry/phase1_pairwise2_u5r1_draft.json"]
    u5_bundle_path: Literal["lab/qualification/portable/phase1_pairwise2_u5r1_draft.zip"]
    u5_root_sha256: Literal[U5_ROOT_SHA256]
    u5_bundle_sha256: Literal[U5_BUNDLE_SHA256]
    u5_manifest_sha256: Literal[U5_MANIFEST_SHA256]
    canary_population: Literal[1]
    hard_breach_mutations: Literal[20]
    retained_blockers: tuple[str, ...]
    successor_sequence: tuple[str, ...]
    execution_mode: Literal["qualification_only"]
    canary_runtime_mode: Literal["production"]
    provider_calls: Literal[0]
    paid_cost_usd: Literal[0.0]
    analysis_only: Literal[True]
    claim_eligible: Literal[False]

    @field_validator("implementation_commit_sha", "u5_evidence_commit_sha")
    @classmethod
    def _commits(cls, value: str):
        return _commit_sha(value, "U6 successor commit identity")

    @field_validator("u5_root_sha256", "u5_bundle_sha256", "u5_manifest_sha256")
    @classmethod
    def _digests(cls, value: str):
        return _sha256(value, "U6 successor predecessor identity")

    @model_validator(mode="after")
    def _scope(self):
        if self.retained_blockers != U6_BLOCKERS:
            raise ValueError("U6 successor must preserve the exact U5 blocker set")
        if self.successor_sequence != U6_SUCCESSOR_SEQUENCE:
            raise ValueError(
                "U6 successor sequence must remain U7 -> U8 -> U9 -> claim eligibility"
            )
        return self


class U6SuccessorDependencyInventory(AuthorityModel):
    schema_version: Literal["phase1-pairwise2-u6-successor-dependencies/v1"]
    implementation_commit_sha: str
    files: tuple[NamedArtifactRef, ...]

    @field_validator("implementation_commit_sha")
    @classmethod
    def _implementation(cls, value: str):
        return _commit_sha(value, "implementation_commit_sha")

    @model_validator(mode="after")
    def _exact(self):
        if tuple(item.name for item in self.files) != U6_SUCCESSOR_DEPENDENCY_PATHS:
            raise ValueError("U6 successor dependency paths are partial or substituted")
        return self


class U6SuccessorCanaryReport(AuthorityModel):
    schema_version: Literal["phase1-pairwise2-u6-successor-canary/v1"]
    source_authority: Literal["u5_successor_portable_closure"]
    provider_calls: Literal[0]
    paid_cost_usd: Literal[0.0]
    expected_rows: Literal[1]
    observed_rows: Literal[1]
    replay: ReplayResult
    health: QualificationHealthArtifact

    @model_validator(mode="after")
    def _healthy(self):
        if not self.replay.healthy or not self.health.healthy or self.health.diagnostic_only:
            raise ValueError("U6 successor canary failed replay or exact-population health")
        if self.health.expected_rows != 1 or self.health.observed_rows != 1:
            raise ValueError("U6 successor canary did not audit exactly one expected row")
        return self


class U6SuccessorBlockerRoute(AuthorityModel):
    blocker: str
    owner: Literal["u8", "u9"]
    action: str


class U6SuccessorEvidenceManifest(AuthorityModel):
    schema_version: Literal["phase1-pairwise2-u6-successor-evidence/v1"]
    task_id: Literal["lift.pairwise2_118house"]
    profile_commit_sha: str
    implementation_commit_sha: str
    profile: ArtifactRef
    dependency_inventory: ArtifactRef
    u5_evidence_commit_sha: Literal[U5_EVIDENCE_COMMIT_SHA]
    u5_root_sha256: Literal[U5_ROOT_SHA256]
    u5_bundle_sha256: Literal[U5_BUNDLE_SHA256]
    u5_manifest_sha256: Literal[U5_MANIFEST_SHA256]
    u5_root: ArtifactRef
    u5_bundle: ArtifactRef
    canary_row: ArtifactRef
    message_stream_sidecar: ArtifactRef
    expected_population: ArtifactRef
    first_row_event: ArtifactRef
    run_manifest: ArtifactRef
    training_exposure_inventory: ArtifactRef
    canary_report: ArtifactRef
    mutation_report: ArtifactRef
    blockers: tuple[str, ...]
    blocker_routes: tuple[U6SuccessorBlockerRoute, ...]
    successor_sequence: tuple[str, ...]
    qualification_state: Literal["draft"]
    execution_mode: ExecutionMode = ExecutionMode.QUALIFICATION_ONLY
    analysis_only: Literal[True] = True
    claim_eligible: Literal[False] = False

    @field_validator("profile_commit_sha", "implementation_commit_sha", "u5_evidence_commit_sha")
    @classmethod
    def _commits(cls, value: str):
        return _commit_sha(value, "U6 successor manifest commit identity")

    @model_validator(mode="after")
    def _scope(self):
        if self.u5_root.sha256 != U5_ROOT_SHA256 or self.u5_bundle.sha256 != U5_BUNDLE_SHA256:
            raise ValueError("embedded U5 successor closure differs from the adopted identity")
        if self.blockers != U6_BLOCKERS:
            raise ValueError("U6 successor changed the inherited blockers")
        if tuple(item.blocker for item in self.blocker_routes) != U6_BLOCKERS:
            raise ValueError("U6 successor blocker routing is partial or reordered")
        if self.successor_sequence != U6_SUCCESSOR_SEQUENCE:
            raise ValueError("U6 successor routing differs from the frozen sequence")
        return self


class U6SuccessorEvidenceRoot(AuthorityModel):
    schema_version: Literal["phase1-pairwise2-u6-successor-root/v1"]
    task_id: Literal["lift.pairwise2_118house"]
    evidence_manifest: ArtifactRef
    u5_root_sha256: Literal[U5_ROOT_SHA256]
    blockers: tuple[str, ...]
    successor_sequence: tuple[str, ...]
    qualification_state: Literal["draft"]
    execution_mode: ExecutionMode = ExecutionMode.QUALIFICATION_ONLY
    analysis_only: Literal[True] = True
    claim_eligible: Literal[False] = False

    @model_validator(mode="after")
    def _scope(self):
        if self.blockers != U6_BLOCKERS or self.successor_sequence != U6_SUCCESSOR_SEQUENCE:
            raise ValueError("U6 successor root lost blockers or successor routing")
        return self


@dataclass(frozen=True)
class BuiltU6SuccessorEvidence:
    root: U6SuccessorEvidenceRoot
    manifest: U6SuccessorEvidenceManifest
    manifest_ref: ArtifactRef
    canary_report: U6SuccessorCanaryReport
    mutation_report: U6MutationReport


def _git_show(repo: Path, commit: str, path: str) -> bytes:
    try:
        return subprocess.run(
            ["git", "show", f"{commit}:{path}"], cwd=repo, check=True, capture_output=True
        ).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        raise U6SuccessorError(f"cannot read {path} from commit {commit}") from exc


def load_u6_successor_profile(path: Path) -> tuple[U6SuccessorProfile, bytes]:
    payload = path.read_bytes()
    profile = U6SuccessorProfile.model_validate_json(payload)
    if payload != canonical_document_bytes(profile):
        raise U6SuccessorError("U6 successor profile is not canonical")
    return profile, payload


def verify_u6_successor_commit_order(
    repo: Path, predecessor_commit: str, implementation_commit: str, profile_commit: str
) -> None:
    for commit in (predecessor_commit, implementation_commit, profile_commit):
        _commit_sha(commit, "U6 successor commit")
    try:
        for older, newer in (
            (predecessor_commit, implementation_commit),
            (implementation_commit, profile_commit),
            (profile_commit, "HEAD"),
        ):
            subprocess.run(
                ["git", "merge-base", "--is-ancestor", older, newer],
                cwd=repo,
                check=True,
                capture_output=True,
            )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise U6SuccessorError(
            "U6 successor order is not predecessor -> implementation -> profile -> evidence"
        ) from exc


def verify_profile_commit(
    repo: Path, profile_commit: str, profile_bytes: bytes, profile: U6SuccessorProfile
) -> None:
    committed = _git_show(repo, profile_commit, PROFILE_PATH)
    if committed.replace(b"\r\n", b"\n") != profile_bytes.replace(b"\r\n", b"\n"):
        raise U6SuccessorError("U6 successor profile differs from its governing commit")
    verify_u6_successor_commit_order(
        repo, profile.u5_evidence_commit_sha, profile.implementation_commit_sha, profile_commit
    )


def build_u6_successor_dependency_inventory(
    repo: Path,
    store: LocalAuthorityStore,
    implementation_commit: str,
    *,
    require_current_checkout: bool = True,
) -> U6SuccessorDependencyInventory:
    files = []
    for relative in U6_SUCCESSOR_DEPENDENCY_PATHS:
        committed = _git_show(repo, implementation_commit, relative)
        if require_current_checkout:
            current = (repo / relative).read_bytes()
            if committed.replace(b"\r\n", b"\n") != current.replace(b"\r\n", b"\n"):
                raise U6SuccessorError(f"U6 successor dependency {relative} differs from commit")
        files.append(
            NamedArtifactRef(
                name=relative,
                artifact=store.put_bytes(committed, media_type="text/x-python"),
            )
        )
    return U6SuccessorDependencyInventory(
        schema_version="phase1-pairwise2-u6-successor-dependencies/v1",
        implementation_commit_sha=implementation_commit,
        files=tuple(files),
    )


def verify_u6_successor_dependencies(
    inventory: U6SuccessorDependencyInventory,
    store: LocalAuthorityStore,
    repo: Path,
    *,
    require_current_checkout: bool = True,
) -> None:
    for item in inventory.files:
        committed = _git_show(repo, inventory.implementation_commit_sha, item.name)
        adopted = store.get_bytes(item.artifact)
        if committed != adopted:
            raise U6SuccessorError(f"U6 successor dependency {item.name} is substituted")
        if require_current_checkout:
            current = (repo / item.name).read_bytes()
            if committed.replace(b"\r\n", b"\n") != current.replace(b"\r\n", b"\n"):
                raise U6SuccessorError(f"U6 successor runtime dependency {item.name} differs")


def _blocker_routes() -> tuple[U6SuccessorBlockerRoute, ...]:
    return (
        U6SuccessorBlockerRoute(
            blocker="external_adapter_lineage_completeness_unverified",
            owner="u8",
            action="complete and authenticate external adapter lineage",
        ),
        U6SuccessorBlockerRoute(
            blocker="independent_reviewer_approvals_missing",
            owner="u9",
            action="obtain genuine independent technical and task/data approvals",
        ),
    )


def build_u6_successor_evidence(
    *,
    repo: Path,
    store: LocalAuthorityStore,
    profile_path: Path,
    profile_commit_sha: str,
    u5_root_path: Path,
    u5_bundle_path: Path,
    require_current_checkout: bool = True,
) -> BuiltU6SuccessorEvidence:
    repo = repo.resolve()
    profile, profile_bytes = load_u6_successor_profile(profile_path)
    verify_profile_commit(repo, profile_commit_sha, profile_bytes, profile)
    inventory = build_u6_successor_dependency_inventory(
        repo,
        store,
        profile.implementation_commit_sha,
        require_current_checkout=require_current_checkout,
    )
    inventory_ref = _pretty_artifact(store, inventory)

    root_bytes, bundle_bytes = u5_root_path.read_bytes(), u5_bundle_path.read_bytes()
    if sha256_bytes(root_bytes) != U5_ROOT_SHA256 or sha256_bytes(bundle_bytes) != U5_BUNDLE_SHA256:
        raise U6SuccessorError("local U5 successor evidence differs from the adopted profile")
    if _git_show(repo, U5_EVIDENCE_COMMIT_SHA, U5_ROOT_PATH) != root_bytes:
        raise U6SuccessorError("U5 successor root differs from its adopted evidence commit")
    if _git_show(repo, U5_EVIDENCE_COMMIT_SHA, U5_BUNDLE_PATH) != bundle_bytes:
        raise U6SuccessorError("U5 successor bundle differs from its adopted evidence commit")
    u5_root_ref = store.put_bytes(root_bytes)
    u5_bundle_ref = store.put_bytes(bundle_bytes, media_type="application/zip")
    restore_u5_bundle(u5_bundle_path, store, u5_root_path)
    u5_root, u5_manifest, _ = verify_u5_successor_evidence_root(u5_root_path, store, repo=repo)
    if u5_root.evidence_manifest.sha256 != U5_MANIFEST_SHA256:
        raise U6SuccessorError("verified U5 successor manifest differs from adopted identity")
    if u5_manifest.blockers != U6_BLOCKERS:
        raise U6SuccessorError("verified U5 successor blocker set differs")

    registry = _registry_from_verified_u5(u5_root_path, store, u5_root, u5_manifest)

    canary = _build_canary(
        repo,
        store,
        u5_root_path,
        u5_bundle_path,
        u5_manifest,
        authority_commit=None,
        verified_registry=registry,
        expected_registry_root_sha256=U5_ROOT_SHA256,
        expected_registry_manifest_sha256=U5_MANIFEST_SHA256,
    )
    canary_report = U6SuccessorCanaryReport(
        schema_version="phase1-pairwise2-u6-successor-canary/v1",
        source_authority="u5_successor_portable_closure",
        provider_calls=0,
        paid_cost_usd=0.0,
        expected_rows=1,
        observed_rows=1,
        replay=canary.replay,
        health=canary.health,
    )
    mutation_report = _mutation_report(canary)
    if len(mutation_report.outcomes) != 20 or any(
        not item.killed for item in mutation_report.outcomes
    ):
        raise U6SuccessorError("U6 successor did not kill the exact hard-breach mutation set")

    manifest = U6SuccessorEvidenceManifest(
        schema_version="phase1-pairwise2-u6-successor-evidence/v1",
        task_id=TASK_ID,
        profile_commit_sha=profile_commit_sha,
        implementation_commit_sha=profile.implementation_commit_sha,
        profile=store.put_bytes(profile_bytes),
        dependency_inventory=inventory_ref,
        u5_evidence_commit_sha=U5_EVIDENCE_COMMIT_SHA,
        u5_root_sha256=U5_ROOT_SHA256,
        u5_bundle_sha256=U5_BUNDLE_SHA256,
        u5_manifest_sha256=U5_MANIFEST_SHA256,
        u5_root=u5_root_ref,
        u5_bundle=u5_bundle_ref,
        canary_row=store.put_bytes(canary.row_payload),
        message_stream_sidecar=store.put_bytes(canary.sidecar_payload),
        expected_population=store.put_bytes(canary.protocol_payload),
        first_row_event=store.put_bytes(canary.event_payload),
        run_manifest=_compact_artifact(store, canary.manifest),
        training_exposure_inventory=store.put_bytes(canary.inventory_payload),
        canary_report=_pretty_artifact(store, canary_report),
        mutation_report=_pretty_artifact(store, mutation_report),
        blockers=U6_BLOCKERS,
        blocker_routes=_blocker_routes(),
        successor_sequence=U6_SUCCESSOR_SEQUENCE,
        qualification_state="draft",
    )
    manifest_ref = _pretty_artifact(store, manifest)
    root = U6SuccessorEvidenceRoot(
        schema_version="phase1-pairwise2-u6-successor-root/v1",
        task_id=TASK_ID,
        evidence_manifest=manifest_ref,
        u5_root_sha256=U5_ROOT_SHA256,
        blockers=U6_BLOCKERS,
        successor_sequence=U6_SUCCESSOR_SEQUENCE,
        qualification_state="draft",
    )
    return BuiltU6SuccessorEvidence(root, manifest, manifest_ref, canary_report, mutation_report)


__all__ = [
    "PROFILE_PATH",
    "SUCCESSOR_BUNDLE_PATH",
    "SUCCESSOR_ROOT_PATH",
    "U5_BUNDLE_PATH",
    "U5_ROOT_PATH",
    "U6_BLOCKERS",
    "U6_SUCCESSOR_DEPENDENCY_PATHS",
    "U6_SUCCESSOR_SEQUENCE",
    "BuiltU6SuccessorEvidence",
    "U6SuccessorDependencyInventory",
    "U6SuccessorError",
    "U6SuccessorEvidenceManifest",
    "U6SuccessorEvidenceRoot",
    "U6SuccessorProfile",
    "build_u6_successor_dependency_inventory",
    "build_u6_successor_evidence",
    "load_u6_successor_profile",
    "verify_profile_commit",
    "verify_u6_successor_dependencies",
]
