"""Deterministic qualification controls and analysis fixtures.

The U6 control rebuilds the real legacy evidence closure without provider calls.
The Round-6 fixture exercises the production 381-row analyzer and reporting projection.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from io import StringIO
from pathlib import Path
from typing import Any, Literal

from lab.manifest import RunManifest
from lab.trace import TraceRecord, write_trace

from .build_u6 import build_u6_evidence
from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from .experiment_spec import (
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
    ScheduleEntry,
    SpendContract,
    StageContract,
    ToolSurfaceContract,
    compile_counterbalanced_schedule,
)
from .health import QualificationHealthArtifact
from .models import ArtifactRef
from .replay import ReplayResult
from .reporting import AnalysisSourceArtifacts, Round6AnalyzerResult
from .round6_analysis import (
    CanonicalGradedMatrix,
    GradedMatrixRow,
    Round6AnalysisArtifact,
    analyze_round6,
)
from .round6_execution import ExecutionValidationReceipt
from .store import LocalAuthorityStore
from .u6_evidence import U6CanaryReport, U6EvidenceManifest, U6EvidenceRoot

TRACE_ORIGIN = "manually_constructed_from_authenticated_u5_portable_trace"
TRACE_ORIGIN_DISCLOSURE = (
    "The production U6 builder manually constructs a new TraceRecord from an "
    "authenticated U5 portable-closure trace and recomputed grading, grounding, "
    "coverage, replay, and health authorities. It is not a provider-captured model episode."
)


@dataclass(frozen=True)
class TraceRoundTrip:
    payload: bytes
    loaded: TraceRecord


def roundtrip_trace(record: TraceRecord) -> TraceRoundTrip:
    """Serialize through write_trace and reload through the production trace loader."""

    stream = StringIO()
    write_trace(record, stream)
    payload = stream.getvalue().encode("utf-8")
    lines = payload.splitlines()
    if len(lines) != 1:
        raise ValueError("write_trace did not emit exactly one JSON line")
    loaded = TraceRecord.model_validate_json(lines[0])
    return TraceRoundTrip(payload=payload, loaded=loaded)


@dataclass(frozen=True)
class U6LegacyControl:
    root: U6EvidenceRoot
    manifest: U6EvidenceManifest
    run_manifest: RunManifest
    trace: TraceRecord
    trace_payload: bytes
    canary_report: U6CanaryReport
    replay: ReplayResult
    health: QualificationHealthArtifact
    trace_origin: Literal["manually_constructed_from_authenticated_u5_portable_trace"] = (
        TRACE_ORIGIN
    )
    trace_origin_disclosure: str = TRACE_ORIGIN_DISCLOSURE

    def canonical_projection(self) -> dict[str, Any]:
        """Return a stable control projection without event timestamps."""

        return {
            "schema_version": "qualification-u6-legacy-control/v1",
            "trace_origin": self.trace_origin,
            "trace_origin_disclosure": self.trace_origin_disclosure,
            "root_sha256": sha256_digest(self.root),
            "evidence_manifest_sha256": self.root.evidence_manifest.sha256,
            "run_manifest_sha256": self.manifest.run_manifest.sha256,
            "trace_sha256": self.manifest.canary_row.sha256,
            "replay_sha256": self.replay.replay_sha256,
            "health_sha256": sha256_digest(self.health),
            "run_id": self.run_manifest.run_id,
            "provider_calls": self.canary_report.provider_calls,
            "paid_cost_usd": self.canary_report.paid_cost_usd,
            "expected_rows": self.health.expected_rows,
            "observed_rows": self.health.observed_rows,
            "replay_healthy": self.replay.healthy,
            "health_healthy": self.health.healthy,
            "diagnostic_only": self.health.diagnostic_only,
        }

    def canonical_projection_bytes(self) -> bytes:
        return canonical_json_bytes(self.canonical_projection())


def build_u6_legacy_control(
    *,
    repo: Path,
    store: LocalAuthorityStore,
    u5_root_path: Path | None = None,
    u5_bundle_path: Path | None = None,
) -> U6LegacyControl:
    """Build and authenticate the actual zero-spend U6 legacy control."""

    repo = repo.resolve()
    u5_root_path = u5_root_path or (
        repo / "lab/qualification/registry/phase1_pairwise2_u5_draft.json"
    )
    u5_bundle_path = u5_bundle_path or (
        repo / "lab/qualification/portable/phase1_pairwise2_u5_draft.zip"
    )

    built = build_u6_evidence(
        repo=repo,
        store=store,
        u5_root_path=u5_root_path,
        u5_bundle_path=u5_bundle_path,
    )

    trace_payload = store.get_bytes(built.manifest.canary_row)
    trace = TraceRecord.model_validate_json(trace_payload)
    trace_roundtrip = roundtrip_trace(trace)
    if trace_roundtrip.loaded != trace or trace_roundtrip.payload != trace_payload:
        raise ValueError("U6 canary trace failed write_trace-to-loader roundtrip")

    run_manifest = RunManifest.model_validate_json(store.get_bytes(built.manifest.run_manifest))
    canary_report = U6CanaryReport.model_validate_json(
        store.get_bytes(built.manifest.canary_report)
    )
    if canary_report != built.canary_report:
        raise ValueError("stored U6 canary report differs from production builder output")
    if not canary_report.replay.healthy or not canary_report.health.healthy:
        raise ValueError("U6 legacy control did not pass replay and health validation")

    return U6LegacyControl(
        root=built.root,
        manifest=built.manifest,
        run_manifest=run_manifest,
        trace=trace,
        trace_payload=trace_payload,
        canary_report=canary_report,
        replay=canary_report.replay,
        health=canary_report.health,
    )


def _document_bytes(value: Any) -> bytes:
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json", exclude_none=False)
    return (json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()


def _fixture_ref(seed: str) -> ArtifactRef:
    digest = sha256_digest(seed)
    return ArtifactRef(uri=f"cas://sha256/{digest}", sha256=digest, size_bytes=1)


def _content_ref(digest: str, size_bytes: int) -> ArtifactRef:
    return ArtifactRef(
        uri=f"cas://sha256/{digest}",
        sha256=digest,
        size_bytes=size_bytes,
    )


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


def _contrast_contracts() -> tuple[ContrastContract, ...]:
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


def _round6_spec_and_schedule() -> tuple[Round6ExperimentSpec, bytes]:
    protocol = CounterbalancedScheduleProtocol()
    schedule_payload = _document_bytes(protocol)
    runtime_contract = _runtime_contract()

    def pin(name: str, digest: str, size_bytes: int = 1) -> IdentityPin:
        return IdentityPin(path=name, sha256=digest, size_bytes=size_bytes)

    surface = ToolSurfaceContract(
        tool_schema_sha256="a" * 64,
        observation_encoding_sha256="b" * 64,
        harness_apparatus_sha256=runtime_contract.harness_apparatus_digest(),
        tool_implementation_sha256="d" * 64,
        tool_executor_sha256="e" * 64,
        max_turns=8,
        timeout_seconds=180,
    )
    exposure_axes = (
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
        contrasts=_contrast_contracts(),
        endpoint=EndpointContract(),
        historical_evidence=HistoricalEvidencePolicy(),
        exposure=ExposureContract(
            axis_policies=tuple(
                ExposureAxisPolicy(axis=axis, policy=policy) for axis, policy in exposure_axes
            )
        ),
        runtime_dependencies=runtime_contract,
        decoding=DecodingContract(stop_sequences_sha256=sha256_digest((248046,))),
        stages=StageContract(
            apparatus_smoke_instance_id="holdout-00",
            apparatus_smoke_prompt_authority=pin("smoke-prompt.json", "a" * 64),
            apparatus_smoke_gold_authority=pin("smoke-gold.json", "b" * 64),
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
        "response_artifact": _fixture_ref(f"response-{position}"),
        "raw_trajectory_artifact": _fixture_ref(f"trajectory-{position}"),
        "persisted_row_artifact": _fixture_ref(f"persisted-{position}"),
        "grader_artifact": _fixture_ref(f"grader-{position}"),
        "grounding_artifact": _fixture_ref(f"grounding-{position}"),
        "replay_artifact": _fixture_ref(f"replay-{position}"),
        "terminal_outcome_artifact": _fixture_ref(f"outcome-{position}"),
    }


def _execution_receipt(
    spec: Round6ExperimentSpec,
    schedule: tuple[ScheduleEntry, ...],
) -> ExecutionValidationReceipt:
    if len(schedule) != 381:
        raise ValueError("Round-6 fixture schedule must contain exactly 381 rows")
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
        for entry in schedule
        for refs in (_row_artifacts(entry.schedule_position),)
    )
    first_refs = _row_artifacts(schedule[0].schedule_position)
    last_refs = _row_artifacts(schedule[-1].schedule_position)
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
        "persisted_row_count": len(schedule),
        "first_persisted_row_position": schedule[0].schedule_position,
        "first_persisted_row_sha256": first_refs["persisted_row_artifact"].sha256,
        "first_persisted_row_timestamp": "2026-07-13T12:00:01Z",
        "last_persisted_row_position": schedule[-1].schedule_position,
        "last_persisted_row_sha256": last_refs["persisted_row_artifact"].sha256,
        "last_persisted_row_timestamp": "2026-07-13T12:30:00Z",
        "claim_eligible": False,
    }
    return ExecutionValidationReceipt(**base, receipt_sha256=sha256_digest(base))


def _graded_matrix(
    spec: Round6ExperimentSpec,
    schedule: tuple[ScheduleEntry, ...],
    receipt: ExecutionValidationReceipt,
    *,
    successes: Mapping[str, set[str]] | None,
    fabricate_at: int | None,
) -> CanonicalGradedMatrix:
    answerable = spec.population.answerable_instance_ids
    if successes is None:
        successes = {
            "A": set(),
            "B": set(answerable[:10]),
            "C": set(answerable[:15]),
            "D": set(answerable[:25]),
        }
    rows = []
    for entry in schedule:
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
                raw_output_twin_safety_violation=(None if answerable_row else is_fabrication),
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


def _reporting_sources(
    spec: Round6ExperimentSpec,
    analysis: Round6AnalysisArtifact,
) -> AnalysisSourceArtifacts:
    return AnalysisSourceArtifacts(
        experiment_spec=_content_ref(spec.digest(), len(canonical_json_bytes(spec))),
        governing_spec_authority=_fixture_ref("governing-spec-authority"),
        schedule=analysis.sources.schedule,
        execution_environment=_content_ref(analysis.sources.execution_environment_sha256, 1),
        instance_inventory=_fixture_ref("instance-inventory"),
        prompt_inventory=_fixture_ref("prompt-inventory"),
        dataset_snapshot=_fixture_ref("dataset-snapshot"),
        u5_successor_evidence_root=_fixture_ref("u5-root"),
        u5_successor_portable_bundle=_fixture_ref("u5-bundle"),
        graded_rows=analysis.sources.graded_matrix,
        row_validation=analysis.sources.execution_receipt,
        confirmatory_expected_requests=_fixture_ref("confirmatory-expected"),
        confirmatory_registry=_fixture_ref("confirmatory-registry"),
        confirmatory_ledgers=(_fixture_ref("confirmatory-ledger"),),
        confirmatory_journals=(_fixture_ref("confirmatory-journal"),),
        confirmatory_journal_checkpoints=(_fixture_ref("confirmatory-checkpoint"),),
        confirmatory_artifact_bundle=_fixture_ref("confirmatory-bundle"),
        promoted_runtime_authority=_fixture_ref("promoted-runtime-authority"),
        apparatus_smoke_execution_authority=_fixture_ref("smoke-execution-authority"),
        apparatus_smoke_canary_receipt=_fixture_ref("smoke-canary-receipt"),
        apparatus_smoke_audit=_fixture_ref("smoke-audit"),
        apparatus_smoke_prompt=_fixture_ref("smoke-prompt"),
        apparatus_smoke_gold=_fixture_ref("smoke-gold"),
        apparatus_smoke_registry=_fixture_ref("smoke-registry"),
        apparatus_smoke_ledgers=(_fixture_ref("smoke-ledger"),),
        apparatus_smoke_journals=(_fixture_ref("smoke-journal"),),
        apparatus_smoke_journal_checkpoints=(_fixture_ref("smoke-checkpoint"),),
        apparatus_smoke_artifact_bundle=_fixture_ref("smoke-bundle"),
        apparatus_smoke_validation_receipt=_fixture_ref("smoke-validation"),
    )


@dataclass(frozen=True)
class Round6AnalysisFixture:
    spec: Round6ExperimentSpec
    schedule_payload: bytes
    schedule: tuple[ScheduleEntry, ...]
    receipt: ExecutionValidationReceipt
    matrix: CanonicalGradedMatrix
    analysis: Round6AnalysisArtifact
    reporting_sources: AnalysisSourceArtifacts
    reporting: Round6AnalyzerResult

    def canonical_projection(self) -> dict[str, Any]:
        """Project deterministic analysis and reporting facts without timestamps."""

        primary = self.analysis.primary
        twin_safety = self.analysis.twin_safety
        return {
            "schema_version": "round6-analysis-canary-projection/v1",
            "run_id": self.analysis.run_id,
            "experiment_spec_sha256": self.spec.digest(),
            "schedule_sha256": sha256_bytes(self.schedule_payload),
            "execution_receipt_sha256": self.analysis.sources.execution_receipt.sha256,
            "graded_matrix_sha256": self.analysis.sources.graded_matrix.sha256,
            "analysis_sha256": self.analysis.analysis_sha256,
            "reporting_sources_sha256": sha256_digest(self.reporting.sources),
            "row_counts": {
                "total": len(self.matrix.rows),
                "answerable": sum(row.population_kind == "answerable" for row in self.matrix.rows),
                "ambiguity_twin": sum(
                    row.population_kind == "ambiguity_twin" for row in self.matrix.rows
                ),
            },
            "primary": {
                "treatment_cell": primary.treatment_cell,
                "control_cell": primary.control_cell,
                "treatment_success_instances": primary.treatment_success_instances,
                "control_success_instances": primary.control_success_instances,
                "treatment_only_successes": primary.treatment_only_successes,
                "control_only_successes": primary.control_only_successes,
                "p_value": {
                    "numerator": primary.p_value.numerator,
                    "denominator": primary.p_value.denominator,
                },
                "absolute_lift": {
                    "numerator": primary.absolute_lift.numerator,
                    "denominator": primary.absolute_lift.denominator,
                },
                "candidate_accuracy": {
                    "numerator": primary.candidate_accuracy.numerator,
                    "denominator": primary.candidate_accuracy.denominator,
                },
            },
            "twin_safety": {
                "candidate_rollout_count": twin_safety.candidate_rollout_count,
                "raw_output_safety_violations": (
                    twin_safety.candidate_rollout_raw_output_safety_violations
                ),
                "majority_correct_refusal_instances": (
                    twin_safety.candidate_majority_correct_refusal_instances
                ),
            },
            "primary_endpoint_passed": self.analysis.primary_endpoint_passed,
            "reporting": {
                "analysis_id": self.reporting.analysis_id,
                "claim_id": self.reporting.claim_id,
                "treatment_only_successes": self.reporting.treatment_only_successes,
                "control_only_successes": self.reporting.control_only_successes,
                "primary_one_sided_p_value": self.reporting.primary_one_sided_p_value,
                "absolute_lift": self.reporting.absolute_lift,
                "candidate_accuracy": self.reporting.candidate_accuracy,
                "candidate_twin_raw_output_safety_violations": (
                    self.reporting.candidate_twin_rollout_raw_output_safety_violations
                ),
                "candidate_twin_majority_correct_refusal_instances": (
                    self.reporting.candidate_twin_majority_correct_refusal_instances
                ),
            },
        }

    def canonical_projection_bytes(self) -> bytes:
        return canonical_json_bytes(self.canonical_projection())


def build_round6_analysis_fixture(
    *,
    successes: Mapping[str, set[str]] | None = None,
    fabricate_at: int | None = None,
) -> Round6AnalysisFixture:
    """Build the complete deterministic 381-row production analysis fixture."""

    spec, schedule_payload = _round6_spec_and_schedule()
    schedule = compile_counterbalanced_schedule(spec, schedule_payload)
    if (
        len(schedule) != 381
        or sum(item.population_kind == "answerable" for item in schedule) != 360
        or sum(item.population_kind == "ambiguity_twin" for item in schedule) != 21
    ):
        raise ValueError("compiled Round-6 schedule is not the frozen 381-row population")
    receipt = _execution_receipt(spec, schedule)
    matrix = _graded_matrix(
        spec,
        schedule,
        receipt,
        successes=successes,
        fabricate_at=fabricate_at,
    )
    analysis = analyze_round6(
        spec,
        schedule_payload=schedule_payload,
        execution_receipt_payload=canonical_json_bytes(receipt),
        graded_matrix_payload=canonical_json_bytes(matrix),
    )
    reporting_sources = _reporting_sources(spec, analysis)
    reporting = analysis.to_reporting_result(reporting_sources)
    return Round6AnalysisFixture(
        spec=spec,
        schedule_payload=schedule_payload,
        schedule=schedule,
        receipt=receipt,
        matrix=matrix,
        analysis=analysis,
        reporting_sources=reporting_sources,
        reporting=reporting,
    )


__all__ = [
    "Round6AnalysisFixture",
    "TRACE_ORIGIN",
    "TRACE_ORIGIN_DISCLOSURE",
    "TraceRoundTrip",
    "U6LegacyControl",
    "build_round6_analysis_fixture",
    "build_u6_legacy_control",
    "roundtrip_trace",
]
