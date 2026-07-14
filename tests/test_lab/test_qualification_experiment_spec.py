"""Adversarial tests for the frozen U7 Round-6 experiment compiler."""

from __future__ import annotations

import copy
import json

import pytest
from pydantic import ValidationError

from lab.qualification.experiment_spec import (
    BASE_MODEL_ID,
    ROUND6_PAIRWISE_RETRY_HASH,
    ROUND6_PAIRWISE_SCAFFOLD_RETRY_HASH,
    U8_BLOCKER,
    U9_BLOCKER,
    AdapterBinding,
    ClaimLicense,
    ConfirmatoryRow,
    ContrastContract,
    EndpointContract,
    ExecutionBoundary,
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
    SpendContract,
    ToolSurfaceContract,
    compile_counterbalanced_schedule,
    compile_round6_plan,
    load_frozen_confirmatory_instances,
    validate_confirmatory_rows,
)


def _surface(seed: str = "a") -> ToolSurfaceContract:
    return ToolSurfaceContract(
        tool_schema_sha256=seed * 64,
        observation_encoding_sha256="b" * 64,
        harness_apparatus_sha256="c" * 64,
        max_turns=8,
        timeout_seconds=180,
    )


def _contrasts() -> tuple[ContrastContract, ...]:
    rows = (
        ("candidate_with_scaffold_vs_base_with_scaffold", "D", "B", "primary", True),
        ("base_scaffold_effect", "B", "A", "secondary", True),
        ("candidate_scaffold_effect", "D", "C", "secondary", True),
        ("candidate_without_scaffold_vs_base_without_scaffold", "C", "A", "secondary", True),
        ("weights_by_scaffold_interaction", "D", "B", "secondary", False),
    )
    return tuple(
        ContrastContract(
            name=name,
            treatment_cell=treatment,
            control_cell=control,
            role=role,
            isolated_effect=isolated,
        )
        for name, treatment, control, role, isolated in rows
    )


def _spec() -> Round6ExperimentSpec:
    surface = _surface()

    def pin(name: str, digest: str) -> IdentityPin:
        return IdentityPin(path=name, sha256=digest * 64, size_bytes=1)

    return Round6ExperimentSpec(
        population=PopulationContract(
            instance_inventory=pin("instances.json", "1"),
            prompt_inventory=pin("prompts.json", "2"),
            dataset_snapshot=pin("dataset.json", "3"),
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
        exposure=ExposureContract(),
        randomization=RandomizationContract(seed=8675309, schedule=pin("schedule.json", "4")),
        retry_stopping=RetryStoppingContract(),
        spend=SpendContract(),
        incidents=IncidentContract(),
        multiplicity=MultiplicityContract(),
        interleaving_cache=InterleavingCacheContract(),
        claim_license=ClaimLicense(),
    )


def _binding(**changes: object) -> AdapterBinding:
    values: dict[str, object] = {
        "adapter_id": "r6-interleaved-candidate-v1",
        "base_model_id": BASE_MODEL_ID,
        "immutable_weight_identity": "tinker://weights/r6-candidate/immutable-v1",
        "lineage_manifest_sha256": "d" * 64,
        "exposure_audit_sha256": "e" * 64,
    }
    values.update(changes)
    return AdapterBinding(**values)


def _mutate(model: Round6ExperimentSpec, path: tuple[str | int, ...], value: object) -> dict:
    payload = copy.deepcopy(model.model_dump())
    cursor: object = payload
    for key in path[:-1]:
        cursor = cursor[key]  # type: ignore[index]
    cursor[path[-1]] = value  # type: ignore[index]
    return payload


def _boundary(spec: Round6ExperimentSpec, **changes: object) -> ExecutionBoundary:
    values: dict[str, object] = {
        "run_id": "r6gate0",
        "governing_commit_sha": "a" * 40,
        "governing_spec_sha256": spec.digest(),
        "governing_commit_timestamp": "2026-07-13T12:00:00Z",
        "first_row_timestamp": "2026-07-13T12:01:00Z",
    }
    values.update(changes)
    return ExecutionBoundary(**values)


def _rows(spec: Round6ExperimentSpec) -> tuple[ConfirmatoryRow, ...]:
    return tuple(
        ConfirmatoryRow(
            run_id="r6gate0",
            request_id=f"request-{item.schedule_position}",
            conversation_id=f"conversation-{item.schedule_position}",
            cell_id=item.cell_id,
            population_kind=item.population_kind,
            instance_id=item.instance_id,
            repetition=item.repetition,
            schedule_position=item.schedule_position,
            row_rng_sha256=item.row_rng_sha256,
            row_timestamp="2026-07-13T12:01:00Z",
        )
        for item in compile_counterbalanced_schedule(spec)
    )


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("population", "statistical_unit"), "rollout"),
        (("population", "pairing_keys"), ["instance_id", "family"]),
        (("population", "family_pooling_permitted"), True),
        (("endpoint", "family_pooling_permitted"), True),
        (("historical_evidence", "statistical_weight"), 1),
        (("historical_evidence", "confirmatory_row_use_permitted"), True),
        (("exposure", "training_exposure_manifest_required"), False),
        (("retry_stopping", "favorable_efficacy_stopping_permitted"), True),
        (("retry_stopping", "selective_row_retry_permitted"), True),
        (("spend", "provider_calls_authorized"), True),
        (("incidents", "post_hoc_exclusions_permitted"), True),
        (("multiplicity", "secondary_adjustment"), "none"),
        (("interleaving_cache", "response_reuse_permitted"), True),
        (("claim_license", "treatment_cell"), "A"),
    ],
)
def test_contract_rejects_semantic_mutations(path, value):
    with pytest.raises(ValidationError):
        Round6ExperimentSpec.model_validate(_mutate(_spec(), path, value))


def test_contract_rejects_population_identity_or_tool_surface_asymmetry():
    payload = _mutate(_spec(), ("population", "answerable_instance_ids"), ("one",) * 30)
    with pytest.raises(ValidationError, match="identities"):
        Round6ExperimentSpec.model_validate(payload)
    payload = _mutate(_spec(), ("cells", 3, "tool_surface", "tool_schema_sha256"), "f" * 64)
    with pytest.raises(ValidationError, match="identical product tool surface"):
        Round6ExperimentSpec.model_validate(payload)


def test_missing_adapter_is_deterministic_draft_with_exact_u8_u9_blockers():
    spec = _spec()
    first = compile_round6_plan(spec, base_model_id=BASE_MODEL_ID)
    assert first == compile_round6_plan(spec, base_model_id=BASE_MODEL_ID)
    assert first.runnable is first.claim_eligible is False
    assert first.blockers == tuple(sorted((U8_BLOCKER, U9_BLOCKER)))


def test_binding_removes_only_u8_and_substitution_or_spec_drift_is_loud():
    spec = _spec()
    plan = compile_round6_plan(
        spec,
        base_model_id=BASE_MODEL_ID,
        adapter_binding=_binding(),
        expected_spec_sha256=spec.digest(),
    )
    assert plan.blockers == (U9_BLOCKER,)
    assert plan.runnable is False
    with pytest.raises(ValidationError, match="failed historical adapter"):
        _binding(adapter_id="r5sft0-ep2")
    with pytest.raises(ValueError, match="base model"):
        compile_round6_plan(spec, base_model_id="Qwen/Qwen3-4B")
    with pytest.raises(ValueError, match="adapter substitution"):
        compile_round6_plan(
            spec,
            base_model_id=BASE_MODEL_ID,
            adapter_binding=_binding(base_model_id="wrong"),
        )
    with pytest.raises(ValueError, match="spec drift"):
        compile_round6_plan(spec, base_model_id=BASE_MODEL_ID, expected_spec_sha256="0" * 64)


def test_complete_exact_rows_validate_but_remain_not_claim_eligible_at_u7():
    spec = _spec()
    receipt = validate_confirmatory_rows(spec, _boundary(spec), _rows(spec))
    assert receipt.row_count == 444
    assert receipt.answerable_row_count == 360
    assert receipt.ambiguity_twin_row_count == 84
    assert receipt.complete is True
    assert receipt.claim_eligible is False


def test_prompt_inventory_loader_materializes_exact_candidate_ids_and_rejects_substitution():
    spec = _spec()
    rows = []
    for is_refusal, identities in (
        (False, spec.population.answerable_instance_ids),
        (True, spec.population.ambiguity_twin_instance_ids),
    ):
        for candidate_id in identities:
            rows.append(
                {
                    "candidate_id": candidate_id,
                    "template_id": "lift.pairwise2_118house",
                    "is_refusal": is_refusal,
                    "grader": "refusal_correct" if is_refusal else "fields",
                    "prompt": f"prompt {candidate_id}",
                    "params": {
                        "person_a": None if is_refusal else "A",
                        "person_b": None if is_refusal else "B",
                        "congress": "118",
                        "chamber": "house",
                    },
                    "gold": "not_in_the_data"
                    if is_refusal
                    else {
                        "agreements": 1,
                        "shared_events": 1,
                    },
                    "refusal_reason": "person_ambiguous" if is_refusal else None,
                }
            )
    payload = json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()
    pin = IdentityPin(
        path="cas://prompt",
        sha256=__import__("hashlib").sha256(payload).hexdigest(),
        size_bytes=len(payload),
    )
    bound = spec.model_copy(
        update={"population": spec.population.model_copy(update={"prompt_inventory": pin})}
    )
    instances = load_frozen_confirmatory_instances(bound, payload)
    assert tuple(item.instance_id for item in instances) == tuple(
        sorted(
            (*spec.population.answerable_instance_ids, *spec.population.ambiguity_twin_instance_ids)
        )
    )
    moved = json.loads(payload)
    moved[0]["candidate_id"] = "substituted"
    moved_payload = json.dumps(moved, sort_keys=True, separators=(",", ":")).encode()
    with pytest.raises(ValueError, match="identity"):
        load_frozen_confirmatory_instances(bound, moved_payload)


@pytest.mark.parametrize("mutation", ["missing", "extra", "duplicate", "schedule", "rng"])
def test_row_validator_rejects_missing_extra_duplicate_or_schedule_mutations(mutation):
    spec = _spec()
    rows = list(_rows(spec))
    if mutation == "missing":
        rows.pop()
    elif mutation == "extra":
        payload = rows[-1].model_dump()
        payload.update(
            request_id="extra",
            conversation_id="extra",
            instance_id="not-selected",
            schedule_position=len(rows),
            row_rng_sha256="f" * 64,
        )
        rows.append(ConfirmatoryRow.model_validate(payload))
    elif mutation == "duplicate":
        payload = rows[-1].model_dump()
        payload.update(
            request_id="duplicate",
            conversation_id="duplicate",
            schedule_position=len(rows),
            row_rng_sha256="f" * 64,
        )
        rows.append(ConfirmatoryRow.model_validate(payload))
    elif mutation == "schedule":
        payload = rows[-1].model_dump()
        payload["schedule_position"] = 0
        rows[-1] = ConfirmatoryRow.model_validate(payload)
    else:
        payload = rows[-1].model_dump()
        payload["row_rng_sha256"] = "f" * 64
        rows[-1] = ConfirmatoryRow.model_validate(payload)
    with pytest.raises(ValueError, match="population|duplicate|schedule"):
        validate_confirmatory_rows(spec, _boundary(spec), tuple(rows))


def test_row_validator_rejects_historical_rows_boundary_drift_and_context_reuse():
    spec = _spec()
    rows = list(_rows(spec))
    payload = rows[0].model_dump()
    payload["run_id"] = "r5gate1"
    rows[0] = ConfirmatoryRow.model_validate(payload)
    with pytest.raises(ValueError, match="diagnostic-only"):
        validate_confirmatory_rows(spec, _boundary(spec), tuple(rows))

    with pytest.raises(ValueError, match="governing experiment spec"):
        validate_confirmatory_rows(
            spec, _boundary(spec, governing_spec_sha256="0" * 64), _rows(spec)
        )
    rows = list(_rows(spec))
    payload = rows[1].model_dump()
    payload["conversation_id"] = rows[0].conversation_id
    rows[1] = ConfirmatoryRow.model_validate(payload)
    with pytest.raises(ValueError, match="contexts"):
        validate_confirmatory_rows(spec, _boundary(spec), tuple(rows))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("statistical_unit", "rollout"),
        ("pairing_keys", ["instance_id", "family"]),
        ("resumed", True),
        ("replacement_row", True),
        ("partial_completion_observed", True),
        ("training_contamination_detected", True),
        ("apparatus_failure", True),
        ("accepted_ack_persistence_consistent", False),
        ("analysis_included", False),
        ("response_reused", True),
    ],
)
def test_row_schema_rejects_unit_pairing_resume_exposure_and_exclusion_mutations(field, value):
    payload = _rows(_spec())[0].model_dump()
    payload[field] = value
    with pytest.raises(ValidationError):
        ConfirmatoryRow.model_validate(payload)


def test_boundary_requires_predicates_before_first_row_and_exact_first_row():
    spec = _spec()
    with pytest.raises(ValidationError, match="predate"):
        _boundary(spec, governing_commit_timestamp="2026-07-13T12:01:00Z")
    with pytest.raises(ValueError, match="first-row"):
        validate_confirmatory_rows(
            spec, _boundary(spec, first_row_timestamp="2026-07-13T12:00:30Z"), _rows(spec)
        )


def test_models_are_strict_frozen_and_extra_forbidden():
    with pytest.raises(ValidationError):
        Round6ExperimentSpec(**_spec().model_dump(mode="json"), hidden_override=True)
    with pytest.raises(ValidationError):
        AdapterBinding(**_binding().model_dump(mode="json"), hidden_override=True)
