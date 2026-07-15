"""Wire-identity tests for the U7r2 Round-6 execution ledger."""

from decimal import Decimal

import pytest
from pydantic import ValidationError

from lab.qualification.canonical import canonical_json_bytes, sha256_digest
from lab.qualification.models import ArtifactRef
from lab.qualification.round6_execution import (
    _REQUIRED_START_AUTHORITIES,
    IncidentEvent,
    LedgerEvent,
    NamedAuthorityRef,
    RunLedger,
    RunStart,
    RunTerminalEvent,
    make_ledger_event,
)


def _artifact(index: int) -> ArtifactRef:
    digest = format(index, "064x")
    return ArtifactRef(
        uri=f"cas://sha256/{digest}",
        sha256=digest,
        size_bytes=1,
    )


def _run_start() -> RunStart:
    return RunStart(
        run_id="u7r2-schema-version-test",
        experiment_id="round6-pairwise2-u7r2",
        experiment_spec_sha256="a" * 64,
        execution_environment_sha256="b" * 64,
        authenticated_spec_authority_sha256="c" * 64,
        promotion_authentication_sha256="d" * 64,
        registry_start_sha256="e" * 64,
        created_at="2026-07-14T12:00:00Z",
        expected_request_count=381,
        expected_request_set_sha256="f" * 64,
        authority_refs=tuple(
            NamedAuthorityRef(name=name, artifact=_artifact(index + 1))
            for index, name in enumerate(_REQUIRED_START_AUTHORITIES)
        ),
    )


def _aborted_ledger() -> RunLedger:
    start = _run_start()
    incident = IncidentEvent(
        incident_id="apparatus-0",
        classification="apparatus_failure",
        code="schema-version-test",
        evidence_artifact=_artifact(100),
        detected_at="2026-07-14T12:00:01Z",
    )
    first = make_ledger_event(0, start.digest(), incident)
    terminal = RunTerminalEvent(
        status="aborted",
        reason="apparatus_failure",
        completed_request_count=0,
        total_actual_spend_usd=Decimal(0),
        total_worst_case_spend_usd=Decimal(0),
        total_spend_cents=0,
        incident_ids=(incident.incident_id,),
        ended_at="2026-07-14T12:00:02Z",
    )
    second = make_ledger_event(1, first.event_sha256, terminal)
    return RunLedger(
        start=start,
        events=(first, second),
        tail_sha256=second.event_sha256,
    )


def test_u7r2_v2_event_and_run_ledger_round_trip_canonically():
    ledger = _aborted_ledger()

    assert ledger.schema_version == "round6-run-ledger/v2"
    assert all(event.schema_version == "round6-run-ledger-event/v2" for event in ledger.events)
    assert RunLedger.model_validate_json(canonical_json_bytes(ledger)) == ledger
    assert all(
        LedgerEvent.model_validate_json(canonical_json_bytes(event)) == event
        for event in ledger.events
    )


def test_pre_u7r2_v1_event_is_explicitly_rejected_before_union_coercion():
    start = _run_start()
    legacy_base = {
        "schema_version": "round6-run-ledger-event/v1",
        "sequence": 0,
        "previous_event_sha256": start.digest(),
        "payload": {
            "event_type": "request_started",
            "schedule_position": 0,
            "actual_provider": "thinking-machines-tinker",
            "provider_request_id": "legacy-provider-request-0",
            "conversation_id": "legacy-conversation-0",
            "request_envelope_sha256": "1" * 64,
            "decoding_config_sha256": "2" * 64,
            "request_nonce_sha256": "3" * 64,
            "local_dispatched_at": "2026-07-14T12:00:01Z",
            "resumed": False,
            "replacement": False,
        },
    }
    legacy = {**legacy_base, "event_sha256": sha256_digest(legacy_base)}

    with pytest.raises(ValidationError, match="unsupported pre-U7r2 draft"):
        LedgerEvent.model_validate(legacy)


def test_pre_u7r2_v1_run_ledger_is_never_interpreted_as_v2():
    ledger = _aborted_ledger()
    legacy = {**ledger.model_dump(mode="json"), "schema_version": "round6-run-ledger/v1"}

    with pytest.raises(ValidationError, match="unsupported pre-U7r2 draft"):
        RunLedger.model_validate(legacy)
