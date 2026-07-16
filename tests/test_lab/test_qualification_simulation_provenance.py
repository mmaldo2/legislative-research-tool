"""Proof-first tests for the U8A simulation/production evidence boundary."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from lab.qualification.canonical import canonical_json_bytes, sha256_bytes
from lab.qualification.models import ArtifactRef, AuthorityModel
from lab.qualification.round6_execution import ProviderCallEvent
from lab.qualification.simulation_provenance import (
    SimulationCallRecord,
    SimulationEvidenceError,
    SimulationRunManifest,
    load_simulation_evidence,
    parse_simulation_case_payload,
    replay_simulation_case,
    write_simulation_evidence,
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
        provider_turn_artifact=ArtifactRef(
            uri=f"cas://sha256/{H}", sha256=H, size_bytes=1
        ),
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
