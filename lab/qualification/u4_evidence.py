"""Append-only U4 authority schemas and fixed U3 provenance.

The production builder and offline replay live beside these models.  This module deliberately
pins the one committed U3 closure that U4 is allowed to extend; a self-consistent substitute is
not an acceptable predecessor.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field, field_validator, model_validator

from .models import ArtifactRef, AuthorityModel, ExecutionMode

TASK_ID = "lift.pairwise2_118house"
U3_COMMIT_SHA = "1a747e4c70a21a8fb202501da0d9273894ecf77b"
U3_ROOT_SHA256 = "da48800f891ed3e43a8cdfeb330ca70524d538b4e19cc3dbea9853a7d5779008"
U3_BUNDLE_SHA256 = "19de6277209d6a653e48bd5490e5488656840549ee8b8b011639bcb20917546c"
U3_MANIFEST_SHA256 = "c49cb1b9271fda646ba6d451499eeb19b6d91d604a27967c881092e4420aba68"
PUBLIC_PREFLIGHT_BLOCKER = "production_public_tool_preflight_missing"
U4_FROZEN_BUDGET = {
    "context_window_tokens": 65_536,
    "max_budget_microusd": 3_500_000,
    "max_observation_bytes": 58_982,
    "max_submission_bytes": 1_000,
    "max_tool_calls": 5,
    "max_total_observation_bytes": 58_982,
    "max_turns": 20,
    "timeout_s": 600,
    "usable_context_tokens": 58_982,
}
U4_DEPENDENCY_PATHS = (
    "lab/graders.py",
    "lab/qualification/build_u4.py",
    "lab/qualification/canonical.py",
    "lab/qualification/models.py",
    "lab/qualification/oracle.py",
    "lab/qualification/side_effect_inventory.py",
    "lab/qualification/source_snapshot.py",
    "lab/qualification/store.py",
    "lab/qualification/u4_evidence.py",
    "lab/qualification/verify_u3.py",
    "lab/qualification/verify_u4.py",
    "lab/solvers.py",
    "src/api/chat.py",
    "src/config.py",
    "src/database.py",
    "src/llm/tools.py",
    "src/models/bill.py",
    "src/models/person.py",
    "src/models/session.py",
    "src/models/vote.py",
)
U4_PRODUCTION_SYMBOLS = tuple(
    sorted(
        (
            "lab.qualification.oracle.LabPublicExecutor",
            "lab.qualification.oracle.run_pairwise_oracle",
            "lab.solvers._map_submit_args",
            "lab.solvers.assert_submit_persistence",
            "lab.solvers.lab_execute_tool",
            "lab.solvers.validate_submit_args",
            "src.api.chat._encode_position_records",
            "src.api.chat._tool_find_people",
            "src.api.chat._tool_get_member_vote_positions",
            "src.api.chat.execute_tool",
        )
    )
)
U4_PROHIBITED_ORACLE_IMPORTS = tuple(
    sorted(
        (
            "lab.experiments",
            "lab.qualification.gold_audit",
            "lab.qualification.source_snapshot",
            "sqlalchemy",
            "src.database",
            "src.models",
        )
    )
)


class U4TraceBinding(AuthorityModel):
    """External identity binding for a gold-free, content-addressed oracle trace."""

    candidate_id: str
    cohort: Literal["selected", "heldout"]
    prompt_sha256: str
    trace: ArtifactRef
    executor_binding: ArtifactRef

    @field_validator("candidate_id", "prompt_sha256")
    @classmethod
    def _sha256(cls, value: str) -> str:
        if len(value) != 64 or any(character not in "0123456789abcdef" for character in value):
            raise ValueError("trace identities must be full lowercase SHA-256 values")
        return value


class NamedU4Dependency(AuthorityModel):
    path: str = Field(min_length=1)
    artifact: ArtifactRef


class U4DependencyInventory(AuthorityModel):
    schema_version: str = "phase1-pairwise2-u4-dependencies/v1"
    files: tuple[NamedU4Dependency, ...]
    production_symbols: tuple[str, ...]
    prohibited_oracle_imports: tuple[str, ...]

    @model_validator(mode="after")
    def _canonical_inventory(self) -> U4DependencyInventory:
        if not self.files or tuple(sorted(self.files, key=lambda item: item.path)) != self.files:
            raise ValueError("U4 dependency files must be nonempty and canonically ordered")
        if len({item.path for item in self.files}) != len(self.files):
            raise ValueError("U4 dependency inventory contains duplicate paths")
        if tuple(sorted(set(self.production_symbols))) != self.production_symbols:
            raise ValueError("production symbols must be sorted and unique")
        if tuple(sorted(set(self.prohibited_oracle_imports))) != self.prohibited_oracle_imports:
            raise ValueError("prohibited oracle imports must be sorted and unique")
        return self


class ProductionExecutorBinding(AuthorityModel):
    """Builder-controlled proof that a trace came from the real public dispatcher path."""

    schema_version: str = "phase1-pairwise2-production-executor-binding/v1"
    evidence_class: Literal["production_public_tool_preflight"] = "production_public_tool_preflight"
    trace_sha256: str
    oracle_input_sha256: str
    oracle_contract: ArtifactRef
    dependency_inventory: ArtifactRef
    executor_class: Literal["lab.qualification.oracle.LabPublicExecutor"] = (
        "lab.qualification.oracle.LabPublicExecutor"
    )
    dispatcher: Literal["lab.solvers.lab_execute_tool"] = "lab.solvers.lab_execute_tool"
    product_dispatcher: Literal["src.api.chat.execute_tool"] = "src.api.chat.execute_tool"
    handlers: tuple[str, str] = (
        "src.api.chat._tool_find_people",
        "src.api.chat._tool_get_member_vote_positions",
    )
    submit_seam: tuple[str, str, str] = (
        "lab.solvers.validate_submit_args",
        "lab.solvers._map_submit_args",
        "lab.solvers.assert_submit_persistence",
    )

    @field_validator("trace_sha256", "oracle_input_sha256")
    @classmethod
    def _binding_digest(cls, value: str) -> str:
        if len(value) != 64 or any(character not in "0123456789abcdef" for character in value):
            raise ValueError("executor binding identities must be full lowercase SHA-256")
        return value


class U4OracleAssessment(AuthorityModel):
    """Gold comparison created only after the referenced trace has been sealed in CAS."""

    candidate_id: str
    cohort: Literal["selected", "heldout"]
    trace_sha256: str
    expected: dict[str, int]
    observed: dict[str, int]
    passed: bool

    @model_validator(mode="after")
    def _assessment_is_exact(self) -> U4OracleAssessment:
        for value in (self.candidate_id, self.trace_sha256):
            if len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
                raise ValueError("assessment identities must be full lowercase SHA-256")
        keys = {"agreements", "shared_events"}
        if set(self.expected) != keys or set(self.observed) != keys:
            raise ValueError("assessment answer shape is not exact")
        counts = (*self.expected.values(), *self.observed.values())
        if any(
            isinstance(value, bool) or not isinstance(value, int) or value < 0 for value in counts
        ):
            raise ValueError("assessment counts must be nonnegative integers")
        if self.passed != (self.expected == self.observed):
            raise ValueError("assessment pass flag disagrees with exact comparison")
        return self


class U4AssessmentSet(AuthorityModel):
    schema_version: str = "phase1-pairwise2-u4-assessments/v1"
    items: tuple[U4OracleAssessment, ...]
    passed: bool

    @model_validator(mode="after")
    def _complete(self) -> U4AssessmentSet:
        if not self.items:
            raise ValueError("U4 assessments cannot be empty")
        identities = [item.candidate_id for item in self.items]
        if len(set(identities)) != len(identities):
            raise ValueError("U4 assessments contain duplicate candidates")
        if self.passed != all(item.passed for item in self.items):
            raise ValueError("assessment-set pass flag disagrees with items")
        return self


class SyntheticChallengeRecord(AuthorityModel):
    challenge_id: str = Field(min_length=1)
    evidence_class: Literal["synthetic_noncertifying"] = "synthetic_noncertifying"
    fixture: ArtifactRef
    trace: ArtifactRef
    expected_outcome: Literal["answered", "refused", "failed"]
    expected_refusal_reason: str | None = None
    passed: bool


class SyntheticChallengeSuite(AuthorityModel):
    schema_version: str = "phase1-pairwise2-u4-synthetic-challenges/v1"
    records: tuple[SyntheticChallengeRecord, ...]
    certifies_real_twins: Literal[False] = False
    retained_blockers: tuple[str, ...] = (
        "fresh_post_predicate_population_required",
        "frozen_ambiguity_candidates_invalid",
    )

    @model_validator(mode="after")
    def _noncertifying(self) -> SyntheticChallengeSuite:
        if not self.records or not all(item.passed for item in self.records):
            raise ValueError("synthetic challenge suite requires passing noncertifying records")
        if len({item.challenge_id for item in self.records}) != len(self.records):
            raise ValueError("synthetic challenge IDs must be unique")
        required = {
            "fresh_post_predicate_population_required",
            "frozen_ambiguity_candidates_invalid",
        }
        if not required.issubset(self.retained_blockers):
            raise ValueError("synthetic challenges cannot clear real-twin blockers")
        return self


class U4OracleContract(AuthorityModel):
    schema_version: str = "phase1-pairwise2-u4-oracle-contract/v1"
    public_input_keys: tuple[str, str, str] = ("budget", "prompt", "tool_schemas")
    tool_schemas: tuple[dict[str, Any], ...]
    budget: dict[str, int]
    selected_population: int = Field(ge=1)
    heldout_population: int = Field(ge=1)
    gold_comparison_stage: Literal["after_trace_cas_publish"] = "after_trace_cas_publish"
    production_executor_required: Literal[True] = True


class U4VerificationReport(AuthorityModel):
    schema_version: str = "phase1-pairwise2-u4-verification/v1"
    selected_passed: int = Field(ge=0)
    heldout_passed: int = Field(ge=0)
    synthetic_refusals_passed: int = Field(ge=0)
    preflight_passed: bool


class U4EvidenceManifest(AuthorityModel):
    schema_version: str = "phase1-pairwise2-u4-evidence/v1"
    task_id: str = TASK_ID
    u3_commit_sha: str
    u3_root_sha256: str
    u3_bundle_sha256: str
    u3_evidence_manifest_sha256: str
    u3_root: ArtifactRef
    oracle_contract: ArtifactRef
    dependency_inventory: ArtifactRef
    trace_bindings: tuple[U4TraceBinding, ...]
    assessments: ArtifactRef
    synthetic_challenges: ArtifactRef
    preflight_passed: bool
    resolved_u3_blockers: tuple[str, ...]
    blockers: tuple[str, ...]
    qualification_state: str = "draft"
    execution_mode: ExecutionMode = ExecutionMode.QUALIFICATION_ONLY
    analysis_only: bool = True
    claim_eligible: bool = False

    @model_validator(mode="after")
    def _strict_append_only_extension(self) -> U4EvidenceManifest:
        if (
            self.u3_commit_sha != U3_COMMIT_SHA
            or self.u3_root_sha256 != U3_ROOT_SHA256
            or self.u3_bundle_sha256 != U3_BUNDLE_SHA256
            or self.u3_evidence_manifest_sha256 != U3_MANIFEST_SHA256
            or self.u3_root.sha256 != U3_ROOT_SHA256
        ):
            raise ValueError("U4 must reference the exact U3 authority")
        if self.qualification_state != "draft" or self.claim_eligible:
            raise ValueError("U4 evidence cannot promote the Phase-1 candidate beyond DRAFT")
        if self.execution_mode != ExecutionMode.QUALIFICATION_ONLY or not self.analysis_only:
            raise ValueError("U4 evidence must remain qualification-only and analysis-only")
        if not self.trace_bindings:
            raise ValueError("U4 trace bindings cannot be empty")
        identities = [binding.candidate_id for binding in self.trace_bindings]
        prompts = [binding.prompt_sha256 for binding in self.trace_bindings]
        traces = [binding.trace.sha256 for binding in self.trace_bindings]
        if (
            len(set(identities)) != len(identities)
            or len(set(prompts)) != len(prompts)
            or len(set(traces)) != len(traces)
        ):
            raise ValueError("U4 trace bindings contain a duplicate identity, prompt, or trace")
        if {binding.cohort for binding in self.trace_bindings} != {"selected", "heldout"}:
            raise ValueError("U4 evidence requires both selected and heldout trace cohorts")
        if tuple(sorted(self.blockers)) != self.blockers or not self.blockers:
            raise ValueError("U4 blockers must be a nonempty canonical tuple")
        if tuple(sorted(set(self.resolved_u3_blockers))) != self.resolved_u3_blockers:
            raise ValueError("resolved U3 blockers must be sorted and unique")
        if set(self.resolved_u3_blockers) - {PUBLIC_PREFLIGHT_BLOCKER}:
            raise ValueError("U4 may only resolve the production public-tool preflight blocker")
        if self.preflight_passed:
            if self.resolved_u3_blockers != (PUBLIC_PREFLIGHT_BLOCKER,):
                raise ValueError("a passing preflight must resolve exactly its U3 blocker")
            if PUBLIC_PREFLIGHT_BLOCKER in self.blockers:
                raise ValueError("resolved blocker remains in the U4 blocker set")
        elif self.resolved_u3_blockers or PUBLIC_PREFLIGHT_BLOCKER not in self.blockers:
            raise ValueError("a failed preflight must preserve the public-tool preflight blocker")
        return self


class U4EvidenceRoot(AuthorityModel):
    schema_version: str = "phase1-pairwise2-u4-evidence-root/v1"
    task_id: str = TASK_ID
    evidence_manifest: ArtifactRef
    u3_root_sha256: str = U3_ROOT_SHA256
    qualification_state: str = "draft"
    blockers: tuple[str, ...] = Field(min_length=1)
    execution_mode: ExecutionMode = ExecutionMode.QUALIFICATION_ONLY
    analysis_only: bool = True
    claim_eligible: bool = False

    @model_validator(mode="after")
    def _draft_only(self) -> U4EvidenceRoot:
        if self.u3_root_sha256 != U3_ROOT_SHA256:
            raise ValueError("U4 root must reference the exact U3 root")
        if (
            self.qualification_state != "draft"
            or self.claim_eligible
            or self.execution_mode != ExecutionMode.QUALIFICATION_ONLY
            or not self.analysis_only
        ):
            raise ValueError("U4 root is permanently DRAFT, diagnostic, and non-claimable")
        if tuple(sorted(self.blockers)) != self.blockers:
            raise ValueError("U4 root blockers must be canonical")
        return self


__all__ = [
    "NamedU4Dependency",
    "PUBLIC_PREFLIGHT_BLOCKER",
    "ProductionExecutorBinding",
    "SyntheticChallengeRecord",
    "SyntheticChallengeSuite",
    "TASK_ID",
    "U3_BUNDLE_SHA256",
    "U3_COMMIT_SHA",
    "U3_MANIFEST_SHA256",
    "U3_ROOT_SHA256",
    "U4_DEPENDENCY_PATHS",
    "U4_FROZEN_BUDGET",
    "U4_PRODUCTION_SYMBOLS",
    "U4_PROHIBITED_ORACLE_IMPORTS",
    "U4AssessmentSet",
    "U4DependencyInventory",
    "U4EvidenceManifest",
    "U4EvidenceRoot",
    "U4OracleAssessment",
    "U4OracleContract",
    "U4TraceBinding",
    "U4VerificationReport",
]
