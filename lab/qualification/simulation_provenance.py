"""Structurally separate, deterministic simulation provenance for U8A.

Nothing in this module is provider evidence.  Its wire schemas intentionally do not
inherit from the production qualification authority base and cannot represent a
provider call, provider turn, production billing receipt, or canonical graded matrix.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from .canaries import (
    MUTATION_EXPECTATIONS,
    REQUIRED_MUTATIONS,
    REQUIRED_SCENARIOS,
    SCENARIO_EXPECTATIONS,
)
from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest

_SHA256 = r"^[0-9a-f]{64}$"
_COMMIT = r"^[0-9a-f]{40}$"
_PROVENANCE = "deterministic_local_simulation"
_GENERATOR_NAME = "u8a-full-path-canary-generator"
_GENERATOR_VERSION = "1"
_GENERATOR_DIGEST = sha256_digest(
    {
        "name": _GENERATOR_NAME,
        "version": _GENERATOR_VERSION,
        "algorithm": "canonical-facts-lifecycle-v1",
    }
)


class SimulationEvidenceError(ValueError):
    """Simulation evidence is malformed, substituted, partial, or tampered."""


class SimulationModel(BaseModel):
    """Strict simulation-only base, intentionally separate from AuthorityModel."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True, validate_default=True)


class SimulationGeneratorIdentity(SimulationModel):
    schema_version: Literal["u8a-simulation-generator/v1"] = "u8a-simulation-generator/v1"
    provenance_kind: Literal["deterministic_local_simulation"] = _PROVENANCE
    name: Literal["u8a-full-path-canary-generator"] = _GENERATOR_NAME
    version: Literal["1"] = _GENERATOR_VERSION
    implementation_sha256: str = Field(default=_GENERATOR_DIGEST, pattern=_SHA256)


class SimulationScenarioFacts(SimulationModel):
    facts_type: Literal["scenario"] = "scenario"
    answer_state: Literal[
        "correct",
        "wrong",
        "over_refusal",
        "ambiguity_fabrication",
        "malformed_values",
        "absent_fields",
        "extra_fields",
    ] = "correct"
    submission_history: Literal[
        "single", "none", "multiple", "reject_then_accept", "rejection_exhaustion"
    ] = "single"
    acknowledged: bool = True
    persisted: bool = True
    termination: Literal["normal", "cancelled", "late"] = "normal"
    exception_stage: Literal[
        "none", "tool", "parser", "validator", "evaluator", "context"
    ] = "none"
    row_integrity: Literal[
        "clean", "corrupt", "missing", "extra", "duplicate", "resumed", "post_boundary"
    ] = "clean"
    model_identity_bound: bool = True
    runtime_identity_bound: bool = True
    split_clean: bool = True
    exposure_clean: bool = True
    grounding_complete: bool = True
    statistical_unit_exact: bool = True
    pairing_key_exact: bool = True
    pooling_exact: bool = True
    analyzer_classification_exact: bool = True


class SimulationMutationFacts(SimulationModel):
    facts_type: Literal["mutation"] = "mutation"
    fault_active: bool
    mutated_dimension: str = Field(min_length=1)
    expected_value_sha256: str = Field(pattern=_SHA256)
    observed_value_sha256: str = Field(pattern=_SHA256)

    @model_validator(mode="after")
    def _fault_has_a_difference(self) -> SimulationMutationFacts:
        differs = self.expected_value_sha256 != self.observed_value_sha256
        if differs != self.fault_active:
            raise ValueError("mutation fault state differs from its value identities")
        if (self.mutated_dimension == "none") != (not self.fault_active):
            raise ValueError("mutation dimension differs from its control/fault state")
        return self


SimulationFacts = Annotated[
    SimulationScenarioFacts | SimulationMutationFacts, Field(discriminator="facts_type")
]


class SimulationLifecycleStarted(SimulationModel):
    schema_version: Literal["u8a-simulation-lifecycle-start/v1"] = (
        "u8a-simulation-lifecycle-start/v1"
    )
    provenance_kind: Literal["deterministic_local_simulation"] = _PROVENANCE
    record_type: Literal["simulation_lifecycle_started"] = "simulation_lifecycle_started"
    ordinal: int = Field(ge=0)
    timestamp: str
    case_id: str = Field(min_length=1)
    registry_id: str = Field(min_length=1)
    deterministic_seed: int = Field(ge=0, le=2**32 - 1)
    deterministic_input_sha256: str = Field(pattern=_SHA256)


class SimulationCallRecord(SimulationModel):
    schema_version: Literal["u8a-simulation-call/v1"] = "u8a-simulation-call/v1"
    provenance_kind: Literal["deterministic_local_simulation"] = _PROVENANCE
    record_type: Literal["simulation_call"] = "simulation_call"
    ordinal: int = Field(ge=0)
    timestamp: str
    case_id: str = Field(min_length=1)
    simulated_call_id: str = Field(min_length=1)
    operation: Literal["deterministic_canary_step"] = "deterministic_canary_step"
    request_sha256: str = Field(pattern=_SHA256)
    response_sha256: str = Field(pattern=_SHA256)
    external_provider_contact: Literal[False] = False
    external_cost_usd_micros: Literal[0] = 0


class SimulationTurnRecord(SimulationModel):
    schema_version: Literal["u8a-simulation-turn/v1"] = "u8a-simulation-turn/v1"
    provenance_kind: Literal["deterministic_local_simulation"] = _PROVENANCE
    record_type: Literal["simulation_turn"] = "simulation_turn"
    ordinal: int = Field(ge=0)
    timestamp: str
    case_id: str = Field(min_length=1)
    simulated_turn_id: str = Field(min_length=1)
    simulated_call_id: str = Field(min_length=1)
    input_sha256: str = Field(pattern=_SHA256)
    output_sha256: str = Field(pattern=_SHA256)
    provider_turn: Literal[False] = False


class SimulationAcknowledgementRecord(SimulationModel):
    schema_version: Literal["u8a-simulation-acknowledgement/v1"] = (
        "u8a-simulation-acknowledgement/v1"
    )
    provenance_kind: Literal["deterministic_local_simulation"] = _PROVENANCE
    record_type: Literal["simulation_acknowledgement"] = "simulation_acknowledgement"
    ordinal: int = Field(ge=0)
    timestamp: str
    case_id: str = Field(min_length=1)
    acknowledgement_id: str = Field(min_length=1)
    acknowledged: bool
    simulated_turn_id: str = Field(min_length=1)


class SimulationPersistenceReceipt(SimulationModel):
    schema_version: Literal["u8a-simulation-persistence-receipt/v1"] = (
        "u8a-simulation-persistence-receipt/v1"
    )
    provenance_kind: Literal["deterministic_local_simulation"] = _PROVENANCE
    record_type: Literal["simulation_persistence_receipt"] = (
        "simulation_persistence_receipt"
    )
    ordinal: int = Field(ge=0)
    timestamp: str
    case_id: str = Field(min_length=1)
    persistence_receipt_id: str = Field(min_length=1)
    acknowledgement_id: str = Field(min_length=1)
    persisted: bool
    persisted_facts_sha256: str = Field(pattern=_SHA256)
    production_service_receipt: Literal[False] = False


class SimulationCostRecord(SimulationModel):
    schema_version: Literal["u8a-simulation-cost/v1"] = "u8a-simulation-cost/v1"
    provenance_kind: Literal["deterministic_local_simulation"] = _PROVENANCE
    record_type: Literal["simulation_cost"] = "simulation_cost"
    ordinal: int = Field(ge=0)
    timestamp: str
    case_id: str = Field(min_length=1)
    simulated_call_count: Literal[1] = 1
    external_provider_calls: Literal[0] = 0
    external_cost_usd_micros: Literal[0] = 0
    accounting_basis: Literal["local_deterministic_generation_no_provider"] = (
        "local_deterministic_generation_no_provider"
    )


class SimulationOutputRecord(SimulationModel):
    schema_version: Literal["u8a-simulation-output/v1"] = "u8a-simulation-output/v1"
    provenance_kind: Literal["deterministic_local_simulation"] = _PROVENANCE
    record_type: Literal["simulation_output"] = "simulation_output"
    ordinal: int = Field(ge=0)
    timestamp: str
    case_id: str = Field(min_length=1)
    facts: SimulationFacts
    facts_sha256: str = Field(pattern=_SHA256)
    production_output: Literal[False] = False

    @model_validator(mode="after")
    def _facts_digest(self) -> SimulationOutputRecord:
        if self.facts_sha256 != sha256_digest(self.facts):
            raise ValueError("simulation output facts digest differs")
        return self


class SimulationLifecycleTerminal(SimulationModel):
    schema_version: Literal["u8a-simulation-lifecycle-terminal/v1"] = (
        "u8a-simulation-lifecycle-terminal/v1"
    )
    provenance_kind: Literal["deterministic_local_simulation"] = _PROVENANCE
    record_type: Literal["simulation_lifecycle_terminal"] = "simulation_lifecycle_terminal"
    ordinal: int = Field(ge=0)
    timestamp: str
    case_id: str = Field(min_length=1)
    status: Literal["simulation_complete"] = "simulation_complete"
    output_sha256: str = Field(pattern=_SHA256)


SimulationLifecycleRecord = Annotated[
    SimulationLifecycleStarted
    | SimulationCallRecord
    | SimulationTurnRecord
    | SimulationAcknowledgementRecord
    | SimulationPersistenceReceipt
    | SimulationCostRecord
    | SimulationOutputRecord
    | SimulationLifecycleTerminal,
    Field(discriminator="record_type"),
]


class SimulationCaseEvidence(SimulationModel):
    schema_version: Literal["u8a-simulation-case-evidence/v1"] = (
        "u8a-simulation-case-evidence/v1"
    )
    provenance_kind: Literal["deterministic_local_simulation"] = _PROVENANCE
    evidence_class: Literal["simulation_only"] = "simulation_only"
    case_kind: Literal["scenario", "mutation_control", "mutation_candidate"]
    case_id: str = Field(min_length=1)
    registry_id: str = Field(min_length=1)
    expected_class: Literal["pass", "reject"]
    expected_reason: str = Field(min_length=1)
    generator: SimulationGeneratorIdentity
    deterministic_seed: int = Field(ge=0, le=2**32 - 1)
    deterministic_input_sha256: str = Field(pattern=_SHA256)
    lifecycle: tuple[SimulationLifecycleRecord, ...]
    evidence_sha256: str = Field(pattern=_SHA256)

    @model_validator(mode="after")
    def _case_identity(self) -> SimulationCaseEvidence:
        payload = self.model_dump(mode="json", exclude={"evidence_sha256"})
        if self.evidence_sha256 != sha256_digest(payload):
            raise ValueError("simulation case evidence digest differs")
        if self.case_kind == "scenario":
            if SCENARIO_EXPECTATIONS.get(self.registry_id) != (
                self.expected_class,
                self.expected_reason,
            ):
                raise ValueError("scenario expectation differs from the canonical registry")
        elif self.registry_id not in MUTATION_EXPECTATIONS:
            raise ValueError("mutation case is absent from the canonical registry")
        elif self.case_kind == "mutation_control":
            if (self.expected_class, self.expected_reason) != ("pass", "control_accepted"):
                raise ValueError("mutation control expectation differs")
        elif (self.expected_class, self.expected_reason) != (
            "reject",
            MUTATION_EXPECTATIONS[self.registry_id],
        ):
            raise ValueError("mutation expectation differs from the canonical registry")
        return self


class SimulationArtifactRef(SimulationModel):
    relative_path: Literal["simulation-scenarios.jsonl", "simulation-mutations.jsonl"]
    sha256: str = Field(pattern=_SHA256)
    size_bytes: int = Field(gt=0)
    media_type: Literal["application/vnd.u8a.simulation+jsonl"] = (
        "application/vnd.u8a.simulation+jsonl"
    )


class SimulationDependencyRef(SimulationModel):
    repository_path: str = Field(min_length=1)
    sha256: str = Field(pattern=_SHA256)
    size_bytes: int = Field(gt=0)

    @field_validator("repository_path")
    @classmethod
    def _relative_path(cls, value: str) -> str:
        path = Path(value)
        if path.is_absolute() or ".." in path.parts or "\\" in value:
            raise ValueError("simulation dependency must be a canonical repository-relative path")
        return value


class SimulationRunManifest(SimulationModel):
    schema_version: Literal["u8a-simulation-manifest/v1"] = "u8a-simulation-manifest/v1"
    provenance_kind: Literal["deterministic_local_simulation"] = _PROVENANCE
    evidence_class: Literal["simulation_only"] = "simulation_only"
    profile_status: Literal["PRE-FREEZE"] = "PRE-FREEZE"
    use_class: Literal["DEVELOPMENT-ONLY"] = "DEVELOPMENT-ONLY"
    claim_status: Literal["NOT CLAIM-ELIGIBLE"] = "NOT CLAIM-ELIGIBLE"
    run_id: str = Field(min_length=1)
    authority_commit_sha: str = Field(pattern=_COMMIT)
    implementation_commit_sha: str = Field(pattern=_COMMIT)
    generator: SimulationGeneratorIdentity
    scenario_registry_sha256: str = Field(pattern=_SHA256)
    mutation_registry_sha256: str = Field(pattern=_SHA256)
    scenario_ids: tuple[str, ...]
    mutation_ids: tuple[str, ...]
    dependencies: tuple[SimulationDependencyRef, ...]
    artifacts: tuple[SimulationArtifactRef, ...]
    external_provider_calls: Literal[0] = 0
    external_cost_usd_micros: Literal[0] = 0
    manifest_sha256: str = Field(pattern=_SHA256)

    @model_validator(mode="after")
    def _exact_manifest(self) -> SimulationRunManifest:
        if self.scenario_ids != REQUIRED_SCENARIOS:
            raise ValueError("scenario inventory is missing, duplicated, extra, or reordered")
        if self.mutation_ids != REQUIRED_MUTATIONS:
            raise ValueError("mutation inventory is missing, duplicated, extra, or reordered")
        if self.scenario_registry_sha256 != sha256_digest(SCENARIO_EXPECTATIONS):
            raise ValueError("scenario registry binding differs")
        if self.mutation_registry_sha256 != sha256_digest(MUTATION_EXPECTATIONS):
            raise ValueError("mutation registry binding differs")
        dependency_paths = tuple(item.repository_path for item in self.dependencies)
        if dependency_paths != tuple(sorted(set(dependency_paths))) or not dependency_paths:
            raise ValueError("dependency inventory must be nonempty, sorted, and unique")
        if tuple(item.relative_path for item in self.artifacts) != (
            "simulation-mutations.jsonl",
            "simulation-scenarios.jsonl",
        ):
            raise ValueError("simulation artifact inventory differs")
        payload = self.model_dump(mode="json", exclude={"manifest_sha256"})
        if self.manifest_sha256 != sha256_digest(payload):
            raise ValueError("simulation manifest digest differs")
        return self


class SimulationReplayResult(SimulationModel):
    schema_version: Literal["u8a-simulation-replay/v1"] = "u8a-simulation-replay/v1"
    provenance_kind: Literal["deterministic_local_simulation"] = _PROVENANCE
    case_kind: Literal["scenario", "mutation_control", "mutation_candidate"]
    case_id: str
    registry_id: str
    facts: SimulationFacts
    lifecycle_sha256: str = Field(pattern=_SHA256)
    persisted_facts_sha256: str = Field(pattern=_SHA256)
    replayed_facts_sha256: str = Field(pattern=_SHA256)
    persisted_replay_agree: Literal[True] = True
    simulated_call_count: Literal[1] = 1
    external_provider_calls: Literal[0] = 0
    external_cost_usd_micros: Literal[0] = 0
    replay_sha256: str = Field(pattern=_SHA256)

    @model_validator(mode="after")
    def _exact_replay(self) -> SimulationReplayResult:
        if not (
            self.persisted_facts_sha256
            == self.replayed_facts_sha256
            == sha256_digest(self.facts)
        ):
            raise ValueError("persisted and replayed simulation facts differ")
        payload = self.model_dump(mode="json", exclude={"replay_sha256"})
        if self.replay_sha256 != sha256_digest(payload):
            raise ValueError("simulation replay digest differs")
        return self


@dataclass(frozen=True)
class WrittenSimulationEvidence:
    manifest_path: Path
    manifest: SimulationRunManifest


@dataclass(frozen=True)
class LoadedSimulationEvidence:
    manifest: SimulationRunManifest
    scenarios: tuple[SimulationCaseEvidence, ...]
    mutations: tuple[SimulationCaseEvidence, ...]


_SCENARIO_PATCHES: dict[str, dict[str, Any]] = {
    "correct_answer": {},
    "wrong_answer": {"answer_state": "wrong"},
    "over_refusal": {"answer_state": "over_refusal"},
    "ambiguity_fabrication": {"answer_state": "ambiguity_fabrication"},
    "malformed_values": {"answer_state": "malformed_values"},
    "absent_fields": {"answer_state": "absent_fields"},
    "extra_fields": {"answer_state": "extra_fields"},
    "no_submission": {
        "submission_history": "none",
        "acknowledged": False,
        "persisted": False,
    },
    "multiple_submissions": {"submission_history": "multiple"},
    "reject_then_accept": {"submission_history": "reject_then_accept"},
    "rejection_exhaustion": {"submission_history": "rejection_exhaustion"},
    "winning_acknowledgement_persistence_disagreement": {"persisted": False},
    "cancellation_boundary": {"termination": "cancelled"},
    "timing_boundary": {"termination": "late"},
    "tool_exception": {"exception_stage": "tool"},
    "parser_exception": {"exception_stage": "parser"},
    "validator_exception": {"exception_stage": "validator"},
    "evaluator_exception": {"exception_stage": "evaluator"},
    "context_exhaustion": {"exception_stage": "context"},
    "corrupt_row": {"row_integrity": "corrupt"},
    "missing_population_row": {"row_integrity": "missing"},
    "extra_population_row": {"row_integrity": "extra"},
    "duplicate_population_row": {"row_integrity": "duplicate"},
    "resumed_row": {"row_integrity": "resumed"},
    "post_boundary_row": {"row_integrity": "post_boundary"},
    "model_drift": {"model_identity_bound": False},
    "runtime_drift": {"runtime_identity_bound": False},
    "split_contamination": {"split_clean": False},
    "exposure_contamination": {"exposure_clean": False},
    "incomplete_grounding": {"grounding_complete": False},
    "wrong_statistical_unit": {"statistical_unit_exact": False},
    "wrong_pairing_key": {"pairing_key_exact": False},
    "wrong_pooling": {"pooling_exact": False},
    "wrong_analyzer_classification": {"analyzer_classification_exact": False},
}

if tuple(sorted(_SCENARIO_PATCHES)) != REQUIRED_SCENARIOS:  # pragma: no cover - import guard
    raise RuntimeError("scenario generators differ from the canonical U8 registry")


def _timestamp(case_ordinal: int, record_ordinal: int) -> str:
    value = datetime(2026, 1, 1, tzinfo=UTC) + timedelta(
        seconds=case_ordinal * 16 + record_ordinal
    )
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def _case(
    *,
    case_kind: Literal["scenario", "mutation_control", "mutation_candidate"],
    registry_id: str,
    case_ordinal: int,
) -> SimulationCaseEvidence:
    if case_kind == "scenario":
        expected_class, expected_reason = SCENARIO_EXPECTATIONS[registry_id]
        facts: SimulationFacts = SimulationScenarioFacts(**_SCENARIO_PATCHES[registry_id])
        suffix = "scenario"
    else:
        is_control = case_kind == "mutation_control"
        expected_class = "pass" if is_control else "reject"
        expected_reason = "control_accepted" if is_control else MUTATION_EXPECTATIONS[registry_id]
        dimension = "none" if is_control else registry_id.replace(".", "_")
        expected_value = sha256_digest({"mutation": registry_id, "state": "control"})
        observed_value = (
            expected_value
            if is_control
            else sha256_digest({"mutation": registry_id, "state": "mutant"})
        )
        facts = SimulationMutationFacts(
            fault_active=not is_control,
            mutated_dimension=dimension,
            expected_value_sha256=expected_value,
            observed_value_sha256=observed_value,
        )
        suffix = "control" if is_control else "mutant"
    case_id = f"{registry_id}:{suffix}"
    deterministic_input_sha256 = sha256_digest(
        {"case_kind": case_kind, "registry_id": registry_id, "facts": facts}
    )
    seed = int(deterministic_input_sha256[:8], 16)
    call_id = f"{case_id}:call:0"
    turn_id = f"{case_id}:turn:0"
    ack_id = f"{case_id}:ack:0"
    facts_sha256 = sha256_digest(facts)
    output_sha256 = sha256_digest({"case_id": case_id, "facts_sha256": facts_sha256})
    lifecycle: tuple[SimulationLifecycleRecord, ...] = (
        SimulationLifecycleStarted(
            ordinal=0,
            timestamp=_timestamp(case_ordinal, 0),
            case_id=case_id,
            registry_id=registry_id,
            deterministic_seed=seed,
            deterministic_input_sha256=deterministic_input_sha256,
        ),
        SimulationCallRecord(
            ordinal=1,
            timestamp=_timestamp(case_ordinal, 1),
            case_id=case_id,
            simulated_call_id=call_id,
            request_sha256=deterministic_input_sha256,
            response_sha256=facts_sha256,
        ),
        SimulationTurnRecord(
            ordinal=2,
            timestamp=_timestamp(case_ordinal, 2),
            case_id=case_id,
            simulated_turn_id=turn_id,
            simulated_call_id=call_id,
            input_sha256=deterministic_input_sha256,
            output_sha256=facts_sha256,
        ),
        SimulationAcknowledgementRecord(
            ordinal=3,
            timestamp=_timestamp(case_ordinal, 3),
            case_id=case_id,
            acknowledgement_id=ack_id,
            acknowledged=(
                facts.acknowledged if isinstance(facts, SimulationScenarioFacts) else True
            ),
            simulated_turn_id=turn_id,
        ),
        SimulationPersistenceReceipt(
            ordinal=4,
            timestamp=_timestamp(case_ordinal, 4),
            case_id=case_id,
            persistence_receipt_id=f"{case_id}:persistence:0",
            acknowledgement_id=ack_id,
            persisted=(facts.persisted if isinstance(facts, SimulationScenarioFacts) else True),
            persisted_facts_sha256=facts_sha256,
        ),
        SimulationCostRecord(
            ordinal=5,
            timestamp=_timestamp(case_ordinal, 5),
            case_id=case_id,
        ),
        SimulationOutputRecord(
            ordinal=6,
            timestamp=_timestamp(case_ordinal, 6),
            case_id=case_id,
            facts=facts,
            facts_sha256=facts_sha256,
        ),
        SimulationLifecycleTerminal(
            ordinal=7,
            timestamp=_timestamp(case_ordinal, 7),
            case_id=case_id,
            output_sha256=output_sha256,
        ),
    )
    base = {
        "schema_version": "u8a-simulation-case-evidence/v1",
        "provenance_kind": _PROVENANCE,
        "evidence_class": "simulation_only",
        "case_kind": case_kind,
        "case_id": case_id,
        "registry_id": registry_id,
        "expected_class": expected_class,
        "expected_reason": expected_reason,
        "generator": SimulationGeneratorIdentity(),
        "deterministic_seed": seed,
        "deterministic_input_sha256": deterministic_input_sha256,
        "lifecycle": lifecycle,
    }
    return SimulationCaseEvidence(**base, evidence_sha256=sha256_digest(base))


def generate_simulation_cases() -> tuple[
    tuple[SimulationCaseEvidence, ...], tuple[SimulationCaseEvidence, ...]
]:
    scenarios = tuple(
        _case(case_kind="scenario", registry_id=name, case_ordinal=index)
        for index, name in enumerate(REQUIRED_SCENARIOS)
    )
    offset = len(scenarios)
    mutations = tuple(
        _case(
            case_kind=kind,
            registry_id=name,
            case_ordinal=offset + mutation_index * 2 + kind_index,
        )
        for mutation_index, name in enumerate(REQUIRED_MUTATIONS)
        for kind_index, kind in enumerate(("mutation_control", "mutation_candidate"))
    )
    return scenarios, mutations


def _jsonl(cases: tuple[SimulationCaseEvidence, ...]) -> bytes:
    return b"".join(canonical_json_bytes(case) + b"\n" for case in cases)


def write_simulation_evidence(
    output_dir: Path,
    *,
    authority_commit_sha: str,
    implementation_commit_sha: str,
    dependency_payloads: dict[str, bytes],
) -> WrittenSimulationEvidence:
    """Persist the exact canonical simulation inventory and a binding manifest."""

    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    if any(output_dir.iterdir()):
        raise SimulationEvidenceError("simulation output directory must be empty")
    scenarios, mutations = generate_simulation_cases()
    payloads = {
        "simulation-mutations.jsonl": _jsonl(mutations),
        "simulation-scenarios.jsonl": _jsonl(scenarios),
    }
    for name, payload in payloads.items():
        (output_dir / name).write_bytes(payload)
    dependencies = tuple(
        SimulationDependencyRef(
            repository_path=path,
            sha256=sha256_bytes(payload),
            size_bytes=len(payload),
        )
        for path, payload in sorted(dependency_payloads.items())
    )
    artifacts = tuple(
        SimulationArtifactRef(
            relative_path=cast(Any, name), sha256=sha256_bytes(payload), size_bytes=len(payload)
        )
        for name, payload in sorted(payloads.items())
    )
    base = {
        "schema_version": "u8a-simulation-manifest/v1",
        "provenance_kind": _PROVENANCE,
        "evidence_class": "simulation_only",
        "profile_status": "PRE-FREEZE",
        "use_class": "DEVELOPMENT-ONLY",
        "claim_status": "NOT CLAIM-ELIGIBLE",
        "run_id": sha256_digest(
            {
                "authority_commit_sha": authority_commit_sha,
                "implementation_commit_sha": implementation_commit_sha,
                "generator": SimulationGeneratorIdentity(),
                "scenario_registry": SCENARIO_EXPECTATIONS,
                "mutation_registry": MUTATION_EXPECTATIONS,
            }
        )[:24],
        "authority_commit_sha": authority_commit_sha,
        "implementation_commit_sha": implementation_commit_sha,
        "generator": SimulationGeneratorIdentity(),
        "scenario_registry_sha256": sha256_digest(SCENARIO_EXPECTATIONS),
        "mutation_registry_sha256": sha256_digest(MUTATION_EXPECTATIONS),
        "scenario_ids": REQUIRED_SCENARIOS,
        "mutation_ids": REQUIRED_MUTATIONS,
        "dependencies": dependencies,
        "artifacts": artifacts,
        "external_provider_calls": 0,
        "external_cost_usd_micros": 0,
    }
    manifest = SimulationRunManifest(**base, manifest_sha256=sha256_digest(base))
    manifest_path = output_dir / "simulation-manifest.json"
    manifest_path.write_bytes(canonical_json_bytes(manifest))
    return WrittenSimulationEvidence(manifest_path=manifest_path, manifest=manifest)


def parse_simulation_case_payload(payload: bytes) -> SimulationCaseEvidence:
    try:
        case = SimulationCaseEvidence.model_validate_json(payload)
    except (ValidationError, ValueError) as exc:
        raise SimulationEvidenceError("invalid simulation case evidence") from exc
    if canonical_json_bytes(case) != payload:
        raise SimulationEvidenceError("noncanonical simulation case evidence")
    return case


def _parse_jsonl(payload: bytes, label: str) -> tuple[SimulationCaseEvidence, ...]:
    if not payload or not payload.endswith(b"\n"):
        raise SimulationEvidenceError(f"{label} JSONL is empty or lacks a terminal newline")
    cases: list[SimulationCaseEvidence] = []
    for line in payload.splitlines():
        cases.append(parse_simulation_case_payload(line))
    return tuple(cases)


def load_simulation_evidence(
    manifest_path: Path,
    *,
    dependency_root: Path | None = None,
) -> LoadedSimulationEvidence:
    """Load only canonical simulation evidence and verify every manifest binding."""

    try:
        manifest_payload = manifest_path.read_bytes()
        manifest = SimulationRunManifest.model_validate_json(manifest_payload)
    except (OSError, ValidationError, ValueError) as exc:
        raise SimulationEvidenceError("simulation manifest is invalid") from exc
    if canonical_json_bytes(manifest) != manifest_payload:
        raise SimulationEvidenceError("simulation manifest is noncanonical")
    root = manifest_path.resolve().parent
    loaded: dict[str, bytes] = {}
    for ref in manifest.artifacts:
        path = (root / ref.relative_path).resolve()
        if path.parent != root:
            raise SimulationEvidenceError("simulation artifact escapes its manifest directory")
        try:
            payload = path.read_bytes()
        except OSError as exc:
            raise SimulationEvidenceError("simulation artifact is missing") from exc
        if len(payload) != ref.size_bytes or sha256_bytes(payload) != ref.sha256:
            raise SimulationEvidenceError("simulation artifact size or digest differs")
        loaded[ref.relative_path] = payload
    if dependency_root is not None:
        dependency_root = dependency_root.resolve()
        for ref in manifest.dependencies:
            path = (dependency_root / ref.repository_path).resolve()
            if dependency_root not in path.parents:
                raise SimulationEvidenceError("simulation dependency escapes repository root")
            try:
                payload = path.read_bytes()
            except OSError as exc:
                raise SimulationEvidenceError("simulation dependency is missing") from exc
            if len(payload) != ref.size_bytes or sha256_bytes(payload) != ref.sha256:
                raise SimulationEvidenceError("simulation dependency is dirty or unbound")
    scenarios = _parse_jsonl(loaded["simulation-scenarios.jsonl"], "scenario")
    mutations = _parse_jsonl(loaded["simulation-mutations.jsonl"], "mutation")
    if tuple(case.registry_id for case in scenarios) != REQUIRED_SCENARIOS or any(
        case.case_kind != "scenario" for case in scenarios
    ):
        raise SimulationEvidenceError("scenario inventory is missing, duplicated, or reordered")
    expected_mutations = tuple(
        (name, kind)
        for name in REQUIRED_MUTATIONS
        for kind in ("mutation_control", "mutation_candidate")
    )
    observed_mutations = tuple((case.registry_id, case.case_kind) for case in mutations)
    if observed_mutations != expected_mutations:
        raise SimulationEvidenceError("mutation inventory is missing, duplicated, or reordered")
    return LoadedSimulationEvidence(manifest=manifest, scenarios=scenarios, mutations=mutations)


def replay_simulation_case(case: SimulationCaseEvidence) -> SimulationReplayResult:
    """Reconstruct a persisted simulation case and verify exact lifecycle agreement."""

    expected_types = (
        SimulationLifecycleStarted,
        SimulationCallRecord,
        SimulationTurnRecord,
        SimulationAcknowledgementRecord,
        SimulationPersistenceReceipt,
        SimulationCostRecord,
        SimulationOutputRecord,
        SimulationLifecycleTerminal,
    )
    if len(case.lifecycle) != len(expected_types) or any(
        not isinstance(record, expected)
        for record, expected in zip(case.lifecycle, expected_types, strict=True)
    ):
        raise SimulationEvidenceError("simulation lifecycle order or record population differs")
    if tuple(record.ordinal for record in case.lifecycle) != tuple(range(len(expected_types))):
        raise SimulationEvidenceError("simulation lifecycle order is noncanonical")
    timestamps = tuple(record.timestamp for record in case.lifecycle)
    if timestamps != tuple(sorted(set(timestamps))):
        raise SimulationEvidenceError("simulation lifecycle order has invalid timestamps")
    if any(record.case_id != case.case_id for record in case.lifecycle):
        raise SimulationEvidenceError("simulation lifecycle case binding differs")
    start = cast(SimulationLifecycleStarted, case.lifecycle[0])
    call = cast(SimulationCallRecord, case.lifecycle[1])
    turn = cast(SimulationTurnRecord, case.lifecycle[2])
    acknowledgement = cast(SimulationAcknowledgementRecord, case.lifecycle[3])
    persistence = cast(SimulationPersistenceReceipt, case.lifecycle[4])
    cost = cast(SimulationCostRecord, case.lifecycle[5])
    output = cast(SimulationOutputRecord, case.lifecycle[6])
    terminal = cast(SimulationLifecycleTerminal, case.lifecycle[7])
    if (
        start.registry_id != case.registry_id
        or start.deterministic_seed != case.deterministic_seed
        or start.deterministic_input_sha256 != case.deterministic_input_sha256
        or call.simulated_call_id != turn.simulated_call_id
        or turn.simulated_turn_id != acknowledgement.simulated_turn_id
        or acknowledgement.acknowledgement_id != persistence.acknowledgement_id
        or call.request_sha256 != turn.input_sha256
        or call.response_sha256 != turn.output_sha256
        or turn.output_sha256 != output.facts_sha256
        or persistence.persisted_facts_sha256 != output.facts_sha256
        or terminal.output_sha256
        != sha256_digest({"case_id": case.case_id, "facts_sha256": output.facts_sha256})
    ):
        raise SimulationEvidenceError("simulation lifecycle linkage differs")
    if (
        call.external_provider_contact
        or call.external_cost_usd_micros
        or turn.provider_turn
        or persistence.production_service_receipt
        or output.production_output
        or cost.external_provider_calls
        or cost.external_cost_usd_micros
    ):
        raise SimulationEvidenceError("simulation lifecycle falsely claims production provenance")
    if isinstance(output.facts, SimulationScenarioFacts) and (
        acknowledgement.acknowledged != output.facts.acknowledged
        or persistence.persisted != output.facts.persisted
    ):
        raise SimulationEvidenceError("simulation lifecycle differs from observed scenario facts")
    replay_base = {
        "schema_version": "u8a-simulation-replay/v1",
        "provenance_kind": _PROVENANCE,
        "case_kind": case.case_kind,
        "case_id": case.case_id,
        "registry_id": case.registry_id,
        "facts": output.facts,
        "lifecycle_sha256": sha256_digest(case.lifecycle),
        "persisted_facts_sha256": persistence.persisted_facts_sha256,
        "replayed_facts_sha256": sha256_digest(output.facts),
        "persisted_replay_agree": True,
        "simulated_call_count": 1,
        "external_provider_calls": 0,
        "external_cost_usd_micros": 0,
    }
    return SimulationReplayResult(**replay_base, replay_sha256=sha256_digest(replay_base))


__all__ = [
    "LoadedSimulationEvidence",
    "SimulationAcknowledgementRecord",
    "SimulationCallRecord",
    "SimulationCaseEvidence",
    "SimulationCostRecord",
    "SimulationEvidenceError",
    "SimulationGeneratorIdentity",
    "SimulationMutationFacts",
    "SimulationOutputRecord",
    "SimulationPersistenceReceipt",
    "SimulationReplayResult",
    "SimulationRunManifest",
    "SimulationScenarioFacts",
    "SimulationTurnRecord",
    "WrittenSimulationEvidence",
    "generate_simulation_cases",
    "load_simulation_evidence",
    "parse_simulation_case_payload",
    "replay_simulation_case",
    "write_simulation_evidence",
]
