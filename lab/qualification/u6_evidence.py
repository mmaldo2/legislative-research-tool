"""Immutable schemas for the append-only Phase-1 U6 DRAFT evidence closure.

U6 qualifies replay and exact-population health machinery.  It does not cure the inherited
task/source-authority blockers and therefore cannot make a Round-6 result claim eligible.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, field_validator, model_validator

from .health import QualificationHealthArtifact
from .models import ArtifactRef, AuthorityModel, QualificationState
from .replay import ReplayResult

U5_COMMIT_SHA = "ab0533df926bf2219d9f606da1955a6a3fd943e2"
U5_ROOT_FILE_SHA256 = "36e5c8d8329609046f15ec49fd64ed3dc0b6acd170c1dff88caba3b49b9f1258"
U5_EVIDENCE_MANIFEST_SHA256 = "6e1a98117d1f52d34524958ef6d88fd9ec157b9fa877d5ff7b43950478a68ce2"
U5_BUNDLE_SHA256 = "fa7550896c085c6f215031186deb076da42382d204ef905943595438318aae55"

U5_BLOCKERS = (
    "boundary_evidence_incomplete",
    "fresh_post_predicate_population_required",
    "frozen_ambiguity_candidates_invalid",
    "independent_reviewer_approvals_missing",
    "model_visible_entity_exposure_policy_unresolved",
    "preregistered_authoritative_item_sample_missing",
    "preregistered_authoritative_source_sample_incomplete",
    "shortcut_policy_not_validated",
    "task_semantic_authority_unresolved",
    "zero_shared_contract_conflict_unresolved",
)

U6_SUCCESSOR_SEQUENCE = (
    "u3_repair_and_refreeze",
    "rebuild_u4_u5_u6",
    "complete_u7_u8_u9",
    "obtain_independent_approvals",
    "only_then_round6_claim_eligible_evaluation",
)

U6_MUTATION_NAMES = (
    "apparatus_exclusion_policy_mutation",
    "dependency_movement",
    "duplicate_row",
    "extra_row",
    "malformed_row",
    "message_stream_divergence",
    "missing_first_row_boundary",
    "missing_row",
    "noncanonical_row",
    "pairing_key_mutation",
    "persisted_answer_divergence",
    "persisted_grounding_divergence",
    "persisted_outcome_divergence",
    "persisted_verdict_divergence",
    "row_hash_divergence",
    "split_overlap",
    "statistical_unit_mutation",
    "torn_row",
    "unknown_result_subtype",
    "zero_rows",
)

U6_DEPENDENCY_PATHS = (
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
    "lab/qualification/canonical.py",
    "lab/qualification/coverage.py",
    "lab/qualification/health.py",
    "lab/qualification/models.py",
    "lab/qualification/outcomes.py",
    "lab/qualification/registry.py",
    "lab/qualification/replay.py",
    "lab/qualification/store.py",
    "lab/qualification/u6_evidence.py",
    "lab/qualification/verify_u5.py",
    "lab/qualification/verify_u6.py",
    "lab/run.py",
    "lab/scoring.py",
    "lab/solvers.py",
    "lab/trace.py",
    "tests/test_lab/test_qualification_health.py",
    "tests/test_lab/test_qualification_replay.py",
    "tests/test_lab/test_qualification_u6_evidence.py",
)


class U6DependencyFile(AuthorityModel):
    path: str = Field(min_length=1)
    artifact: ArtifactRef


class U6DependencyInventory(AuthorityModel):
    schema_version: str = "phase1-pairwise2-u6-dependencies/v1"
    files: tuple[U6DependencyFile, ...]

    @model_validator(mode="after")
    def _exact_paths(self) -> U6DependencyInventory:
        paths = tuple(item.path for item in self.files)
        if paths != U6_DEPENDENCY_PATHS:
            raise ValueError("U6 dependency inventory is partial, reordered, or substituted")
        return self


class U6MutationOutcome(AuthorityModel):
    name: str = Field(min_length=1)
    rejection_mode: Literal["health_breach", "schema_rejection"]
    expected_signals: tuple[str, ...]
    observed_signals: tuple[str, ...]
    killed: Literal[True] = True

    @field_validator("expected_signals", "observed_signals")
    @classmethod
    def _signals(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if not value or value != tuple(sorted(set(value))):
            raise ValueError("mutation signals must be nonempty, sorted, and unique")
        return value

    @model_validator(mode="after")
    def _expected_was_observed(self) -> U6MutationOutcome:
        if not set(self.expected_signals).issubset(self.observed_signals):
            raise ValueError("mutation did not produce every required rejection signal")
        return self


class U6MutationReport(AuthorityModel):
    schema_version: str = "phase1-pairwise2-u6-mutations/v1"
    outcomes: tuple[U6MutationOutcome, ...]

    @model_validator(mode="after")
    def _complete(self) -> U6MutationReport:
        names = tuple(item.name for item in self.outcomes)
        if names != U6_MUTATION_NAMES:
            raise ValueError("U6 hard-breach mutation population is partial or reordered")
        return self


class U6BlockerRoute(AuthorityModel):
    blocker: str
    owner: Literal["u3_successor", "u9_external_review"]
    action: str = Field(min_length=1)


class U6CanaryReport(AuthorityModel):
    schema_version: str = "phase1-pairwise2-u6-canary/v1"
    source_authority: Literal["u5_portable_closure"] = "u5_portable_closure"
    provider_calls: Literal[0] = 0
    paid_cost_usd: Literal[0.0] = 0.0
    expected_rows: Literal[1] = 1
    observed_rows: Literal[1] = 1
    replay: ReplayResult
    health: QualificationHealthArtifact

    @model_validator(mode="after")
    def _healthy_canary(self) -> U6CanaryReport:
        if not self.replay.healthy or not self.health.healthy or self.health.diagnostic_only:
            raise ValueError("U6 canary did not pass replay and exact-population health")
        if self.health.expected_rows != 1 or self.health.observed_rows != 1:
            raise ValueError("U6 canary health did not inspect the exact one-row population")
        return self


class U6EvidenceManifest(AuthorityModel):
    schema_version: str = "phase1-pairwise2-u6-evidence/v1"
    task_id: Literal["lift.pairwise2_118house"] = "lift.pairwise2_118house"
    qualification_state: Literal[QualificationState.DRAFT] = QualificationState.DRAFT
    execution_mode: Literal["qualification_only"] = "qualification_only"
    analysis_only: Literal[True] = True
    claim_eligible: Literal[False] = False
    u5_commit_sha: Literal[U5_COMMIT_SHA] = U5_COMMIT_SHA
    u5_root_file_sha256: Literal[U5_ROOT_FILE_SHA256] = U5_ROOT_FILE_SHA256
    u5_evidence_manifest_sha256: Literal[U5_EVIDENCE_MANIFEST_SHA256] = (
        U5_EVIDENCE_MANIFEST_SHA256
    )
    u5_bundle_sha256: Literal[U5_BUNDLE_SHA256] = U5_BUNDLE_SHA256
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
    dependency_inventory: ArtifactRef
    blockers: tuple[str, ...]
    blocker_routes: tuple[U6BlockerRoute, ...]
    successor_sequence: tuple[str, ...]

    @model_validator(mode="after")
    def _draft_closure(self) -> U6EvidenceManifest:
        if self.blockers != U5_BLOCKERS:
            raise ValueError("U6 must preserve the exact inherited U5 blocker set")
        if tuple(item.blocker for item in self.blocker_routes) != U5_BLOCKERS:
            raise ValueError("U6 blocker routing must cover the exact inherited blocker set")
        if self.successor_sequence != U6_SUCCESSOR_SEQUENCE:
            raise ValueError("U6 successor routing differs from the frozen repair sequence")
        if self.u5_bundle.sha256 != U5_BUNDLE_SHA256:
            raise ValueError("U6 closure does not embed the exact adopted U5 bundle")
        return self


class U6EvidenceRoot(AuthorityModel):
    schema_version: str = "phase1-pairwise2-u6-evidence-root/v1"
    task_id: Literal["lift.pairwise2_118house"] = "lift.pairwise2_118house"
    qualification_state: Literal[QualificationState.DRAFT] = QualificationState.DRAFT
    execution_mode: Literal["qualification_only"] = "qualification_only"
    analysis_only: Literal[True] = True
    claim_eligible: Literal[False] = False
    u5_root_file_sha256: Literal[U5_ROOT_FILE_SHA256] = U5_ROOT_FILE_SHA256
    evidence_manifest: ArtifactRef
    blockers: tuple[str, ...]
    successor_sequence: tuple[str, ...]

    @model_validator(mode="after")
    def _draft_only(self) -> U6EvidenceRoot:
        if self.blockers != U5_BLOCKERS or self.successor_sequence != U6_SUCCESSOR_SEQUENCE:
            raise ValueError("U6 root lost inherited blockers or successor routing")
        return self


class U6VerificationReport(AuthorityModel):
    schema_version: str = "phase1-pairwise2-u6-verification/v1"
    canary_replay_passed: Literal[True] = True
    canary_health_passed: Literal[True] = True
    hard_breach_mutations_killed: Literal[20] = 20
    offline_rebuild_identical: Literal[True] = True
    phase1_state: Literal[QualificationState.DRAFT] = QualificationState.DRAFT
