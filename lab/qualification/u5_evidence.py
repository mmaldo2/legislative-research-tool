"""Immutable schemas for the append-only Phase-1 U5 DRAFT evidence closure."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, field_validator, model_validator

from .models import ArtifactRef, AuthorityModel, OutcomeKind, QualificationState

U4_COMMIT_SHA = "f8bc31f69d461ab58ddcfb9eecdf4d830f6a6e28"
U4_EVIDENCE_MANIFEST_SHA256 = "58d6da121b6b104150a4fb447af9423c3418d952c702825e6e51db20250a5b26"
U4_ROOT_FILE_SHA256 = "f31d1b8a4196c3c306110d92f1d4dbef1f835fbb187067de4b9b044bc866a91f"
U4_BUNDLE_SHA256 = "2b78e786beef0b8d48a26f63942885f677a1b0e7e7e86846903d059f6690736c"

U5_DEPENDENCY_PATHS = (
    "lab/ablation.py",
    "lab/batch.py",
    "lab/experiments/forensic_regrade.py",
    "lab/experiments/grounding_completeness_replay.py",
    "lab/experiments/lift_analysis.py",
    "lab/experiments/loop_guard.py",
    "lab/experiments/loop_harness.py",
    "lab/experiments/r5gate1_analysis.py",
    "lab/experiments/round5_corpus_run.py",
    "lab/experiments/run_health.py",
    "lab/experiments/sft_corpus.py",
    "lab/grounding.py",
    "lab/harness.py",
    "lab/openmodel_driver.py",
    "lab/run.py",
    "lab/qualification/build_u5.py",
    "lab/qualification/canonical.py",
    "lab/qualification/coverage.py",
    "lab/qualification/models.py",
    "lab/qualification/oracle.py",
    "lab/qualification/outcomes.py",
    "lab/qualification/resume.py",
    "lab/qualification/side_effect_inventory.py",
    "lab/qualification/source_snapshot.py",
    "lab/qualification/store.py",
    "lab/qualification/u5_evidence.py",
    "lab/qualification/verify_u4.py",
    "lab/qualification/verify_u5.py",
    "lab/solvers.py",
    "lab/trace.py",
    "tests/test_lab/test_grounding.py",
    "tests/test_lab/test_hashes.py",
    "tests/test_lab/test_loop_guard.py",
    "tests/test_lab/test_loop_harness.py",
    "tests/test_lab/test_qualification_grounding.py",
    "tests/test_lab/test_qualification_outcomes.py",
    "tests/test_lab/test_qualification_u5_evidence.py",
    "tests/test_lab/test_rev50_grounding.py",
    "tests/test_lab/test_sft_exporter.py",
    "tests/test_lab/test_submit_seam.py",
)


class U5CoverageBinding(AuthorityModel):
    candidate_id: str
    cohort: Literal["selected", "heldout"]
    prompt_sha256: str
    u4_trace: ArtifactRef
    certificate: ArtifactRef
    expected_records: ArtifactRef

    @field_validator("candidate_id", "prompt_sha256")
    @classmethod
    def _hashes(cls, value: str) -> str:
        if len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
            raise ValueError("coverage binding identities must be full lowercase SHA-256")
        return value


class U5CoverageAssessmentEntry(AuthorityModel):
    candidate_id: str
    certificate_sha256: str
    status: Literal["complete"] = "complete"
    grounded: Literal[1.0] = 1.0
    expected_answer: dict[str, int]
    recomputed_answer: dict[str, int]

    @model_validator(mode="after")
    def _exact(self) -> U5CoverageAssessmentEntry:
        keys = {"agreements", "shared_events"}
        if set(self.expected_answer) != keys or set(self.recomputed_answer) != keys:
            raise ValueError("U5 assessment answer shape is not exact")
        if self.expected_answer != self.recomputed_answer:
            raise ValueError("U5 assessment recomputation differs")
        return self


class U5CoverageAssessmentSet(AuthorityModel):
    schema_version: str = "phase1-pairwise2-u5-assessments/v1"
    items: tuple[U5CoverageAssessmentEntry, ...]

    @model_validator(mode="after")
    def _population(self) -> U5CoverageAssessmentSet:
        ids = [item.candidate_id for item in self.items]
        if len(ids) != 53 or ids != sorted(set(ids)):
            raise ValueError("U5 assessment population must be the exact 53 unique candidates")
        return self


class U5MutationReport(AuthorityModel):
    schema_version: str = "phase1-pairwise2-u5-mutations/v2"
    candidates_checked: Literal[53] = 53
    record_deletion_implications_checked: int = Field(gt=0)
    record_deletion_implications_rejected: int = Field(gt=0)
    full_assessor_candidate_deletions_checked: int = Field(gt=0)
    full_assessor_candidate_deletions_rejected: int = Field(gt=0)
    deletion_proof: Literal["exhaustive_production_count_predicate"] = (
        "exhaustive_production_count_predicate"
    )
    wrong_scope_mutations_killed: Literal[53] = 53
    subset_mutations_killed: Literal[53] = 53
    duplicate_mutations_killed: Literal[53] = 53
    malformed_mutations_killed: Literal[53] = 53
    missing_certificate_mutations_killed: Literal[53] = 53

    @model_validator(mode="after")
    def _all_removals_killed(self) -> U5MutationReport:
        if self.record_deletion_implications_checked != self.record_deletion_implications_rejected:
            raise ValueError("not every relevant-record removal was killed")
        if (
            self.full_assessor_candidate_deletions_checked != 53
            or self.full_assessor_candidate_deletions_rejected != 53
        ):
            raise ValueError(
                "full assessor deletion coverage is not the exact candidate population"
            )
        return self


class U5OutcomeContract(AuthorityModel):
    schema_version: str = "phase1-u5-outcome-contract/v1"
    kinds: tuple[str, ...]
    legacy_mode: Literal["diagnostic_only"] = "diagnostic_only"
    unknown_outcome_policy: Literal["apparatus_fail_closed"] = "apparatus_fail_closed"
    evaluator_exception_policy: Literal["typed_incident_then_stop"] = "typed_incident_then_stop"

    @model_validator(mode="after")
    def _enum_is_exact(self) -> U5OutcomeContract:
        expected = tuple(sorted(item.value for item in OutcomeKind))
        if self.kinds != expected:
            raise ValueError("outcome contract does not enumerate the exact strict enum")
        return self


class U5DependencyFile(AuthorityModel):
    path: str
    artifact: ArtifactRef


class U5DependencyInventory(AuthorityModel):
    schema_version: str = "phase1-pairwise2-u5-dependencies/v1"
    files: tuple[U5DependencyFile, ...]

    @model_validator(mode="after")
    def _exact_paths(self) -> U5DependencyInventory:
        paths = tuple(item.path for item in self.files)
        if paths != U5_DEPENDENCY_PATHS:
            raise ValueError("U5 dependency inventory is partial, reordered, or substituted")
        return self


class U5EvidenceManifest(AuthorityModel):
    schema_version: str = "phase1-pairwise2-u5-evidence/v1"
    task_id: Literal["lift.pairwise2_118house"] = "lift.pairwise2_118house"
    qualification_state: Literal[QualificationState.DRAFT] = QualificationState.DRAFT
    execution_mode: Literal["qualification_only"] = "qualification_only"
    analysis_only: Literal[True] = True
    claim_eligible: Literal[False] = False
    u4_commit_sha: Literal[U4_COMMIT_SHA] = U4_COMMIT_SHA
    u4_root_file_sha256: Literal[U4_ROOT_FILE_SHA256] = U4_ROOT_FILE_SHA256
    u4_evidence_manifest_sha256: Literal[U4_EVIDENCE_MANIFEST_SHA256] = U4_EVIDENCE_MANIFEST_SHA256
    u4_bundle_sha256: Literal[U4_BUNDLE_SHA256] = U4_BUNDLE_SHA256
    u4_root: ArtifactRef
    u4_bundle: ArtifactRef
    coverage_bindings: tuple[U5CoverageBinding, ...]
    assessments: ArtifactRef
    mutation_report: ArtifactRef
    outcome_contract: ArtifactRef
    dependency_inventory: ArtifactRef
    blockers: tuple[str, ...]

    @model_validator(mode="after")
    def _draft_closure(self) -> U5EvidenceManifest:
        ids = [item.candidate_id for item in self.coverage_bindings]
        if len(ids) != 53 or ids != sorted(set(ids)):
            raise ValueError("U5 coverage bindings must be the exact 53 candidates")
        if not self.blockers or self.blockers != tuple(sorted(set(self.blockers))):
            raise ValueError("U5 DRAFT blockers must be nonempty, sorted, and unique")
        if self.u4_bundle.sha256 != U4_BUNDLE_SHA256:
            raise ValueError("U5 closure does not embed the exact adopted U4 bundle")
        if self.u4_root.sha256 != U4_ROOT_FILE_SHA256:
            raise ValueError("U5 closure does not embed the exact adopted U4 root")
        return self


class U5EvidenceRoot(AuthorityModel):
    schema_version: str = "phase1-pairwise2-u5-evidence-root/v1"
    task_id: Literal["lift.pairwise2_118house"] = "lift.pairwise2_118house"
    qualification_state: Literal[QualificationState.DRAFT] = QualificationState.DRAFT
    execution_mode: Literal["qualification_only"] = "qualification_only"
    analysis_only: Literal[True] = True
    claim_eligible: Literal[False] = False
    u4_root_file_sha256: Literal[U4_ROOT_FILE_SHA256] = U4_ROOT_FILE_SHA256
    evidence_manifest: ArtifactRef
    blockers: tuple[str, ...]


class U5VerificationReport(AuthorityModel):
    schema_version: str = "phase1-pairwise2-u5-verification/v2"
    selected_passed: Literal[30] = 30
    heldout_passed: Literal[23] = 23
    record_deletion_implications_rejected: int = Field(gt=0)
    typed_outcomes_passed: Literal[True] = True
    legacy_qualification_rejected: Literal[True] = True
    phase1_state: Literal[QualificationState.DRAFT] = QualificationState.DRAFT
