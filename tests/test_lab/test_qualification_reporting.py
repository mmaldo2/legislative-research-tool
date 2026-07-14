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
    ApparatusSmokeExecutionAuthority,
    ClaimEligibilityReceipt,
    QualifiedPassEvidence,
    Round6AnalyzerResult,
    apparatus_smoke_request_envelope_sha256,
    artifact_ref_for_path,
    canonical_authority_bytes,
    issue_claim_eligibility_receipt,
    verify_claim_eligibility_receipt,
)
from lab.qualification.round6_execution import (
    ExecutionValidationReceipt,
    ExpectedRequestEnvelope,
    ExperimentAttemptRegistry,
    ExperimentRegistryStart,
    OutcomeBoundEvent,
    RequestStartedEvent,
    RunLedger,
    RunStart,
    RunTerminalEvent,
    TransportAttemptEvent,
    expected_request_set_sha256,
    make_attempt_record,
    make_ledger_event,
)

RUN_ID = "r6-qualified"
SPEC = "a" * 64
ANALYSIS_DIGEST = "c" * 64
EXPERIMENT_ID = "round6-pairwise2"
_UNSET = object()
SMOKE_PROMPT_PAYLOAD = b'{"instance_id":"holdout-00","prompt":"exact smoke prompt"}\n'
SMOKE_GOLD_PAYLOAD = b'{"instance_id":"holdout-00","gold":{"answer":"exact"}}\n'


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
    runtime_contract = _runtime_contract()

    def pin(name, digest, size=1):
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
        runtime_dependencies=runtime_contract,
        decoding=DecodingContract(stop_sequences_sha256="f" * 64),
        stages=StageContract(
            apparatus_smoke_instance_id="holdout-00",
            apparatus_smoke_prompt_authority=pin(
                "smoke-prompt.json",
                sha256_bytes(SMOKE_PROMPT_PAYLOAD),
                len(SMOKE_PROMPT_PAYLOAD),
            ),
            apparatus_smoke_gold_authority=pin(
                "smoke-gold.json",
                sha256_bytes(SMOKE_GOLD_PAYLOAD),
                len(SMOKE_GOLD_PAYLOAD),
            ),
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


def _write_model(root, name, model):
    path = root / name
    payload = canonical_authority_bytes(model)
    path.write_bytes(payload)
    return path, artifact_ref_for_path(root, path, payload)


def _cas_ref(seed: str) -> ArtifactRef:
    digest = sha256_bytes(seed.encode())
    return ArtifactRef(uri=f"cas://sha256/{digest}", sha256=digest, size_bytes=1)


def _smoke_authorities(root, spec, environment, *, authority_updates=None):
    prompt_path = root / "smoke-prompt.json"
    prompt_path.write_bytes(SMOKE_PROMPT_PAYLOAD)
    prompt_ref = artifact_ref_for_path(root, prompt_path, SMOKE_PROMPT_PAYLOAD)
    gold_path = root / "smoke-gold.json"
    gold_path.write_bytes(SMOKE_GOLD_PAYLOAD)
    gold_ref = artifact_ref_for_path(root, gold_path, SMOKE_GOLD_PAYLOAD)

    decoding_sha256 = sha256_digest(spec.decoding)
    expected = tuple(
        ExpectedRequestEnvelope(
            schedule_position=position,
            cell_id=cell_id,
            request_envelope_sha256=apparatus_smoke_request_envelope_sha256(spec, cell_id),
            decoding_config_sha256=decoding_sha256,
            request_nonce_sha256=sha256_bytes(f"smoke-nonce-{cell_id}".encode()),
        )
        for position, cell_id in enumerate(("A", "B", "C", "D"))
    )
    registry_start = ExperimentRegistryStart(
        experiment_id=EXPERIMENT_ID,
        experiment_spec_sha256=spec.digest(),
        execution_environment_sha256=environment.closure_sha256,
        created_at="2026-07-13T11:57:00Z",
        expected_request_count=4,
        expected_request_set_sha256=expected_request_set_sha256(expected),
    )
    authority_refs = tuple(
        {"name": name, "artifact": _cas_ref(f"smoke-start-{name}")}
        for name in (
            "adapter_binding",
            "admission_decision",
            "compiled_plan",
            "experiment_spec",
            "execution_environment",
            "grader",
            "grounding",
            "health",
            "replay",
            "schedule",
        )
    )
    start = RunStart(
        run_id="r6-apparatus-smoke",
        experiment_id=EXPERIMENT_ID,
        experiment_spec_sha256=spec.digest(),
        execution_environment_sha256=environment.closure_sha256,
        registry_start_sha256=registry_start.digest(),
        created_at="2026-07-13T11:57:01Z",
        expected_request_count=4,
        expected_request_set_sha256=expected_request_set_sha256(expected),
        authority_refs=authority_refs,
    )
    events = []
    previous = start.digest()

    def add(payload):
        nonlocal previous
        event = make_ledger_event(len(events), previous, payload)
        events.append(event)
        previous = event.event_sha256

    raw_paths = []
    raw_refs = []
    outcome_paths = []
    outcome_refs = []
    for item in expected:
        second = 2 + item.schedule_position * 10
        provider_request_id = f"smoke-provider-{item.cell_id}"
        add(
            RequestStartedEvent(
                schedule_position=item.schedule_position,
                actual_provider="thinking-machines-tinker",
                provider_request_id=provider_request_id,
                conversation_id=f"smoke-conversation-{item.cell_id}",
                request_envelope_sha256=item.request_envelope_sha256,
                decoding_config_sha256=item.decoding_config_sha256,
                request_nonce_sha256=item.request_nonce_sha256,
                local_dispatched_at=f"2026-07-13T11:57:{second:02d}Z",
            )
        )
        response_ref = _cas_ref(f"smoke-response-{item.cell_id}")
        add(
            TransportAttemptEvent(
                schedule_position=item.schedule_position,
                attempt_index=0,
                actual_provider="thinking-machines-tinker",
                provider_request_id=provider_request_id,
                local_dispatched_at=f"2026-07-13T11:57:{second:02d}Z",
                provider_created_at=f"2026-07-13T11:57:{second:02d}Z",
                local_received_at=f"2026-07-13T11:57:{second + 1:02d}Z",
                result="response",
                token_observed=True,
                partial_completion_observed=False,
                provider_completion_observed=True,
                transport_artifact=_cas_ref(f"smoke-transport-{item.cell_id}"),
                response_artifact=response_ref,
                spend_cents=10,
            )
        )
        raw_payload = f'{{"cell":"{item.cell_id}","raw_trajectory":"exact"}}\n'.encode()
        raw_path = root / f"smoke-raw-{item.cell_id}.json"
        raw_path.write_bytes(raw_payload)
        raw_ref = artifact_ref_for_path(root, raw_path, raw_payload)
        raw_paths.append(raw_path)
        raw_refs.append(raw_ref)
        outcome_payload = f'{{"cell":"{item.cell_id}","terminal_outcome":"pass"}}\n'.encode()
        outcome_path = root / f"smoke-outcome-{item.cell_id}.json"
        outcome_path.write_bytes(outcome_payload)
        outcome_ref = artifact_ref_for_path(root, outcome_path, outcome_payload)
        outcome_paths.append(outcome_path)
        outcome_refs.append(outcome_ref)
        add(
            OutcomeBoundEvent(
                schedule_position=item.schedule_position,
                provider_request_id=provider_request_id,
                response_artifact=response_ref,
                raw_trajectory_artifact=raw_ref,
                persisted_row_artifact=_cas_ref(f"smoke-row-{item.cell_id}"),
                terminal_outcome_artifact=outcome_ref,
                grader_artifact=_cas_ref(f"smoke-grader-{item.cell_id}"),
                grounding_artifact=_cas_ref(f"smoke-grounding-{item.cell_id}"),
                replay_artifact=_cas_ref(f"smoke-replay-{item.cell_id}"),
                model_interaction_artifacts=(_cas_ref(f"smoke-interaction-{item.cell_id}"),),
                harness_rejection_count=0,
                accepted_ack_persistence_consistent=True,
                persisted_row_timestamp=f"2026-07-13T11:57:{second + 2:02d}Z",
                bound_at=f"2026-07-13T11:57:{second + 2:02d}Z",
            )
        )
    add(
        RunTerminalEvent(
            status="success",
            reason="complete",
            completed_request_count=4,
            total_spend_cents=40,
            incident_ids=(),
            ended_at="2026-07-13T11:57:45Z",
        )
    )
    ledger = RunLedger(start=start, events=tuple(events), tail_sha256=previous)
    record = make_attempt_record(0, registry_start.digest(), ledger)
    registry = ExperimentAttemptRegistry(
        start=registry_start,
        attempts=(record,),
        tail_sha256=record.entry_sha256,
    )
    registry_path, registry_ref = _write_model(root, "smoke-registry.json", registry)
    ledger_path, ledger_ref = _write_model(root, "smoke-ledger.json", ledger)
    authority_base = {
        "schema_version": "round6-apparatus-smoke-execution/v2",
        "experiment_id": EXPERIMENT_ID,
        "experiment_spec_hash": spec.digest(),
        "execution_environment_sha256": environment.closure_sha256,
        "instance_id": spec.stages.apparatus_smoke_instance_id,
        "prompt_authority": prompt_ref,
        "gold_authority": gold_ref,
        "expected_requests": expected,
        "statistical_weight": 0,
        "confirmatory_response_reuse_permitted": False,
    }
    authority_base.update(authority_updates or {})
    authority = ApparatusSmokeExecutionAuthority(
        **authority_base,
        authority_digest=sha256_digest(authority_base),
    )
    authority_path, authority_ref = _write_model(root, "apparatus-smoke.json", authority)
    return {
        "authority": (authority_path, authority_ref),
        "prompt": (prompt_path, prompt_ref),
        "gold": (gold_path, gold_ref),
        "registry": (registry_path, registry_ref),
        "ledger": (ledger_path, ledger_ref),
        "raw": (tuple(raw_paths), tuple(raw_refs)),
        "outcomes": (tuple(outcome_paths), tuple(outcome_refs)),
    }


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
        "attempt_history_started_at": "2026-07-13T12:00:00Z",
        "first_request_dispatched_at": "2026-07-13T12:00:01Z",
        "terminal_ended_at": "2026-07-13T13:01:00Z",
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
    smoke = _smoke_authorities(
        tmp_path,
        spec,
        environment,
        authority_updates=smoke_updates,
    )
    smoke_path, smoke_ref = smoke["authority"]
    refs = {}
    paths = {
        "experiment_spec": spec_path,
        "schedule": schedule_path,
        "execution_environment": environment_path,
        "graded_rows": graded_path,
        "row_validation": row_path,
        "apparatus_smoke": smoke_path,
        "apparatus_smoke_prompt": smoke["prompt"][0],
        "apparatus_smoke_gold": smoke["gold"][0],
        "apparatus_smoke_registry": smoke["registry"][0],
        "apparatus_smoke_ledger": smoke["ledger"][0],
    }
    for index, path in enumerate(smoke["raw"][0]):
        paths[f"apparatus_smoke_raw_{index}"] = path
    for index, path in enumerate(smoke["outcomes"][0]):
        paths[f"apparatus_smoke_outcome_{index}"] = path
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
        apparatus_smoke_prompt=smoke["prompt"][1],
        apparatus_smoke_gold=smoke["gold"][1],
        apparatus_smoke_registry=smoke["registry"][1],
        apparatus_smoke_ledger=smoke["ledger"][1],
        apparatus_smoke_raw_trajectories=smoke["raw"][1],
        apparatus_smoke_terminal_outcomes=smoke["outcomes"][1],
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


def test_smoke_must_be_zero_weight_and_precede_confirmatory_dispatch(tmp_path, monkeypatch):
    with pytest.raises(ValidationError, match="statistical_weight"):
        _analysis_authority(
            tmp_path / "weighted",
            monkeypatch,
            smoke_updates={"statistical_weight": 1},
        )
    controller, decision, _paths, _calls = _analysis_authority(
        tmp_path,
        monkeypatch,
        receipt_changes={
            "attempt_history_started_at": "2026-07-13T11:57:40Z",
            "first_request_dispatched_at": "2026-07-13T11:57:50Z",
        },
    )
    with pytest.raises(AdmissionDeniedError, match="before confirmatory run start"):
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
