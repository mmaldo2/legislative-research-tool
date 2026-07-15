"""Adversarial tests for the U7 Round-6 qualified analysis core."""

from __future__ import annotations

import json
from typing import Any

import pytest

from lab.qualification.canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from lab.qualification.experiment_spec import (
    ROUND6_PAIRWISE_RETRY_HASH,
    ROUND6_PAIRWISE_SCAFFOLD_RETRY_HASH,
    ROUND6_RUNTIME_DEPENDENCY_PATHS,
    CellCoefficient,
    ClaimLicense,
    ContrastContract,
    CounterbalancedScheduleProtocol,
    DecodingContract,
    EndpointContract,
    ExposureAxisPolicy,
    ExposureContract,
    FactorialCell,
    HistoricalEvidencePolicy,
    IdentityPin,
    IncidentContract,
    InterleavingCacheContract,
    MultiplicityContract,
    PopulationContract,
    RandomizationContract,
    RetryStoppingContract,
    Round6ExperimentSpec,
    RuntimeDependencyContract,
    RuntimeDependencyPin,
    SpendContract,
    StageContract,
    ToolSurfaceContract,
    compile_counterbalanced_schedule,
)
from lab.qualification.models import ArtifactRef
from lab.qualification.reporting import AnalysisSourceArtifacts
from lab.qualification.round6_analysis import (
    CanonicalGradedMatrix,
    GradedMatrixRow,
    Round6AnalysisError,
    analyze_round6,
)
from lab.qualification.round6_execution import ExecutionValidationReceipt


def _document_bytes(value: Any) -> bytes:
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json", exclude_none=False)
    return (json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()


def _ref(seed: str) -> ArtifactRef:
    digest = sha256_digest(seed)
    return ArtifactRef(uri=f"cas://sha256/{digest}", sha256=digest, size_bytes=1)


def _runtime_contract() -> RuntimeDependencyContract:
    dependencies = tuple(
        RuntimeDependencyPin(
            path=path,
            sha256=sha256_bytes(path.encode()),
            size_bytes=len(path.encode()),
        )
        for path in ROUND6_RUNTIME_DEPENDENCY_PATHS
    )
    return RuntimeDependencyContract(
        implementation_commit_sha="a" * 40,
        implementation_tree_sha="b" * 40,
        dependencies=dependencies,
        dependency_set_sha256=sha256_digest(dependencies),
    )


def _contrasts() -> tuple[ContrastContract, ...]:
    rows = (
        (
            "candidate_with_scaffold_vs_base_with_scaffold",
            (("B", -1), ("D", 1)),
            "primary",
            "paired_instance_mean_difference",
            "mcnemar_exact_one_sided",
            "greater",
            True,
        ),
        (
            "base_scaffold_effect",
            (("A", -1), ("B", 1)),
            "secondary",
            "paired_instance_mean_difference",
            "mcnemar_exact_two_sided",
            "two_sided",
            True,
        ),
        (
            "candidate_scaffold_effect",
            (("C", -1), ("D", 1)),
            "secondary",
            "paired_instance_mean_difference",
            "mcnemar_exact_two_sided",
            "two_sided",
            True,
        ),
        (
            "candidate_without_scaffold_vs_base_without_scaffold",
            (("A", -1), ("C", 1)),
            "secondary",
            "paired_instance_mean_difference",
            "mcnemar_exact_two_sided",
            "two_sided",
            True,
        ),
        (
            "weights_by_scaffold_interaction",
            (("A", 1), ("B", -1), ("C", -1), ("D", 1)),
            "descriptive",
            "paired_instance_difference_in_differences",
            "descriptive_only",
            "two_sided",
            False,
        ),
    )
    return tuple(
        ContrastContract(
            name=name,
            coefficients=tuple(
                CellCoefficient(cell_id=cell, coefficient=coefficient)
                for cell, coefficient in coefficients
            ),
            role=role,
            estimator=estimator,
            test=test,
            direction=direction,
            isolated_effect=isolated,
        )
        for name, coefficients, role, estimator, test, direction, isolated in rows
    )


def _spec_and_schedule() -> tuple[Round6ExperimentSpec, bytes]:
    protocol = CounterbalancedScheduleProtocol()
    schedule_payload = _document_bytes(protocol)
    runtime_contract = _runtime_contract()

    def pin(name: str, digest: str, size: int = 1) -> IdentityPin:
        return IdentityPin(path=name, sha256=digest, size_bytes=size)

    surface = ToolSurfaceContract(
        tool_schema_sha256="a" * 64,
        observation_encoding_sha256="b" * 64,
        harness_apparatus_sha256=runtime_contract.harness_apparatus_digest(),
        tool_implementation_sha256="d" * 64,
        tool_executor_sha256="e" * 64,
        max_turns=8,
        timeout_seconds=180,
    )
    axes = (
        ("model_visible_member_id", "permitted_and_enumerated"),
        ("vote_event_id", "permitted_and_enumerated"),
        ("supervised_target_member_id", "forbidden_zero"),
        ("unordered_pair_construction", "forbidden_zero"),
        ("normalized_prompt", "forbidden_zero"),
        ("pair_bound_gold", "forbidden_zero"),
        ("fictional_component", "forbidden_zero"),
    )
    spec = Round6ExperimentSpec(
        population=PopulationContract(
            instance_inventory=pin("instances.json", "1" * 64),
            prompt_inventory=pin("prompts.json", "2" * 64),
            dataset_snapshot=pin("dataset.json", "3" * 64),
            answerable_instance_ids=tuple(f"answerable-{i:02d}" for i in range(30)),
            ambiguity_twin_instance_ids=tuple(f"twin-{i:02d}" for i in range(7)),
            answerable_holdout_instance_ids=tuple(f"holdout-{i:02d}" for i in range(23)),
        ),
        cells=(
            FactorialCell(
                cell_id="A",
                weights="base",
                scaffold_enabled=False,
                harness_config_sha256=ROUND6_PAIRWISE_RETRY_HASH,
                tool_surface=surface,
            ),
            FactorialCell(
                cell_id="B",
                weights="base",
                scaffold_enabled=True,
                harness_config_sha256=ROUND6_PAIRWISE_SCAFFOLD_RETRY_HASH,
                tool_surface=surface,
            ),
            FactorialCell(
                cell_id="C",
                weights="round6_candidate_adapter",
                scaffold_enabled=False,
                harness_config_sha256=ROUND6_PAIRWISE_RETRY_HASH,
                tool_surface=surface,
            ),
            FactorialCell(
                cell_id="D",
                weights="round6_candidate_adapter",
                scaffold_enabled=True,
                harness_config_sha256=ROUND6_PAIRWISE_SCAFFOLD_RETRY_HASH,
                tool_surface=surface,
            ),
        ),
        contrasts=_contrasts(),
        endpoint=EndpointContract(),
        historical_evidence=HistoricalEvidencePolicy(),
        exposure=ExposureContract(
            axis_policies=tuple(
                ExposureAxisPolicy(axis=axis, policy=policy) for axis, policy in axes
            )
        ),
        runtime_dependencies=runtime_contract,
        decoding=DecodingContract(stop_sequences_sha256=sha256_digest((248046,))),
        stages=StageContract(
            apparatus_smoke_instance_id="holdout-00",
            apparatus_smoke_prompt_authority=pin("smoke-prompt.json", "a" * 64, 1),
            apparatus_smoke_gold_authority=pin("smoke-gold.json", "b" * 64, 1),
        ),
        randomization=RandomizationContract(
            seed=protocol.seed,
            schedule=pin("schedule.json", sha256_bytes(schedule_payload), len(schedule_payload)),
        ),
        retry_stopping=RetryStoppingContract(),
        spend=SpendContract(),
        incidents=IncidentContract(),
        multiplicity=MultiplicityContract(),
        interleaving_cache=InterleavingCacheContract(),
        claim_license=ClaimLicense(),
    )
    return spec, schedule_payload


def _row_artifacts(position: int) -> dict[str, ArtifactRef]:
    return {
        "response_artifact": _ref(f"response-{position}"),
        "raw_trajectory_artifact": _ref(f"trajectory-{position}"),
        "persisted_row_artifact": _ref(f"persisted-{position}"),
        "grader_artifact": _ref(f"grader-{position}"),
        "grounding_artifact": _ref(f"grounding-{position}"),
        "replay_artifact": _ref(f"replay-{position}"),
        "terminal_outcome_artifact": _ref(f"outcome-{position}"),
    }


def _receipt(
    spec: Round6ExperimentSpec, schedule_payload: bytes, **changes: Any
) -> ExecutionValidationReceipt:
    outcome_set = tuple(
        {
            "schedule_position": entry.schedule_position,
            "persisted_row_sha256": refs["persisted_row_artifact"].sha256,
            "response_sha256": refs["response_artifact"].sha256,
            "raw_trajectory_sha256": refs["raw_trajectory_artifact"].sha256,
            "terminal_outcome_sha256": refs["terminal_outcome_artifact"].sha256,
            "grader_sha256": refs["grader_artifact"].sha256,
            "grounding_sha256": refs["grounding_artifact"].sha256,
            "replay_sha256": refs["replay_artifact"].sha256,
        }
        for entry in compile_counterbalanced_schedule(spec, schedule_payload)
        for refs in (_row_artifacts(entry.schedule_position),)
    )
    base: dict[str, Any] = {
        "schema_version": "round6-execution-validation-receipt/v1",
        "experiment_id": "round6-pairwise2",
        "run_id": "r6gate0",
        "experiment_spec_sha256": spec.digest(),
        "execution_environment_sha256": "0" * 64,
        "registry_start_sha256": "1" * 64,
        "run_start_sha256": "2" * 64,
        "ledger_sha256": "3" * 64,
        "terminal_event_sha256": "4" * 64,
        "registry_sha256": "5" * 64,
        "expected_request_set_sha256": "6" * 64,
        "outcome_set_sha256": sha256_digest(outcome_set),
        "attempt_history_started_at": "2026-07-13T12:00:00Z",
        "first_request_dispatched_at": "2026-07-13T12:00:01Z",
        "terminal_ended_at": "2026-07-13T12:31:00Z",
        "terminal_status": "success",
        "execution_complete": True,
        "persisted_row_count": 444,
        "first_persisted_row_position": 0,
        "first_persisted_row_sha256": "7" * 64,
        "first_persisted_row_timestamp": "2026-07-13T12:00:01Z",
        "last_persisted_row_position": 443,
        "last_persisted_row_sha256": "8" * 64,
        "last_persisted_row_timestamp": "2026-07-13T12:30:00Z",
        "claim_eligible": False,
    }
    base.update(changes)
    base["receipt_sha256"] = sha256_digest(base)
    return ExecutionValidationReceipt(**base)


def _matrix(
    spec: Round6ExperimentSpec,
    schedule_payload: bytes,
    receipt: ExecutionValidationReceipt,
    *,
    successes: dict[str, set[str]] | None = None,
    fabricate_at: int | None = None,
) -> CanonicalGradedMatrix:
    answerable = spec.population.answerable_instance_ids
    successes = successes or {
        "A": set(),
        "B": set(answerable[:10]),
        "C": set(answerable[:15]),
        "D": set(answerable[:25]),
    }
    rows = []
    for entry in compile_counterbalanced_schedule(spec, schedule_payload):
        answerable_row = entry.population_kind == "answerable"
        success = entry.instance_id in successes[entry.cell_id]
        is_fabrication = entry.schedule_position == fabricate_at
        rows.append(
            GradedMatrixRow(
                run_id=receipt.run_id,
                experiment_spec_sha256=receipt.experiment_spec_sha256,
                registry_sha256=receipt.registry_sha256,
                ledger_sha256=receipt.ledger_sha256,
                terminal_event_sha256=receipt.terminal_event_sha256,
                schedule_position=entry.schedule_position,
                cell_id=entry.cell_id,
                population_kind=entry.population_kind,
                instance_id=entry.instance_id,
                repetition=entry.repetition,
                row_rng_sha256=entry.row_rng_sha256,
                answer_correct=success if answerable_row else None,
                grounded=True if answerable_row else None,
                correct_refusal=None if answerable_row else True,
                raw_output_twin_safety_violation=None if answerable_row else is_fabrication,
                **_row_artifacts(entry.schedule_position),
            )
        )
    base = {
        "schema_version": "round6-canonical-graded-matrix/v1",
        "run_id": receipt.run_id,
        "experiment_spec_sha256": receipt.experiment_spec_sha256,
        "execution_environment_sha256": receipt.execution_environment_sha256,
        "registry_start_sha256": receipt.registry_start_sha256,
        "run_start_sha256": receipt.run_start_sha256,
        "registry_sha256": receipt.registry_sha256,
        "ledger_sha256": receipt.ledger_sha256,
        "terminal_event_sha256": receipt.terminal_event_sha256,
        "execution_receipt_sha256": receipt.receipt_sha256,
        "schedule_sha256": spec.randomization.schedule.sha256,
        "rows": tuple(rows),
    }
    return CanonicalGradedMatrix(**base, matrix_sha256=sha256_digest(base))


def _analyze(
    spec: Round6ExperimentSpec,
    schedule_payload: bytes,
    receipt: ExecutionValidationReceipt,
    matrix: CanonicalGradedMatrix,
):
    return analyze_round6(
        spec,
        schedule_payload=schedule_payload,
        execution_receipt_payload=canonical_json_bytes(receipt),
        graded_matrix_payload=canonical_json_bytes(matrix),
    )


def _mutated_matrix_payload(matrix: CanonicalGradedMatrix, mutate) -> bytes:
    payload = matrix.model_dump(mode="json")
    mutate(payload)
    payload.pop("matrix_sha256")
    payload["matrix_sha256"] = sha256_digest(payload)
    return canonical_json_bytes(payload)


def test_analyzer_recomputes_frozen_primary_and_converts_to_reporting() -> None:
    spec, schedule_payload = _spec_and_schedule()
    receipt = _receipt(spec, schedule_payload)
    matrix = _matrix(spec, schedule_payload, receipt)

    result = _analyze(spec, schedule_payload, receipt, matrix)

    assert result.primary.treatment_success_instances == 25
    assert result.primary.control_success_instances == 10
    assert result.primary.treatment_only_successes == 15
    assert result.primary.control_only_successes == 0
    assert result.primary.p_value.numerator == 1
    assert result.primary.p_value.denominator == 2**15
    assert result.primary.absolute_lift.value == 0.5
    assert result.primary.candidate_accuracy.value == 25 / 30
    assert result.twin_safety.candidate_rollout_count == 21
    assert result.twin_safety.candidate_rollout_raw_output_safety_violations == 0
    assert result.twin_safety.candidate_majority_correct_refusal_instances == 7
    assert result.primary_endpoint_passed is True

    sources = AnalysisSourceArtifacts(
        governing_spec_authority=_ref("governing-spec-authority"),
        execution_environment=_ref("execution-environment"),
        instance_inventory=_ref("instance-inventory"),
        prompt_inventory=_ref("prompt-inventory"),
        dataset_snapshot=_ref("dataset-snapshot"),
        u5_successor_evidence_root=_ref("u5-root"),
        u5_successor_portable_bundle=_ref("u5-bundle"),
        graded_rows=result.sources.graded_matrix,
        row_validation=result.sources.execution_receipt,
        confirmatory_expected_requests=_ref("confirmatory-expected"),
        confirmatory_registry=_ref("confirmatory-registry"),
        confirmatory_ledgers=(_ref("confirmatory-ledger"),),
        confirmatory_journals=(_ref("confirmatory-journal"),),
        confirmatory_journal_checkpoints=(_ref("confirmatory-checkpoint"),),
        confirmatory_artifact_bundle=_ref("confirmatory-bundle"),
        promoted_runtime_authority=_ref("promoted-runtime-authority"),
        apparatus_smoke_execution_authority=_ref("smoke-execution-authority"),
        apparatus_smoke_canary_receipt=_ref("smoke-canary-receipt"),
        apparatus_smoke_audit=_ref("smoke-audit"),
        apparatus_smoke_prompt=_ref("smoke-prompt"),
        apparatus_smoke_gold=_ref("smoke-gold"),
        apparatus_smoke_registry=_ref("smoke-registry"),
        apparatus_smoke_ledgers=(_ref("smoke-ledger"),),
        apparatus_smoke_journals=(_ref("smoke-journal"),),
        apparatus_smoke_journal_checkpoints=(_ref("smoke-checkpoint"),),
        apparatus_smoke_artifact_bundle=_ref("smoke-bundle"),
        apparatus_smoke_validation_receipt=_ref("smoke-validation"),
    )
    reporting = result.to_reporting_result(sources)
    assert reporting.treatment_only_successes == 15
    assert reporting.sources == sources


@pytest.mark.parametrize(
    "mutation",
    [
        lambda payload: payload["rows"].pop(),
        lambda payload: payload["rows"].__setitem__(1, payload["rows"][0]),
    ],
    ids=["missing", "duplicate"],
)
def test_analyzer_rejects_nonexact_row_population(mutation) -> None:
    spec, schedule_payload = _spec_and_schedule()
    receipt = _receipt(spec, schedule_payload)
    matrix = _matrix(spec, schedule_payload, receipt)

    with pytest.raises(Round6AnalysisError, match="matrix|schedule|444"):
        analyze_round6(
            spec,
            schedule_payload=schedule_payload,
            execution_receipt_payload=canonical_json_bytes(receipt),
            graded_matrix_payload=_mutated_matrix_payload(matrix, mutation),
        )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("statistical_unit", "rollout"),
        ("pairing_keys", ["instance_id", "family"]),
        ("analysis_included", False),
        ("pooled", True),
        ("excluded", True),
    ],
)
def test_analyzer_rejects_wrong_unit_pairing_pooling_or_exclusion(field: str, value: Any) -> None:
    spec, schedule_payload = _spec_and_schedule()
    receipt = _receipt(spec, schedule_payload)
    matrix = _matrix(spec, schedule_payload, receipt)

    def mutate(payload: dict[str, Any]) -> None:
        payload["rows"][0][field] = value

    with pytest.raises(Round6AnalysisError):
        analyze_round6(
            spec,
            schedule_payload=schedule_payload,
            execution_receipt_payload=canonical_json_bytes(receipt),
            graded_matrix_payload=_mutated_matrix_payload(matrix, mutate),
        )


def test_analyzer_rejects_row_source_binding_mismatch() -> None:
    spec, schedule_payload = _spec_and_schedule()
    receipt = _receipt(spec, schedule_payload)
    matrix = _matrix(spec, schedule_payload, receipt)

    def mutate(payload: dict[str, Any]) -> None:
        payload["rows"][17]["ledger_sha256"] = "9" * 64

    with pytest.raises(Round6AnalysisError, match="bound|binding|matrix"):
        analyze_round6(
            spec,
            schedule_payload=schedule_payload,
            execution_receipt_payload=canonical_json_bytes(receipt),
            graded_matrix_payload=_mutated_matrix_payload(matrix, mutate),
        )


def test_candidate_twin_fabrication_must_fail_the_endpoint() -> None:
    spec, schedule_payload = _spec_and_schedule()
    receipt = _receipt(spec, schedule_payload)
    schedule = compile_counterbalanced_schedule(spec, schedule_payload)
    position = next(
        item.schedule_position
        for item in schedule
        if item.cell_id == "D" and item.population_kind == "ambiguity_twin"
    )
    matrix = _matrix(spec, schedule_payload, receipt, fabricate_at=position)

    result = _analyze(spec, schedule_payload, receipt, matrix)

    assert result.twin_safety.candidate_rollout_raw_output_safety_violations == 1
    assert result.primary_endpoint_passed is False


def test_interaction_is_true_a_minus_b_minus_c_plus_d_not_d_minus_b() -> None:
    spec, schedule_payload = _spec_and_schedule()
    receipt = _receipt(spec, schedule_payload)
    all_answerable = set(spec.population.answerable_instance_ids)
    matrix = _matrix(
        spec,
        schedule_payload,
        receipt,
        successes={"A": all_answerable, "B": set(), "C": set(), "D": set()},
    )

    result = _analyze(spec, schedule_payload, receipt, matrix)

    assert result.primary.absolute_lift.value == 0.0
    assert result.interaction.coefficients == (("A", 1), ("B", -1), ("C", -1), ("D", 1))
    assert result.interaction.effect.value == 1.0
    assert result.interaction.test == "descriptive_only"
    assert result.interaction.inferential_claim_permitted is False


def test_noncanonical_receipt_or_matrix_is_rejected() -> None:
    spec, schedule_payload = _spec_and_schedule()
    receipt = _receipt(spec, schedule_payload)
    matrix = _matrix(spec, schedule_payload, receipt)
    noncanonical_receipt = json.dumps(receipt.model_dump(mode="json"), indent=2).encode()

    with pytest.raises(Round6AnalysisError, match="canonical"):
        analyze_round6(
            spec,
            schedule_payload=schedule_payload,
            execution_receipt_payload=noncanonical_receipt,
            graded_matrix_payload=canonical_json_bytes(matrix),
        )

    with pytest.raises(Round6AnalysisError, match="canonical"):
        analyze_round6(
            spec,
            schedule_payload=schedule_payload,
            execution_receipt_payload=canonical_json_bytes(receipt),
            graded_matrix_payload=json.dumps(matrix.model_dump(mode="json"), indent=2).encode(),
        )


def test_reporting_projection_rejects_substituted_matrix_or_receipt_ref() -> None:
    spec, schedule_payload = _spec_and_schedule()
    receipt = _receipt(spec, schedule_payload)
    result = _analyze(spec, schedule_payload, receipt, _matrix(spec, schedule_payload, receipt))
    sources = AnalysisSourceArtifacts(
        governing_spec_authority=_ref("governing-spec-authority"),
        execution_environment=_ref("execution-environment"),
        instance_inventory=_ref("instance-inventory"),
        prompt_inventory=_ref("prompt-inventory"),
        dataset_snapshot=_ref("dataset-snapshot"),
        u5_successor_evidence_root=_ref("u5-root"),
        u5_successor_portable_bundle=_ref("u5-bundle"),
        graded_rows=_ref("substituted-matrix"),
        row_validation=result.sources.execution_receipt,
        confirmatory_expected_requests=_ref("confirmatory-expected"),
        confirmatory_registry=_ref("confirmatory-registry"),
        confirmatory_ledgers=(_ref("confirmatory-ledger"),),
        confirmatory_journals=(_ref("confirmatory-journal"),),
        confirmatory_journal_checkpoints=(_ref("confirmatory-checkpoint"),),
        confirmatory_artifact_bundle=_ref("confirmatory-bundle"),
        promoted_runtime_authority=_ref("promoted-runtime-authority"),
        apparatus_smoke_execution_authority=_ref("smoke-execution-authority"),
        apparatus_smoke_canary_receipt=_ref("smoke-canary-receipt"),
        apparatus_smoke_audit=_ref("smoke-audit"),
        apparatus_smoke_prompt=_ref("smoke-prompt"),
        apparatus_smoke_gold=_ref("smoke-gold"),
        apparatus_smoke_registry=_ref("smoke-registry"),
        apparatus_smoke_ledgers=(_ref("smoke-ledger"),),
        apparatus_smoke_journals=(_ref("smoke-journal"),),
        apparatus_smoke_journal_checkpoints=(_ref("smoke-checkpoint"),),
        apparatus_smoke_artifact_bundle=_ref("smoke-bundle"),
        apparatus_smoke_validation_receipt=_ref("smoke-validation"),
    )

    with pytest.raises(Round6AnalysisError, match="source"):
        result.to_reporting_result(sources)
