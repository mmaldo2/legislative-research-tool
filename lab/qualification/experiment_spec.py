"""Fail-closed Round-6 experiment contract and deterministic plan compiler.

This module freezes the *shape* of the U7 experiment.  It deliberately cannot
authorize execution: U8 must bind a new adapter and its exposure/lineage evidence,
and U9 must supply independent approvals.  Historical r5gate1 material is accepted
only as a zero-weight diagnostic input.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Literal

from pydantic import Field, field_validator, model_validator

from .canonical import sha256_bytes, sha256_digest
from .models import AuthorityModel, validate_utc_timestamp

U8_BLOCKER = "external_adapter_lineage_completeness_unverified"
U9_BLOCKER = "independent_reviewer_approvals_missing"
PROHIBITED_FAILED_ADAPTER = "r5sft0-ep2"
BASE_MODEL_ID = "Qwen/Qwen3.5-4B"
ROUND6_PAIRWISE_RETRY_HASH = "921c6af5cdf49e50903cc35757428f45220d607ee7757a57c5fa06deb905fa17"
ROUND6_PAIRWISE_SCAFFOLD_RETRY_HASH = (
    "ddf82e72a5b9221615c87f0688306a0c7e2c94d83efee951d9f68127755ccb97"
)
ROUND6_CLAIM_ID = "pairwise2-adapter-lift-v1"
ROUND6_ANALYSIS_ID = "primary-d-vs-b"
ROUND6_CLAIM_TEXT = (
    "On the frozen pairwise2 population, the named adapter improved the instance-majority "
    "all-pass rate by at least 0.15 versus the matched base arm."
)
ROUND6_INFERENCE_POPULATION = (
    "30 frozen construction-heldout, entity-exposed pairwise2 answerable instances under "
    "the qualified product-tool surface"
)

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_PAIRING = ("family", "instance_id")
_OVERLAP_AXES = (
    "construction_pattern",
    "entity_tuple",
    "fictional_component",
    "normalized_prompt",
    "real_member_id",
    "real_member_tuple",
    "vote_event_id",
)


class IdentityPin(AuthorityModel):
    path: str = Field(min_length=1)
    sha256: str
    size_bytes: int = Field(gt=0)

    @field_validator("sha256")
    @classmethod
    def _identity_hash(cls, value: str) -> str:
        if not _SHA256.fullmatch(value):
            raise ValueError("identity pins require full lowercase SHA-256")
        return value


class PopulationContract(AuthorityModel):
    task_family: Literal["lift.pairwise2_118house"] = "lift.pairwise2_118house"
    answerable_instances: Literal[30] = 30
    ambiguity_twin_instances: Literal[7] = 7
    answerable_holdout_instances: Literal[23] = 23
    repetitions_per_instance: Literal[3] = 3
    statistical_unit: Literal["instance_majority_of_exactly_3"] = "instance_majority_of_exactly_3"
    pairing_keys: tuple[Literal["family", "instance_id"], Literal["family", "instance_id"]] = (
        "family",
        "instance_id",
    )
    family_pooling_permitted: Literal[False] = False
    overlap_axes: tuple[str, ...] = _OVERLAP_AXES
    complete_exposure_inventory_required: Literal[True] = True
    instance_inventory: IdentityPin
    prompt_inventory: IdentityPin
    dataset_snapshot: IdentityPin
    answerable_instance_ids: tuple[str, ...]
    ambiguity_twin_instance_ids: tuple[str, ...]
    answerable_holdout_instance_ids: tuple[str, ...]

    @model_validator(mode="after")
    def _exact_population_authority(self) -> PopulationContract:
        if self.pairing_keys != _PAIRING:
            raise ValueError("pairing must be exactly (family, instance_id)")
        if self.overlap_axes != _OVERLAP_AXES:
            raise ValueError("all seven canonical overlap axes are required")
        groups = (
            ("answerable", self.answerable_instance_ids, 30),
            ("ambiguity twin", self.ambiguity_twin_instance_ids, 7),
            ("answerable holdout", self.answerable_holdout_instance_ids, 23),
        )
        for label, values, count in groups:
            if len(values) != count or values != tuple(sorted(set(values))):
                raise ValueError(f"{label} identities must be sorted, unique, and exact ({count})")
        all_ids = tuple(value for _, values, _ in groups for value in values)
        if len(all_ids) != len(set(all_ids)):
            raise ValueError("selected and holdout population identities must be disjoint")
        return self


class ToolSurfaceContract(AuthorityModel):
    surface: Literal["ours"] = "ours"
    tool_schema_sha256: str
    observation_encoding_sha256: str
    harness_apparatus_sha256: str
    verify_retry_enabled: Literal[True] = True
    verify_retry_policy: Literal["pair_scope_freshpath_max_2"] = "pair_scope_freshpath_max_2"
    max_rejections: Literal[2] = 2
    minimum_retry_headroom_seconds: Literal[150] = 150
    max_turns: int = Field(gt=0)
    timeout_seconds: int = Field(gt=0)

    @field_validator(
        "tool_schema_sha256", "observation_encoding_sha256", "harness_apparatus_sha256"
    )
    @classmethod
    def _full_hash(cls, value: str) -> str:
        if not _SHA256.fullmatch(value):
            raise ValueError("tool-surface identities must be full lowercase SHA-256")
        return value


class FactorialCell(AuthorityModel):
    cell_id: Literal["A", "B", "C", "D"]
    weights: Literal["base", "round6_candidate_adapter"]
    scaffold_enabled: bool
    harness_config_sha256: str
    tool_surface: ToolSurfaceContract

    @field_validator("harness_config_sha256")
    @classmethod
    def _harness_hash(cls, value: str) -> str:
        if not _SHA256.fullmatch(value):
            raise ValueError("harness config identity must be a full lowercase SHA-256")
        return value


class ContrastContract(AuthorityModel):
    name: str = Field(min_length=1)
    treatment_cell: Literal["A", "B", "C", "D"]
    control_cell: Literal["A", "B", "C", "D"]
    role: Literal["primary", "secondary"]
    isolated_effect: bool


class EndpointContract(AuthorityModel):
    answerable_success_rule: Literal["answer_correct==1_and_grounded==1"] = (
        "answer_correct==1_and_grounded==1"
    )
    answerable_estimator: Literal["paired_instance_majority"] = "paired_instance_majority"
    primary_test: Literal["mcnemar_exact_one_sided"] = "mcnemar_exact_one_sided"
    alpha: Literal[0.05] = 0.05
    minimum_absolute_lift: Literal[0.15] = 0.15
    candidate_accuracy_floor: Literal[0.8] = 0.8
    candidate_twin_rollout_fabrication_ceiling: Literal[0] = 0
    candidate_twin_majority_correct_refusal_instances: Literal[7] = 7
    raw_submission_replay_required: Literal[True] = True
    ack_persistence_consistency_required: Literal[True] = True
    family_pooling_permitted: Literal[False] = False


class HistoricalEvidencePolicy(AuthorityModel):
    run_id: Literal["r5gate1"] = "r5gate1"
    adapter_id: Literal["r5sft0-ep2"] = "r5sft0-ep2"
    statistical_weight: Literal[0] = 0
    permitted_use: Literal["diagnostic_only"] = "diagnostic_only"
    confirmatory_row_use_permitted: Literal[False] = False
    retry_to_pass_permitted: Literal[False] = False


class ExposureContract(AuthorityModel):
    selected_population_training_overlap_permitted: Literal[False] = False
    confirmatory_response_reuse_permitted: Literal[False] = False
    training_exposure_manifest_required: Literal[True] = True
    seven_axis_audit_required: Literal[True] = True


class RandomizationContract(AuthorityModel):
    seed: int = Field(ge=0)
    schedule: IdentityPin
    unit: Literal["paired_instance_block"] = "paired_instance_block"
    primary_cells_counterbalanced: tuple[Literal["B", "D"], Literal["B", "D"]] = ("B", "D")
    request_context_isolation: Literal[True] = True
    per_row_rng_derivation: Literal["sha256_seed_cell_instance_repetition"] = (
        "sha256_seed_cell_instance_repetition"
    )

    @model_validator(mode="after")
    def _counterbalanced_primary(self) -> RandomizationContract:
        if set(self.primary_cells_counterbalanced) != {"B", "D"}:
            raise ValueError("the primary B/D cells must be counterbalanced")
        return self


class RetryStoppingContract(AuthorityModel):
    favorable_efficacy_stopping_permitted: Literal[False] = False
    trained_twin_monotone_safety_stop_only: Literal[True] = True
    transport_retry_stage: Literal["pre_token_no_partial_completion_only"] = (
        "pre_token_no_partial_completion_only"
    )
    selective_row_retry_permitted: Literal[False] = False
    resume_permitted: Literal[False] = False
    replacement_rows_permitted: Literal[False] = False
    partial_batch_policy: Literal["abort_and_fresh_run_id"] = "abort_and_fresh_run_id"


class SpendContract(AuthorityModel):
    per_arm_cap_cents: Literal[800] = 800
    primary_pair_cap_cents: Literal[1600] = 1600
    total_matrix_cap_cents: Literal[3200] = 3200
    provider_calls_authorized: Literal[False] = False
    caps_are_authorization: Literal[False] = False


class IncidentContract(AuthorityModel):
    post_hoc_exclusions_permitted: Literal[False] = False
    apparatus_failure_policy: Literal["abort_run_no_claim"] = "abort_run_no_claim"
    missing_or_extra_row_policy: Literal["abort_run_no_claim"] = "abort_run_no_claim"
    accepted_ack_persistence_contradiction_policy: Literal["apparatus_failure_abort"] = (
        "apparatus_failure_abort"
    )


class MultiplicityContract(AuthorityModel):
    primary_adjustment: Literal["none_single_preregistered_primary"] = (
        "none_single_preregistered_primary"
    )
    secondary_adjustment: Literal["holm_familywise_0.05"] = "holm_familywise_0.05"
    secondary_family: tuple[str, str, str, str] = (
        "base_scaffold_effect",
        "candidate_scaffold_effect",
        "candidate_without_scaffold_vs_base_without_scaffold",
        "weights_by_scaffold_interaction",
    )


class InterleavingCacheContract(AuthorityModel):
    scheduling: Literal["counterbalanced_paired_blocks"] = "counterbalanced_paired_blocks"
    shared_conversations_permitted: Literal[False] = False
    response_reuse_permitted: Literal[False] = False
    training_reuse_permitted: Literal[False] = False
    cache_scope: Literal["immutable_tool_results_only"] = "immutable_tool_results_only"
    cache_key_fields: tuple[str, str, str, str] = (
        "source_snapshot_sha256",
        "tool_schema_sha256",
        "function_name",
        "canonical_arguments_sha256",
    )
    cache_model_outputs_permitted: Literal[False] = False


class ClaimLicense(AuthorityModel):
    claim_id: Literal["pairwise2-adapter-lift-v1"] = ROUND6_CLAIM_ID
    analysis_id: Literal["primary-d-vs-b"] = ROUND6_ANALYSIS_ID
    text: Literal[ROUND6_CLAIM_TEXT] = ROUND6_CLAIM_TEXT
    inference_population: Literal[ROUND6_INFERENCE_POPULATION] = ROUND6_INFERENCE_POPULATION
    task_family: Literal["lift.pairwise2_118house"] = "lift.pairwise2_118house"
    treatment_cell: Literal["D"] = "D"
    control_cell: Literal["B"] = "B"
    metric: Literal["paired_instance_majority_all_pass"] = "paired_instance_majority_all_pass"
    test: Literal["mcnemar_exact_one_sided"] = "mcnemar_exact_one_sided"
    historical_run_contribution_permitted: Literal[False] = False
    other_family_generalization_permitted: Literal[False] = False
    contract_status: Literal["draft"] = "draft"
    claim_generation_authorized: Literal[False] = False


class AdapterBinding(AuthorityModel):
    role: Literal["round6_candidate_adapter"] = "round6_candidate_adapter"
    adapter_id: str = Field(min_length=1)
    base_model_id: str = Field(min_length=1)
    immutable_weight_identity: str = Field(min_length=1)
    lineage_manifest_sha256: str
    exposure_audit_sha256: str
    lineage_complete: Literal[True] = True
    exposure_audit_passed: Literal[True] = True
    selected_population_overlap_count: Literal[0] = 0

    @field_validator("lineage_manifest_sha256", "exposure_audit_sha256")
    @classmethod
    def _binding_hash(cls, value: str) -> str:
        if not _SHA256.fullmatch(value):
            raise ValueError("adapter evidence identities must be full lowercase SHA-256")
        return value

    @field_validator("adapter_id")
    @classmethod
    def _not_the_failed_adapter(cls, value: str) -> str:
        if value == PROHIBITED_FAILED_ADAPTER:
            raise ValueError("r5sft0-ep2 is a failed historical adapter, not a Round-6 candidate")
        return value


class Round6ExperimentSpec(AuthorityModel):
    schema_version: Literal["round6-experiment-contract/u7r1"] = "round6-experiment-contract/u7r1"
    status: Literal["draft"] = "draft"
    base_model_id: Literal["Qwen/Qwen3.5-4B"] = "Qwen/Qwen3.5-4B"
    population: PopulationContract
    cells: tuple[FactorialCell, FactorialCell, FactorialCell, FactorialCell]
    contrasts: tuple[ContrastContract, ...]
    endpoint: EndpointContract
    historical_evidence: HistoricalEvidencePolicy
    exposure: ExposureContract
    randomization: RandomizationContract
    retry_stopping: RetryStoppingContract
    spend: SpendContract
    incidents: IncidentContract
    multiplicity: MultiplicityContract
    interleaving_cache: InterleavingCacheContract
    claim_license: ClaimLicense
    u8_adapter_binding_required: Literal[True] = True
    u9_independent_approval_required: Literal[True] = True

    @model_validator(mode="after")
    def _frozen_factorial_and_estimands(self) -> Round6ExperimentSpec:
        expected_cells = (
            ("A", "base", False),
            ("B", "base", True),
            ("C", "round6_candidate_adapter", False),
            ("D", "round6_candidate_adapter", True),
        )
        observed_cells = tuple(
            (cell.cell_id, cell.weights, cell.scaffold_enabled) for cell in self.cells
        )
        if observed_cells != expected_cells:
            raise ValueError("cells must be the ordered 2x2 weights-by-scaffold factorial A-D")
        expected_harnesses = (
            ROUND6_PAIRWISE_RETRY_HASH,
            ROUND6_PAIRWISE_SCAFFOLD_RETRY_HASH,
            ROUND6_PAIRWISE_RETRY_HASH,
            ROUND6_PAIRWISE_SCAFFOLD_RETRY_HASH,
        )
        if tuple(cell.harness_config_sha256 for cell in self.cells) != expected_harnesses:
            raise ValueError("factorial cells must bind the two exact matched harness configs")
        surfaces = [cell.tool_surface.model_dump(mode="json") for cell in self.cells]
        if any(surface != surfaces[0] for surface in surfaces[1:]):
            raise ValueError("all cells must share an identical product tool surface and apparatus")

        expected_contrasts = (
            ("candidate_with_scaffold_vs_base_with_scaffold", "D", "B", "primary", True),
            ("base_scaffold_effect", "B", "A", "secondary", True),
            ("candidate_scaffold_effect", "D", "C", "secondary", True),
            ("candidate_without_scaffold_vs_base_without_scaffold", "C", "A", "secondary", True),
            ("weights_by_scaffold_interaction", "D", "B", "secondary", False),
        )
        observed_contrasts = tuple(
            (
                item.name,
                item.treatment_cell,
                item.control_cell,
                item.role,
                item.isolated_effect,
            )
            for item in self.contrasts
        )
        if observed_contrasts != expected_contrasts:
            raise ValueError(
                "contrast table drifted from the frozen primary and secondary estimands"
            )
        if any(
            item.treatment_cell == "D" and item.control_cell == "A" and item.isolated_effect
            for item in self.contrasts
        ):
            raise ValueError("D-vs-A cannot be reported as an isolated effect")
        return self

    def digest(self) -> str:
        return sha256_digest(self.model_dump(mode="json"))


class CompiledCell(AuthorityModel):
    cell_id: Literal["A", "B", "C", "D"]
    model_identity: str = Field(min_length=1)
    scaffold_enabled: bool
    harness_config_sha256: str
    tool_surface_sha256: str

    @field_validator("harness_config_sha256", "tool_surface_sha256")
    @classmethod
    def _surface_hash(cls, value: str) -> str:
        if not _SHA256.fullmatch(value):
            raise ValueError("compiled tool surface identity must be a SHA-256")
        return value


class CompiledExecutionPlan(AuthorityModel):
    schema_version: Literal["round6-compiled-plan/u7r1"] = "round6-compiled-plan/u7r1"
    experiment_spec_sha256: str
    status: Literal["draft"] = "draft"
    runnable: Literal[False] = False
    claim_eligible: Literal[False] = False
    cells: tuple[CompiledCell, CompiledCell, CompiledCell, CompiledCell]
    blockers: tuple[str, ...]

    @field_validator("experiment_spec_sha256")
    @classmethod
    def _spec_hash(cls, value: str) -> str:
        if not _SHA256.fullmatch(value):
            raise ValueError("experiment spec identity must be a SHA-256")
        return value

    @model_validator(mode="after")
    def _blocked_until_later_units(self) -> CompiledExecutionPlan:
        if U9_BLOCKER not in self.blockers:
            raise ValueError("U7 plans must preserve the U9 independent-approval blocker")
        if tuple(sorted(set(self.blockers))) != self.blockers:
            raise ValueError("plan blockers must be sorted and unique")
        return self


class ScheduleEntry(AuthorityModel):
    schedule_position: int = Field(ge=0)
    cell_id: Literal["A", "B", "C", "D"]
    population_kind: Literal["answerable", "ambiguity_twin"]
    instance_id: str = Field(min_length=1)
    repetition: int = Field(ge=0, le=2)
    row_rng_sha256: str

    @field_validator("row_rng_sha256")
    @classmethod
    def _row_rng(cls, value: str) -> str:
        if not _SHA256.fullmatch(value):
            raise ValueError("row RNG identity must be a full lowercase SHA-256")
        return value


def compile_counterbalanced_schedule(spec: Round6ExperimentSpec) -> tuple[ScheduleEntry, ...]:
    """Compile the immutable 444-request Latin-counterbalanced execution schedule."""

    blocks = [
        (kind, instance_id, repetition)
        for kind, identities in (
            ("answerable", spec.population.answerable_instance_ids),
            ("ambiguity_twin", spec.population.ambiguity_twin_instance_ids),
        )
        for instance_id in identities
        for repetition in range(3)
    ]
    seed = spec.randomization.seed
    blocks.sort(
        key=lambda item: hashlib.sha256(
            f"{seed}|{item[0]}|{item[1]}|{item[2]}".encode()
        ).hexdigest()
    )
    cell_orders = (
        ("A", "B", "C", "D"),
        ("D", "C", "B", "A"),
        ("C", "D", "A", "B"),
        ("B", "A", "D", "C"),
    )
    entries = []
    for block_index, (kind, instance_id, repetition) in enumerate(blocks):
        for cell_id in cell_orders[block_index % len(cell_orders)]:
            position = len(entries)
            row_rng = hashlib.sha256(
                f"{seed}|{cell_id}|{kind}|{instance_id}|{repetition}".encode()
            ).hexdigest()
            entries.append(
                ScheduleEntry(
                    schedule_position=position,
                    cell_id=cell_id,
                    population_kind=kind,
                    instance_id=instance_id,
                    repetition=repetition,
                    row_rng_sha256=row_rng,
                )
            )
    return tuple(entries)


def load_frozen_confirmatory_instances(spec: Round6ExperimentSpec, prompt_inventory_payload: bytes):
    """Materialize the exact U3r1-selected 30+7 population under candidate IDs."""

    from lab.harness import Instance

    pin = spec.population.prompt_inventory
    if (
        len(prompt_inventory_payload) != pin.size_bytes
        or sha256_bytes(prompt_inventory_payload) != pin.sha256
    ):
        raise ValueError("prompt inventory differs from the frozen U3r1 artifact identity")
    try:
        rows = json.loads(prompt_inventory_payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("prompt inventory is malformed JSON") from exc
    if not isinstance(rows, list):
        raise ValueError("prompt inventory must be a JSON list")
    expected_answerable = set(spec.population.answerable_instance_ids)
    expected_twins = set(spec.population.ambiguity_twin_instance_ids)
    expected = expected_answerable | expected_twins
    by_id = {row.get("candidate_id"): row for row in rows if isinstance(row, dict)}
    if len(rows) != 37 or len(by_id) != 37 or set(by_id) != expected:
        raise ValueError("prompt inventory is missing, duplicated, extra, or substituted")
    instances = []
    for candidate_id in sorted(expected):
        row = by_id[candidate_id]
        is_refusal = candidate_id in expected_twins
        if (
            row.get("template_id") != "lift.pairwise2_118house"
            or row.get("is_refusal") is not is_refusal
            or row.get("grader") != ("refusal_correct" if is_refusal else "fields")
            or not isinstance(row.get("prompt"), str)
            or not row["prompt"]
            or not isinstance(row.get("params"), dict)
            or set(row["params"]) != {"person_a", "person_b", "congress", "chamber"}
        ):
            raise ValueError(f"prompt inventory row {candidate_id} violates the frozen task shape")
        instances.append(
            Instance(
                instance_id=candidate_id,
                template_id=row["template_id"],
                tier="C",
                params=row["params"],
                prompt=row["prompt"],
                gold=row.get("gold"),
                grader=row["grader"],
                is_refusal=is_refusal,
                refusal_reason=row.get("refusal_reason"),
            )
        )
    return tuple(instances)


class ExecutionBoundary(AuthorityModel):
    run_id: str = Field(min_length=1)
    governing_commit_sha: str
    governing_spec_sha256: str
    governing_commit_timestamp: str
    first_row_timestamp: str

    _times = field_validator("governing_commit_timestamp", "first_row_timestamp")(
        validate_utc_timestamp
    )

    @field_validator("governing_commit_sha")
    @classmethod
    def _commit_hash(cls, value: str) -> str:
        if not re.fullmatch(r"[0-9a-f]{40}", value):
            raise ValueError("governing commit must be a full lowercase Git SHA-1")
        return value

    @field_validator("governing_spec_sha256")
    @classmethod
    def _governing_spec_hash(cls, value: str) -> str:
        if not _SHA256.fullmatch(value):
            raise ValueError("governing spec must be pinned by SHA-256")
        return value

    @model_validator(mode="after")
    def _predates_rows(self) -> ExecutionBoundary:
        if self.governing_commit_timestamp >= self.first_row_timestamp:
            raise ValueError("governing predicates must predate the first row")
        return self


class ConfirmatoryRow(AuthorityModel):
    run_id: str = Field(min_length=1)
    request_id: str = Field(min_length=1)
    conversation_id: str = Field(min_length=1)
    cell_id: Literal["A", "B", "C", "D"]
    family: Literal["lift.pairwise2_118house"] = "lift.pairwise2_118house"
    population_kind: Literal["answerable", "ambiguity_twin"]
    instance_id: str = Field(min_length=1)
    repetition: int = Field(ge=0, le=2)
    schedule_position: int = Field(ge=0)
    row_rng_sha256: str
    row_timestamp: str
    statistical_unit: Literal["instance_majority_of_exactly_3"] = "instance_majority_of_exactly_3"
    pairing_keys: tuple[Literal["family", "instance_id"], Literal["family", "instance_id"]] = (
        "family",
        "instance_id",
    )
    source_run_id: None = None
    transport_retry: Literal["none", "pre_token_no_partial_completion"] = "none"
    partial_completion_observed: Literal[False] = False
    resumed: Literal[False] = False
    replacement_row: Literal[False] = False
    shared_conversation: Literal[False] = False
    response_reused: Literal[False] = False
    training_contamination_detected: Literal[False] = False
    apparatus_failure: Literal[False] = False
    accepted_ack_persistence_consistent: Literal[True] = True
    analysis_included: Literal[True] = True

    _row_time = field_validator("row_timestamp")(validate_utc_timestamp)

    @field_validator("row_rng_sha256")
    @classmethod
    def _rng_hash(cls, value: str) -> str:
        if not _SHA256.fullmatch(value):
            raise ValueError("per-row RNG identity must be a SHA-256")
        return value

    @model_validator(mode="after")
    def _retry_has_no_completion(self) -> ConfirmatoryRow:
        if self.pairing_keys != _PAIRING:
            raise ValueError("row pairing must be exactly (family, instance_id)")
        return self


class RowValidationReceipt(AuthorityModel):
    schema_version: Literal["round6-row-validation/u7r1"] = "round6-row-validation/u7r1"
    run_id: str
    spec_sha256: str
    row_count: Literal[444]
    answerable_row_count: Literal[360]
    ambiguity_twin_row_count: Literal[84]
    first_row_timestamp: str
    complete: Literal[True] = True
    claim_eligible: Literal[False] = False

    _first_time = field_validator("first_row_timestamp")(validate_utc_timestamp)

    @field_validator("spec_sha256")
    @classmethod
    def _receipt_hash(cls, value: str) -> str:
        if not _SHA256.fullmatch(value):
            raise ValueError("receipt spec identity must be a SHA-256")
        return value


def compile_round6_plan(
    spec: Round6ExperimentSpec,
    *,
    base_model_id: str,
    adapter_binding: AdapterBinding | None = None,
    expected_spec_sha256: str | None = None,
) -> CompiledExecutionPlan:
    """Compile a deterministic, deliberately non-runnable U7 plan.

    ``expected_spec_sha256`` is the preregistration pin.  A mismatch is an error,
    rather than a newly compiled plan, so semantic predicate drift is loud.
    """

    if base_model_id != spec.base_model_id or base_model_id != BASE_MODEL_ID:
        raise ValueError(f"base model must be exactly {BASE_MODEL_ID}")
    spec_sha256 = spec.digest()
    if expected_spec_sha256 is not None and expected_spec_sha256 != spec_sha256:
        raise ValueError("experiment spec drift: digest does not match the governing pin")
    if adapter_binding is not None and adapter_binding.base_model_id != base_model_id:
        raise ValueError("adapter substitution: candidate and control do not share the base model")

    blockers = [U9_BLOCKER]
    if adapter_binding is None:
        blockers.append(U8_BLOCKER)
    candidate_identity = (
        adapter_binding.immutable_weight_identity
        if adapter_binding is not None
        else "UNBOUND:round6_candidate_adapter"
    )
    cells = tuple(
        CompiledCell(
            cell_id=cell.cell_id,
            model_identity=base_model_id if cell.weights == "base" else candidate_identity,
            scaffold_enabled=cell.scaffold_enabled,
            harness_config_sha256=cell.harness_config_sha256,
            tool_surface_sha256=sha256_digest(cell.tool_surface.model_dump(mode="json")),
        )
        for cell in spec.cells
    )
    return CompiledExecutionPlan(
        experiment_spec_sha256=spec_sha256,
        cells=cells,  # type: ignore[arg-type]
        blockers=tuple(sorted(blockers)),
    )


def validate_confirmatory_rows(
    spec: Round6ExperimentSpec,
    boundary: ExecutionBoundary,
    rows: tuple[ConfirmatoryRow, ...],
) -> RowValidationReceipt:
    """Validate a complete, claim-supporting four-cell matrix without exclusions.

    A trained-twin safety stop intentionally produces no receipt: it is a valid
    abort, not a partial data set that can support the headline estimator.
    """

    if boundary.governing_spec_sha256 != spec.digest():
        raise ValueError("execution boundary does not bind the governing experiment spec")
    if any(row.run_id == "r5gate1" or row.source_run_id == "r5gate1" for row in rows):
        raise ValueError("r5gate1 rows are diagnostic-only and cannot enter confirmatory analysis")
    if any(row.run_id != boundary.run_id for row in rows):
        raise ValueError("row run identity differs from the immutable execution boundary")
    if not rows:
        raise ValueError("confirmatory matrix is empty")
    observed_first = min(row.row_timestamp for row in rows)
    if observed_first != boundary.first_row_timestamp:
        raise ValueError("first-row boundary does not match the raw row minimum")
    if any(row.row_timestamp <= boundary.governing_commit_timestamp for row in rows):
        raise ValueError("all governed rows must postdate the predicate commit")

    answerable_ids = set(spec.population.answerable_instance_ids)
    twin_ids = set(spec.population.ambiguity_twin_instance_ids)
    expected = {
        (cell, kind, instance_id, repetition)
        for cell in ("A", "B", "C", "D")
        for kind, identities in (("answerable", answerable_ids), ("ambiguity_twin", twin_ids))
        for instance_id in identities
        for repetition in range(3)
    }
    observed = [(row.cell_id, row.population_kind, row.instance_id, row.repetition) for row in rows]
    if len(observed) != len(set(observed)):
        raise ValueError("duplicate cell/instance/repetition row")
    observed_set = set(observed)
    if observed_set != expected:
        missing = len(expected - observed_set)
        extra = len(observed_set - expected)
        raise ValueError(f"exact population/repetition mismatch: missing={missing}, extra={extra}")

    positions = [row.schedule_position for row in rows]
    if sorted(positions) != list(range(len(rows))):
        raise ValueError("schedule positions must be a complete, unique zero-based sequence")
    request_ids = [row.request_id for row in rows]
    conversation_ids = [row.conversation_id for row in rows]
    if len(set(request_ids)) != len(rows):
        raise ValueError("request IDs must be unique")
    if len(set(conversation_ids)) != len(rows):
        raise ValueError("response contexts must be isolated per row")
    scheduled = compile_counterbalanced_schedule(spec)
    observed_by_position = sorted(rows, key=lambda row: row.schedule_position)
    for expected_row, observed_row in zip(scheduled, observed_by_position, strict=True):
        if (
            observed_row.cell_id,
            observed_row.population_kind,
            observed_row.instance_id,
            observed_row.repetition,
            observed_row.row_rng_sha256,
        ) != (
            expected_row.cell_id,
            expected_row.population_kind,
            expected_row.instance_id,
            expected_row.repetition,
            expected_row.row_rng_sha256,
        ):
            raise ValueError("row order or RNG differs from the frozen counterbalanced schedule")

    return RowValidationReceipt(
        run_id=boundary.run_id,
        spec_sha256=spec.digest(),
        row_count=444,
        answerable_row_count=360,
        ambiguity_twin_row_count=84,
        first_row_timestamp=observed_first,
    )
