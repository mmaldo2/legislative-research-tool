"""Proof-first tests for the U8A simulation/production evidence boundary."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from lab.qualification.canaries import (
    MUTATION_EXPECTATIONS,
    REQUIRED_MUTATIONS,
    REQUIRED_SCENARIOS,
    SCENARIO_EXPECTATIONS,
)
from lab.qualification.canonical import canonical_json_bytes, sha256_bytes
from lab.qualification.models import ArtifactRef, AuthorityModel
from lab.qualification.round6_execution import ProviderCallEvent
from lab.qualification.simulation_probes import (
    mutation_probe_input,
    run_mutation_probe,
    run_scenario_probe,
    scenario_probe_input,
)
from lab.qualification.simulation_provenance import (
    SimulationCallRecord,
    SimulationEvidenceError,
    SimulationRunManifest,
    load_simulation_evidence,
    parse_simulation_case_payload,
    replay_simulation_case,
    write_simulation_evidence,
)
from lab.qualification.u8a_development import (
    analyze_u8a_development,
    health_check_simulation,
)

H = "a" * 64


def _production_call() -> ProviderCallEvent:
    return ProviderCallEvent(
        schedule_position=0,
        turn_index=0,
        actual_provider="production-provider",
        local_episode_id="episode-0",
        local_call_id="call-0",
        reservation_event_sha256=H,
        local_dispatched_at="2026-01-01T00:00:00Z",
        local_received_at="2026-01-01T00:00:01Z",
        result="response",
        prompt_token_count=1,
        sampled_token_count=1,
        provider_turn_artifact=ArtifactRef(uri=f"cas://sha256/{H}", sha256=H, size_bytes=1),
        stop_reason="stop",
        reserved_max_spend_usd=Decimal("0.01"),
        spend_usd=Decimal("0.001"),
        billing_status="actual_known",
    )


def _write_bundle(tmp_path: Path):
    return write_simulation_evidence(
        tmp_path,
        authority_commit_sha="1" * 40,
        implementation_commit_sha="2" * 40,
        dependency_payloads={"canaries.py": b"registry", "runner.py": b"runner"},
    )


def _rewrite_manifest(manifest_path: Path, artifact_name: str, payload: bytes) -> None:
    raw = json.loads(manifest_path.read_bytes())
    for artifact in raw["artifacts"]:
        if artifact["relative_path"] == artifact_name:
            artifact["sha256"] = sha256_bytes(payload)
            artifact["size_bytes"] = len(payload)
    raw.pop("manifest_sha256")
    raw["manifest_sha256"] = sha256_bytes(canonical_json_bytes(raw))
    manifest_path.write_bytes(canonical_json_bytes(raw))


def test_simulation_schema_is_not_a_production_authority_subtype(tmp_path: Path) -> None:
    written = _write_bundle(tmp_path)
    loaded = load_simulation_evidence(written.manifest_path)
    call = next(
        record
        for record in loaded.scenarios[0].lifecycle
        if isinstance(record, SimulationCallRecord)
    )

    assert not issubclass(SimulationCallRecord, AuthorityModel)
    assert call.provenance_kind == "deterministic_local_simulation"
    assert call.external_provider_contact is False
    assert call.external_cost_usd_micros == 0

    with pytest.raises(ValidationError):
        ProviderCallEvent.model_validate_json(canonical_json_bytes(call))


def test_simulation_parser_rejects_production_substitution() -> None:
    with pytest.raises(SimulationEvidenceError, match="simulation case"):
        parse_simulation_case_payload(canonical_json_bytes(_production_call()))


def test_lifecycle_ordering_violation_fails_replay(tmp_path: Path) -> None:
    loaded = load_simulation_evidence(_write_bundle(tmp_path).manifest_path)
    case = loaded.scenarios[0]
    reordered = case.model_copy(
        update={"lifecycle": (case.lifecycle[1], case.lifecycle[0], *case.lifecycle[2:])}
    )

    with pytest.raises(SimulationEvidenceError, match="lifecycle order"):
        replay_simulation_case(reordered)


def test_manifest_hash_tampering_fails_before_replay(tmp_path: Path) -> None:
    written = _write_bundle(tmp_path)
    scenario_path = tmp_path / "simulation-scenarios.jsonl"
    scenario_path.write_bytes(scenario_path.read_bytes() + b" ")

    with pytest.raises(SimulationEvidenceError, match="artifact.*digest|size"):
        load_simulation_evidence(written.manifest_path)


@pytest.mark.parametrize("mutation", ["missing", "duplicate"])
def test_missing_or_duplicate_persisted_cases_fail_loudly(tmp_path: Path, mutation: str) -> None:
    written = _write_bundle(tmp_path)
    scenario_path = tmp_path / "simulation-scenarios.jsonl"
    lines = scenario_path.read_bytes().splitlines(keepends=True)
    lines = lines[:-1] if mutation == "missing" else [*lines, lines[0]]
    payload = b"".join(lines)
    scenario_path.write_bytes(payload)
    _rewrite_manifest(written.manifest_path, scenario_path.name, payload)

    with pytest.raises(SimulationEvidenceError, match="scenario inventory"):
        load_simulation_evidence(written.manifest_path)


def test_manifest_cannot_be_relabelled_as_production(tmp_path: Path) -> None:
    written = _write_bundle(tmp_path)
    payload = json.loads(written.manifest_path.read_bytes())
    payload["evidence_class"] = "production"

    with pytest.raises(ValidationError):
        SimulationRunManifest.model_validate(payload)


def test_every_scenario_is_derived_by_a_semantic_probe() -> None:
    observed = {
        scenario: (
            result.observed_class,
            result.observed_reason,
        )
        for scenario in REQUIRED_SCENARIOS
        for result in (run_scenario_probe(scenario, scenario_probe_input(scenario)),)
    }

    assert observed == SCENARIO_EXPECTATIONS


def test_every_mutation_runs_control_and_candidate_boundaries() -> None:
    for mutation in REQUIRED_MUTATIONS:
        control = run_mutation_probe(
            mutation,
            mutation_probe_input(mutation, fault_active=False),
            fault_active=False,
        )
        candidate = run_mutation_probe(
            mutation,
            mutation_probe_input(mutation, fault_active=True),
            fault_active=True,
        )

        assert (control.observed_class, control.observed_reason) == (
            "pass",
            "control_accepted",
        )
        assert (candidate.observed_class, candidate.observed_reason) == (
            "reject",
            MUTATION_EXPECTATIONS[mutation],
        )


def test_mutant_survives_when_candidate_executes_control_input() -> None:
    mutation = "boolean.coercion"
    survivor = run_mutation_probe(
        mutation,
        mutation_probe_input(mutation, fault_active=False),
        fault_active=False,
    )

    assert survivor.observed_class == "pass"
    assert survivor.observed_reason == "control_accepted"


def test_mutation_control_and_candidate_share_input_and_reject_cross_binding() -> None:
    for mutation in REQUIRED_MUTATIONS:
        assert mutation_probe_input(mutation, fault_active=False) == mutation_probe_input(
            mutation, fault_active=True
        )

    with pytest.raises(ValueError, match="operation/variant binding"):
        run_mutation_probe(
            "boolean.coercion",
            mutation_probe_input("dependency.identity_substitution"),
            fault_active=True,
        )


def test_mutation_survival_blocks_the_analyzer(tmp_path: Path) -> None:
    loaded = load_simulation_evidence(_write_bundle(tmp_path).manifest_path)
    replays = [replay_simulation_case(case) for case in (*loaded.scenarios, *loaded.mutations)]
    candidate_index = next(
        index for index, replay in enumerate(replays) if replay.case_kind == "mutation_candidate"
    )
    replays[candidate_index] = replays[candidate_index].model_copy(
        update={"observed_class": "pass", "observed_reason": "control_accepted"}
    )

    health = health_check_simulation(tuple(replays))
    assert health.mutation_outcomes[0].killed is False
    assert health.mutation_outcomes[0].observed_reason == "mutation_survived"
    with pytest.raises(SimulationEvidenceError, match="mutation survival"):
        analyze_u8a_development(health)


def test_noncanonical_timestamp_is_rejected() -> None:
    payload = {
        "schema_version": "u8a-simulation-call/v1",
        "provenance_kind": "deterministic_local_simulation",
        "record_type": "simulation_call",
        "ordinal": 1,
        "timestamp": "2026-01-01 00:00:00",
        "case_id": "case",
        "simulated_call_id": "call",
        "operation": "deterministic_canary_step",
        "request_sha256": H,
        "response_sha256": H,
        "external_provider_contact": False,
        "external_cost_usd_micros": 0,
    }

    with pytest.raises(ValidationError, match="timestamp"):
        SimulationCallRecord.model_validate(payload)
