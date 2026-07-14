from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from lab.qualification import reporting
from lab.qualification.admission import AdmissionDeniedError, AdmissionPurpose
from lab.qualification.canonical import sha256_bytes, sha256_digest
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
    ExecutionEnvironmentClosure,
    ExposureAxisPolicy,
    ExposureContract,
    ExternalRuntimeBinding,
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
)
from lab.qualification.models import ArtifactRef, ExecutionMode
from lab.qualification.reporting import (
    AnalysisSourceArtifacts,
    ApparatusSmokePassEvidence,
    ClaimEligibilityReceipt,
    QualifiedPassEvidence,
    Round6AnalyzerResult,
    artifact_ref_for_path,
    canonical_authority_bytes,
    issue_claim_eligibility_receipt,
    verify_claim_eligibility_receipt,
)
from lab.qualification.round6_execution import ExecutionValidationReceipt

RUN_ID = "r6-qualified"
SPEC = "a" * 64
ANALYSIS_DIGEST = "c" * 64
EXPERIMENT_ID = "round6-pairwise2"
_UNSET = object()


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


def _external(kind: str, logical_id: str, marker: str) -> ExternalRuntimeBinding:
    return ExternalRuntimeBinding(
        kind=kind,
        logical_id=logical_id,
        immutable_identity_sha256=marker * 64,
        evidence=ArtifactRef(uri=f"evidence/{kind}.json", sha256=marker * 64, size_bytes=1),
        observed_at="2026-07-13T11:58:00Z",
    )


def _environment(spec: Round6ExperimentSpec) -> ExecutionEnvironmentClosure:
    values = {
        "schema_version": "round6-execution-environment/u7r2",
        "experiment_spec_sha256": spec.digest(),
        "governing_spec_commit_sha": "1" * 40,
        "governing_repository_tree_sha": "2" * 40,
        "executing_head_sha": "3" * 40,
        "executing_tree_sha": "4" * 40,
        "implementation_commit_sha": spec.runtime_dependencies.implementation_commit_sha,
        "runtime_dependency_set_sha256": spec.runtime_dependencies.dependency_set_sha256,
        "python_runtime": "CPython-3.12.0|win32|AMD64",
        "source_snapshot": ArtifactRef(
            uri="evidence/source.json",
            sha256=spec.population.dataset_snapshot.sha256,
            size_bytes=spec.population.dataset_snapshot.size_bytes,
        ),
        "base_model": _external("base_model_weights", spec.base_model_id, "4"),
        "backend_service": _external("backend_service", spec.backend_id, "5"),
        "database_schema": _external("database_schema", spec.database_schema_id, "6"),
        "adapter_binding_sha256": "7" * 64,
        "verified_at": "2026-07-13T11:58:01Z",
    }
    return ExecutionEnvironmentClosure(**values, closure_sha256=sha256_digest(values))


def _contrasts():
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
            "secondary",
            "paired_instance_difference_in_differences",
            "paired_sign_flip_exact_two_sided",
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


def _spec_and_schedule():
    protocol = CounterbalancedScheduleProtocol()
    schedule_payload = canonical_authority_bytes(protocol)

    def pin(name, digest, size=1):
        return IdentityPin(path=name, sha256=digest, size_bytes=size)

    surface = ToolSurfaceContract(
        tool_schema_sha256="a" * 64,
        observation_encoding_sha256="b" * 64,
        harness_apparatus_sha256="c" * 64,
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
        cells=tuple(
            FactorialCell(
                cell_id=cell,
                weights="base" if cell in {"A", "B"} else "round6_candidate_adapter",
                scaffold_enabled=cell in {"B", "D"},
                harness_config_sha256=(
                    ROUND6_PAIRWISE_SCAFFOLD_RETRY_HASH
                    if cell in {"B", "D"}
                    else ROUND6_PAIRWISE_RETRY_HASH
                ),
                tool_surface=surface,
            )
            for cell in ("A", "B", "C", "D")
        ),
        contrasts=_contrasts(),
        endpoint=EndpointContract(),
        historical_evidence=HistoricalEvidencePolicy(),
        exposure=ExposureContract(
            axis_policies=tuple(
                ExposureAxisPolicy(axis=axis, policy=policy) for axis, policy in axes
            )
        ),
        runtime_dependencies=_runtime_contract(),
        decoding=DecodingContract(stop_sequences_sha256="f" * 64),
        stages=StageContract(apparatus_smoke_instance_id="holdout-00"),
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


def _write_model(root, name, model):
    path = root / name
    payload = canonical_authority_bytes(model)
    path.write_bytes(payload)
    return path, artifact_ref_for_path(root, path, payload)


def _analysis_authority(
    tmp_path,
    monkeypatch,
    *,
    analyzer_updates=None,
    recomputed_updates=_UNSET,
    smoke_updates=None,
    source_payload_updates=None,
    receipt_changes=None,
):
    tmp_path.mkdir(parents=True, exist_ok=True)
    spec, canonical_schedule_payload = _spec_and_schedule()
    spec_hash = spec.digest()
    source_payload_updates = source_payload_updates or {}

    spec_payload = source_payload_updates.get("experiment_spec", canonical_authority_bytes(spec))
    spec_path = tmp_path / "experiment-spec.json"
    spec_path.write_bytes(spec_payload)
    spec_ref = artifact_ref_for_path(tmp_path, spec_path, spec_payload)

    schedule_payload = source_payload_updates.get("schedule", canonical_schedule_payload)
    schedule_path = tmp_path / "schedule.json"
    schedule_path.write_bytes(schedule_payload)
    schedule_ref = artifact_ref_for_path(tmp_path, schedule_path, schedule_payload)

    environment = _environment(spec)
    environment_path, environment_ref = _write_model(
        tmp_path, "execution-environment.json", environment
    )

    graded_path = tmp_path / "graded-rows.jsonl"
    canonical_graded_payload = b'{"matrix":"exact-canonical-graded-source"}\n'
    graded_payload = source_payload_updates.get("graded_rows", canonical_graded_payload)
    graded_path.write_bytes(graded_payload)
    graded_ref = artifact_ref_for_path(tmp_path, graded_path, graded_payload)

    execution_base = {
        "schema_version": "round6-execution-validation-receipt/v1",
        "experiment_id": EXPERIMENT_ID,
        "run_id": RUN_ID,
        "experiment_spec_sha256": spec_hash,
        "execution_environment_sha256": environment.closure_sha256,
        "registry_start_sha256": "1" * 64,
        "run_start_sha256": "2" * 64,
        "ledger_sha256": "3" * 64,
        "terminal_event_sha256": "4" * 64,
        "registry_sha256": "5" * 64,
        "expected_request_set_sha256": "6" * 64,
        "outcome_set_sha256": "7" * 64,
        "terminal_status": "success",
        "execution_complete": True,
        "persisted_row_count": 444,
        "first_persisted_row_position": 0,
        "first_persisted_row_sha256": "c" * 64,
        "first_persisted_row_timestamp": "2026-07-13T12:00:00Z",
        "last_persisted_row_position": 443,
        "last_persisted_row_sha256": "d" * 64,
        "last_persisted_row_timestamp": "2026-07-13T13:00:00Z",
        "claim_eligible": False,
    }
    expected_execution = ExecutionValidationReceipt(
        **execution_base,
        receipt_sha256=sha256_digest(execution_base),
    )
    execution_base.update(receipt_changes or {})
    execution_base.pop("receipt_sha256", None)
    execution = ExecutionValidationReceipt(
        **execution_base,
        receipt_sha256=sha256_digest(execution_base),
    )
    row_path, row_ref = _write_model(
        tmp_path,
        "row-validation.json",
        execution,
    )
    smoke_payload = {
        "schema_version": "round6-apparatus-smoke-pass/v1",
        "experiment_id": EXPERIMENT_ID,
        "smoke_run_id": "r6-apparatus-smoke",
        "experiment_spec_hash": spec_hash,
        "execution_environment_sha256": environment.closure_sha256,
        "completed_at": "2026-07-13T11:59:00Z",
        "statistical_weight": 0,
        "confirmatory_response_reuse_permitted": False,
        "authority_digest": "7" * 64,
        "passed": True,
    }
    smoke_payload.update(smoke_updates or {})
    smoke_path, smoke_ref = _write_model(
        tmp_path,
        "apparatus-smoke.json",
        ApparatusSmokePassEvidence(**smoke_payload),
    )
    refs = {}
    paths = {
        "experiment_spec": spec_path,
        "schedule": schedule_path,
        "execution_environment": environment_path,
        "graded_rows": graded_path,
        "row_validation": row_path,
        "apparatus_smoke": smoke_path,
    }
    for kind, digest_character in zip(
        ("replay", "health", "u8_lineage", "u9_approval"), "89ab", strict=True
    ):
        subject = graded_ref.sha256 if kind in {"replay", "health"} else spec_hash
        path, ref = _write_model(
            tmp_path,
            f"{kind}.json",
            QualifiedPassEvidence(
                schema_version="round6-qualified-pass-evidence/v1",
                evidence_kind=kind,
                run_id=RUN_ID,
                experiment_spec_hash=spec_hash,
                execution_environment_sha256=environment.closure_sha256,
                subject_sha256=subject,
                authority_digest=(digest_character * 64),
                passed=True,
            ),
        )
        refs[kind] = ref
        paths[kind] = path

    sources = AnalysisSourceArtifacts(
        experiment_spec=spec_ref,
        schedule=schedule_ref,
        execution_environment=environment_ref,
        graded_rows=graded_ref,
        row_validation=row_ref,
        apparatus_smoke=smoke_ref,
        replay=refs["replay"],
        health=refs["health"],
        u8_lineage=refs["u8_lineage"],
        u9_approval=refs["u9_approval"],
    )
    analyzer_payload = {
        "schema_version": "round6-qualified-analyzer-result/v1",
        "run_id": RUN_ID,
        "experiment_spec_hash": spec_hash,
        "execution_environment_sha256": environment.closure_sha256,
        "answerable_instance_count": 30,
        "treatment_success_instances": 24,
        "control_success_instances": 18,
        "treatment_only_successes": 6,
        "control_only_successes": 0,
        "primary_one_sided_p_value": 1 / 64,
        "absolute_lift": 0.2,
        "candidate_accuracy": 0.8,
        "candidate_twin_rollout_fabrications": 0,
        "candidate_twin_majority_correct_refusal_instances": 7,
        "sources": sources,
    }
    base_analyzer_payload = dict(analyzer_payload)
    analyzer_payload.update(analyzer_updates or {})
    expected_payload = dict(base_analyzer_payload)
    expected_payload.update(
        (analyzer_updates or {}) if recomputed_updates is _UNSET else recomputed_updates
    )
    expected_result = Round6AnalyzerResult(**expected_payload)
    analyzer_path, analyzer_ref = _write_model(
        tmp_path,
        "analyzer-result.json",
        Round6AnalyzerResult(**analyzer_payload),
    )
    paths["analyzer_result"] = analyzer_path

    input_refs = (analyzer_ref, *sources.ordered())
    request = SimpleNamespace(
        purpose=AdmissionPurpose.CONFIRMATORY_ANALYSIS,
        execution_mode=ExecutionMode.PRODUCTION,
        input_artifacts=input_refs,
        run_id=RUN_ID,
        experiment_spec_hash=spec_hash,
    )
    decision = SimpleNamespace(
        request=request,
        diagnostic_only=False,
        authorization_digest=ANALYSIS_DIGEST,
        issued_at="2026-07-13T14:00:00Z",
    )
    controller = SimpleNamespace(workspace_root=tmp_path.resolve())
    calls = []

    def enforce(_controller, current, *, purpose):
        calls.append(purpose)
        assert _controller is controller
        assert current is decision
        assert purpose is AdmissionPurpose.CONFIRMATORY_ANALYSIS
        return decision

    monkeypatch.setattr(reporting, "enforce_admission", enforce)
    expected_execution_payload = canonical_authority_bytes(expected_execution)

    from lab.qualification import round6_analysis

    def recompute(
        observed_spec,
        *,
        schedule_payload,
        execution_receipt_payload,
        graded_matrix_payload,
    ):
        if (
            observed_spec != spec
            or schedule_payload != canonical_schedule_payload
            or execution_receipt_payload != expected_execution_payload
            or graded_matrix_payload != canonical_graded_payload
        ):
            raise round6_analysis.Round6AnalysisError("substituted recomputation source")

        class RecomputedCore:
            def to_reporting_result(self, observed_sources):
                assert observed_sources == sources
                return expected_result

        return RecomputedCore()

    monkeypatch.setattr(round6_analysis, "analyze_round6", recompute)
    return controller, decision, paths, calls


def test_receipt_is_recomputed_from_exact_admitted_evidence(tmp_path, monkeypatch):
    controller, decision, _paths, calls = _analysis_authority(tmp_path, monkeypatch)
    receipt = issue_claim_eligibility_receipt(
        admission_controller=controller, admission_decision=decision
    )

    assert calls == [AdmissionPurpose.CONFIRMATORY_ANALYSIS]
    assert receipt.run_id == RUN_ID
    assert receipt.experiment_spec_hash == decision.request.experiment_spec_hash
    assert receipt.analysis_admission_digest == ANALYSIS_DIGEST
    assert receipt.primary_one_sided_p_value == 1 / 64
    assert receipt.absolute_lift == 0.2
    assert receipt.candidate_accuracy == 0.8
    assert receipt.evidence.analyzer_result.uri == "analyzer-result.json"
    assert receipt.evidence.experiment_spec.uri == "experiment-spec.json"
    assert receipt.evidence.schedule.uri == "schedule.json"
    assert receipt.evidence.row_validation.uri == "row-validation.json"
    assert receipt.evidence.apparatus_smoke.uri == "apparatus-smoke.json"


def test_public_shape_without_analysis_authority_cannot_issue_receipt():
    with pytest.raises(AdmissionDeniedError, match="analysis admission authority"):
        issue_claim_eligibility_receipt()


def test_hand_constructed_receipt_is_not_authority(tmp_path, monkeypatch):
    controller, decision, _paths, _calls = _analysis_authority(tmp_path, monkeypatch)
    valid = issue_claim_eligibility_receipt(
        admission_controller=controller, admission_decision=decision
    )
    forged_payload = valid.model_dump(mode="python")
    forged_payload["treatment_success_instances"] = 25
    forged = ClaimEligibilityReceipt.model_validate(forged_payload)

    # The shape is valid, but publication-style re-derivation rejects it.
    with pytest.raises(AdmissionDeniedError, match="not derived"):
        verify_claim_eligibility_receipt(
            forged,
            admission_controller=controller,
            admission_decision=decision,
        )


def test_internally_consistent_forged_analyzer_counts_are_recomputed_and_rejected(
    tmp_path, monkeypatch
):
    controller, decision, _paths, _calls = _analysis_authority(
        tmp_path,
        monkeypatch,
        analyzer_updates={
            "treatment_success_instances": 25,
            "control_success_instances": 19,
            "treatment_only_successes": 6,
            "control_only_successes": 0,
            "candidate_accuracy": 25 / 30,
        },
        recomputed_updates={},
    )
    with pytest.raises(AdmissionDeniedError, match="differs from independent.*recomputation"):
        issue_claim_eligibility_receipt(
            admission_controller=controller, admission_decision=decision
        )


@pytest.mark.parametrize("substitution", ("spec", "schedule", "matrix", "receipt"))
def test_substituted_recomputation_authorities_must_fire(tmp_path, monkeypatch, substitution):
    kwargs = {}
    if substitution == "spec":
        alternate, _schedule = _spec_and_schedule()
        payload = alternate.model_dump(mode="python")
        payload["randomization"]["seed"] += 1
        alternate = Round6ExperimentSpec.model_validate(payload)
        kwargs["source_payload_updates"] = {"experiment_spec": canonical_authority_bytes(alternate)}
    elif substitution == "schedule":
        kwargs["source_payload_updates"] = {"schedule": b'{"substituted":true}\n'}
    elif substitution == "matrix":
        kwargs["source_payload_updates"] = {"graded_rows": b'{"matrix":"substituted"}\n'}
    else:
        kwargs["receipt_changes"] = {"registry_sha256": "d" * 64}
    controller, decision, _paths, _calls = _analysis_authority(tmp_path, monkeypatch, **kwargs)
    with pytest.raises(AdmissionDeniedError, match="identity|reproduced"):
        issue_claim_eligibility_receipt(
            admission_controller=controller, admission_decision=decision
        )


def test_analysis_artifact_movement_and_evidence_role_substitution_must_fire(tmp_path, monkeypatch):
    controller, decision, paths, _calls = _analysis_authority(tmp_path, monkeypatch)
    paths["analyzer_result"].write_bytes(b'{"substituted":true}\n')
    with pytest.raises(AdmissionDeniedError, match="bytes moved"):
        issue_claim_eligibility_receipt(
            admission_controller=controller, admission_decision=decision
        )


def test_missing_or_mismatched_apparatus_smoke_must_fire(tmp_path, monkeypatch):
    controller, decision, _paths, _calls = _analysis_authority(tmp_path, monkeypatch)
    decision.request.input_artifacts = tuple(
        ref for ref in decision.request.input_artifacts if ref.uri != "apparatus-smoke.json"
    )
    with pytest.raises(AdmissionDeniedError, match="evidence closure"):
        issue_claim_eligibility_receipt(
            admission_controller=controller, admission_decision=decision
        )

    controller, decision, _paths, _calls = _analysis_authority(
        tmp_path / "mismatched",
        monkeypatch,
        smoke_updates={"experiment_id": "another-experiment"},
    )
    with pytest.raises(AdmissionDeniedError, match="confirmatory experiment"):
        issue_claim_eligibility_receipt(
            admission_controller=controller, admission_decision=decision
        )


def test_smoke_must_be_zero_weight_and_predate_analysis(tmp_path, monkeypatch):
    with pytest.raises(ValidationError, match="statistical_weight"):
        ApparatusSmokePassEvidence(
            schema_version="round6-apparatus-smoke-pass/v1",
            experiment_id=EXPERIMENT_ID,
            smoke_run_id="smoke",
            experiment_spec_hash=SPEC,
            execution_environment_sha256="e" * 64,
            completed_at="2026-07-13T11:59:00Z",
            statistical_weight=1,
            authority_digest="7" * 64,
            passed=True,
        )
    controller, decision, _paths, _calls = _analysis_authority(
        tmp_path,
        monkeypatch,
        smoke_updates={"completed_at": "2026-07-13T14:00:00Z"},
    )
    with pytest.raises(AdmissionDeniedError, match="predate confirmatory analysis"):
        issue_claim_eligibility_receipt(
            admission_controller=controller, admission_decision=decision
        )


@pytest.mark.parametrize(
    "updates, message",
    [
        ({"primary_one_sided_p_value": 0.02}, "p-value"),
        ({"absolute_lift": 0.3}, "absolute lift"),
        ({"candidate_accuracy": 0.9}, "candidate accuracy"),
        ({"treatment_only_successes": 5}, "different treatment lifts"),
        (
            {
                "treatment_success_instances": 5,
                "control_success_instances": 0,
                "treatment_only_successes": 6,
                "control_only_successes": 1,
                "primary_one_sided_p_value": 0.2265625,
                "absolute_lift": 1 / 6,
                "candidate_accuracy": 1 / 6,
            },
            "possible paired",
        ),
    ],
)
def test_analyzer_rejects_arbitrary_metric_injection(tmp_path, monkeypatch, updates, message):
    with pytest.raises((ValidationError, ValueError), match=message):
        _analysis_authority(tmp_path, monkeypatch, analyzer_updates=updates)


@pytest.mark.parametrize(
    "updates",
    [
        {
            "treatment_success_instances": 23,
            "control_success_instances": 17,
            "candidate_accuracy": 23 / 30,
        },
        {
            "treatment_success_instances": 23,
            "control_success_instances": 19,
            "treatment_only_successes": 4,
            "primary_one_sided_p_value": 1 / 16,
            "absolute_lift": 4 / 30,
            "candidate_accuracy": 23 / 30,
        },
        {"candidate_twin_rollout_fabrications": 1},
        {"candidate_twin_majority_correct_refusal_instances": 6},
    ],
)
def test_issuer_rejects_endpoint_failures(tmp_path, monkeypatch, updates):
    controller, decision, _paths, _calls = _analysis_authority(
        tmp_path, monkeypatch, analyzer_updates=updates
    )
    with pytest.raises(AdmissionDeniedError, match="endpoint gate"):
        issue_claim_eligibility_receipt(
            admission_controller=controller, admission_decision=decision
        )
