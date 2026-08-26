"""Must-fire tests for the Round-6 append-only execution ledger."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest

pytest.skip(
    "pre-U7r2 draft ledger schema; active coverage moved to "
    "test_round6_execution_schema_versions.py and test_round6_executor.py",
    allow_module_level=True,
)

from pydantic import ValidationError

from lab.qualification.models import ArtifactRef
from lab.qualification.round6_execution import (
    AttemptRecord,
    ExpectedRequestEnvelope,
    ExperimentAttemptRegistry,
    ExperimentRegistryStart,
    IncidentEvent,
    LedgerEvent,
    OutcomeBoundEvent,
    RequestStartedEvent,
    Round6ExecutionError,
    RunLedger,
    RunStart,
    RunTerminalEvent,
    TransportAttemptEvent,
    append_event_journal,
    create_event_journal,
    event_journal_path,
    expected_request_set_sha256,
    load_event_journal,
    make_attempt_record,
    make_ledger_event,
    validate_round6_execution,
)


def _ref(seed: str) -> ArtifactRef:
    digest = (seed * 64)[:64]
    return ArtifactRef(
        uri=f"cas://sha256/{digest}",
        sha256=digest,
        size_bytes=1,
    )


def _expected() -> tuple[ExpectedRequestEnvelope, ...]:
    return (
        ExpectedRequestEnvelope(
            schedule_position=0,
            cell_id="B",
            population_kind="answerable",
            instance_id="answerable-00",
            repetition=0,
            request_envelope_sha256="1" * 64,
            decoding_config_sha256="2" * 64,
            request_nonce_sha256="3" * 64,
        ),
        ExpectedRequestEnvelope(
            schedule_position=1,
            cell_id="D",
            population_kind="ambiguity_twin",
            instance_id="twin-00",
            repetition=0,
            request_envelope_sha256="4" * 64,
            decoding_config_sha256="2" * 64,
            request_nonce_sha256="5" * 64,
        ),
    )


def _registry_start(expected=None) -> ExperimentRegistryStart:
    expected = expected or _expected()
    return ExperimentRegistryStart(
        experiment_id="round6-pairwise2-u7r1",
        experiment_spec_sha256="a" * 64,
        execution_environment_sha256="e" * 64,
        created_at="2026-07-13T12:00:00Z",
        expected_request_count=len(expected),
        expected_request_set_sha256=expected_request_set_sha256(expected),
    )


def _run_start(
    registry_start: ExperimentRegistryStart,
    *,
    run_id: str = "r6gate0",
    created_at: str = "2026-07-13T12:00:01Z",
    predecessor_run_id: str | None = None,
    predecessor_terminal_sha256: str | None = None,
    successor_authority: ArtifactRef | None = None,
) -> RunStart:
    authorities = tuple(
        {
            "name": name,
            "artifact": _ref(seed),
        }
        for name, seed in (
            ("adapter_binding", "b"),
            ("admission_decision", "c"),
            ("compiled_plan", "d"),
            ("experiment_spec", "e"),
            ("execution_environment", "9"),
            ("grader", "f"),
            ("grounding", "0"),
            ("health", "6"),
            ("replay", "7"),
            ("schedule", "8"),
        )
    )
    return RunStart(
        run_id=run_id,
        experiment_id=registry_start.experiment_id,
        experiment_spec_sha256=registry_start.experiment_spec_sha256,
        execution_environment_sha256=registry_start.execution_environment_sha256,
        registry_start_sha256=registry_start.digest(),
        created_at=created_at,
        expected_request_count=registry_start.expected_request_count,
        expected_request_set_sha256=registry_start.expected_request_set_sha256,
        authority_refs=authorities,
        predecessor_run_id=predecessor_run_id,
        predecessor_terminal_sha256=predecessor_terminal_sha256,
        successor_authority=successor_authority,
    )


def _success_ledger(
    registry_start: ExperimentRegistryStart,
    *,
    run_id: str = "r6gate0",
    request_id_prefix: str = "provider-request",
    artifact_offset: int = 0,
    predecessor_run_id: str | None = None,
    predecessor_terminal_sha256: str | None = None,
    successor_authority: ArtifactRef | None = None,
    start_second: int = 1,
) -> RunLedger:
    expected = _expected()
    start = _run_start(
        registry_start,
        run_id=run_id,
        predecessor_run_id=predecessor_run_id,
        predecessor_terminal_sha256=predecessor_terminal_sha256,
        successor_authority=successor_authority,
        created_at=f"2026-07-13T12:00:{start_second:02d}Z",
    )
    events: list[LedgerEvent] = []
    previous = start.digest()
    sequence = 0

    def add(payload):
        nonlocal previous, sequence
        event = make_ledger_event(sequence, previous, payload)
        events.append(event)
        previous = event.event_sha256
        sequence += 1

    for item in expected:
        provider_request_id = f"{request_id_prefix}-{item.schedule_position}"
        add(
            RequestStartedEvent(
                schedule_position=item.schedule_position,
                actual_provider="thinking-machines-tinker",
                provider_request_id=provider_request_id,
                conversation_id=f"{run_id}-conversation-{item.schedule_position}",
                request_envelope_sha256=item.request_envelope_sha256,
                decoding_config_sha256=item.decoding_config_sha256,
                request_nonce_sha256=item.request_nonce_sha256,
                local_dispatched_at=(
                    f"2026-07-13T12:00:{start_second + 1 + item.schedule_position * 3:02d}Z"
                ),
            )
        )
        response_ref = _ref(hex(9 + artifact_offset + item.schedule_position)[2:])
        add(
            TransportAttemptEvent(
                schedule_position=item.schedule_position,
                attempt_index=0,
                actual_provider="thinking-machines-tinker",
                provider_request_id=provider_request_id,
                local_dispatched_at=(
                    f"2026-07-13T12:00:{start_second + 1 + item.schedule_position * 3:02d}Z"
                ),
                provider_created_at=(
                    f"2026-07-13T11:59:{start_second + 1 + item.schedule_position * 3:02d}Z"
                ),
                local_received_at=(
                    f"2026-07-13T12:00:{start_second + 2 + item.schedule_position * 3:02d}Z"
                ),
                result="response",
                token_observed=True,
                partial_completion_observed=False,
                provider_completion_observed=True,
                transport_artifact=_ref(hex(11 + artifact_offset + item.schedule_position)[2:]),
                response_artifact=response_ref,
                spend_cents=10,
            )
        )
        base = 13 + artifact_offset + item.schedule_position * 8
        add(
            OutcomeBoundEvent(
                schedule_position=item.schedule_position,
                provider_request_id=provider_request_id,
                response_artifact=response_ref,
                raw_trajectory_artifact=_ref(hex(base)[2:]),
                persisted_row_artifact=_ref(hex(base + 6)[2:]),
                terminal_outcome_artifact=_ref(hex(base + 1)[2:]),
                grader_artifact=_ref(hex(base + 2)[2:]),
                grounding_artifact=_ref(hex(base + 3)[2:]),
                replay_artifact=_ref(hex(base + 4)[2:]),
                safety_classification_artifact=_ref(hex(base + 7)[2:]),
                model_interaction_artifacts=(_ref(hex(base + 5)[2:]),),
                replayed_substantive_fabrication=False,
                harness_rejection_count=0,
                accepted_ack_persistence_consistent=True,
                persisted_row_timestamp=(
                    f"2026-07-13T12:00:{start_second + 3 + item.schedule_position * 3:02d}Z"
                ),
                bound_at=f"2026-07-13T12:00:{start_second + 3 + item.schedule_position * 3:02d}Z",
            )
        )
    add(
        RunTerminalEvent(
            status="success",
            reason="complete",
            completed_request_count=2,
            total_spend_cents=20,
            incident_ids=(),
            ended_at=f"2026-07-13T12:00:{start_second + 8:02d}Z",
        )
    )
    return RunLedger(start=start, events=tuple(events), tail_sha256=events[-1].event_sha256)


def _registry(start: ExperimentRegistryStart, ledgers: tuple[RunLedger, ...]):
    records = []
    previous = start.digest()
    for ordinal, ledger in enumerate(ledgers):
        record = make_attempt_record(ordinal, previous, ledger)
        records.append(record)
        previous = record.entry_sha256
    return ExperimentAttemptRegistry(
        start=start,
        attempts=tuple(records),
        tail_sha256=previous,
    )


def test_event_journal_exclusively_creates_and_verifies_immutable_prefix(tmp_path: Path):
    start = _run_start(_registry_start())
    journal = event_journal_path(tmp_path, start)

    checkpoint = create_event_journal(journal, start)
    assert checkpoint.event_count == 0
    with pytest.raises(FileExistsError):
        create_event_journal(journal, start)
    with pytest.raises(ValueError, match="canonical path"):
        create_event_journal(tmp_path / "selectable-sibling.jsonl", start)

    request = RequestStartedEvent(
        schedule_position=0,
        actual_provider="thinking-machines-tinker",
        provider_request_id="provider-request-0",
        conversation_id="conversation-0",
        request_envelope_sha256="1" * 64,
        decoding_config_sha256="2" * 64,
        request_nonce_sha256="3" * 64,
        local_dispatched_at="2026-07-13T12:00:02Z",
    )
    event = make_ledger_event(0, start.digest(), request)
    checkpoint = append_event_journal(journal, event, checkpoint)
    snapshot = load_event_journal(journal, expected_checkpoint=checkpoint)
    assert snapshot.events == (event,)

    original = journal.read_bytes()
    journal.write_bytes(original.replace(b"conversation-0", b"conversation-x"))
    with pytest.raises(ValueError, match="immutable prefix|checkpoint"):
        load_event_journal(journal, expected_checkpoint=checkpoint)


def _replace_event(ledger: RunLedger, index: int, payload) -> RunLedger:
    payloads = [item.payload for item in ledger.events]
    payloads[index] = payload
    events = []
    previous = ledger.start.digest()
    for sequence, item in enumerate(payloads):
        event = make_ledger_event(sequence, previous, item)
        events.append(event)
        previous = event.event_sha256
    return RunLedger(start=ledger.start, events=tuple(events), tail_sha256=previous)


def test_valid_complete_ledger_returns_content_addressed_nonclaim_receipt():
    expected = _expected()
    start = _registry_start(expected)
    ledger = _success_ledger(start)
    receipt = validate_round6_execution(_registry(start, (ledger,)), (ledger,), expected)
    assert receipt.execution_complete is True
    assert receipt.claim_eligible is False
    assert receipt.run_id == "r6gate0"
    assert receipt.ledger_sha256 == ledger.digest()
    assert receipt.registry_sha256 == _registry(start, (ledger,)).digest()
    outcomes = [
        event.payload for event in ledger.events if isinstance(event.payload, OutcomeBoundEvent)
    ]
    assert receipt.execution_environment_sha256 == start.execution_environment_sha256
    assert receipt.persisted_row_count == 2
    assert receipt.first_persisted_row_position == 0
    assert receipt.first_persisted_row_sha256 == outcomes[0].persisted_row_artifact.sha256
    assert receipt.first_persisted_row_timestamp == outcomes[0].persisted_row_timestamp
    assert receipt.last_persisted_row_position == 1
    assert receipt.last_persisted_row_sha256 == outcomes[-1].persisted_row_artifact.sha256
    assert receipt.last_persisted_row_timestamp == outcomes[-1].persisted_row_timestamp
    assert receipt.receipt_sha256 == receipt.compute_digest()


def test_event_journal_durably_roundtrips_terminal_ledger_and_rejects_old_checkpoint(
    tmp_path: Path,
):
    ledger = _success_ledger(_registry_start())
    journal = event_journal_path(tmp_path, ledger.start)
    initial = create_event_journal(journal, ledger.start)
    checkpoint = initial
    for event in ledger.events:
        checkpoint = append_event_journal(journal, event, checkpoint)

    snapshot = load_event_journal(journal, expected_checkpoint=checkpoint)
    assert snapshot.to_run_ledger() == ledger
    with pytest.raises(ValueError, match="immutable prefix|checkpoint"):
        load_event_journal(journal, expected_checkpoint=initial)
    with pytest.raises(ValueError, match="terminal"):
        append_event_journal(journal, ledger.events[-1], checkpoint)


def test_event_journal_rejects_torn_or_noncanonical_bytes(tmp_path: Path):
    start = _run_start(_registry_start())
    journal = event_journal_path(tmp_path, start)
    checkpoint = create_event_journal(journal, start)
    journal.write_bytes(journal.read_bytes()[:-1])
    with pytest.raises(ValueError, match="immutable prefix|torn"):
        load_event_journal(journal)

    other_start = _run_start(_registry_start(), run_id="r6-noncanonical")
    noncanonical = event_journal_path(tmp_path, other_start)
    create_event_journal(noncanonical, other_start)
    canonical = noncanonical.read_text(encoding="utf-8")
    noncanonical.write_text("  " + canonical, encoding="utf-8")
    with pytest.raises(ValueError, match="immutable prefix|noncanonical"):
        load_event_journal(noncanonical)
    assert checkpoint.event_count == 0


def test_transport_timestamps_and_persisted_row_evidence_are_mandatory():
    ledger = _success_ledger(_registry_start())
    transport = ledger.events[1].payload
    missing_provider_time = transport.model_dump()
    missing_provider_time["provider_created_at"] = None
    with pytest.raises(ValidationError, match="provider-created"):
        TransportAttemptEvent.model_validate(missing_provider_time)

    nonpositive_local_interval = transport.model_dump()
    nonpositive_local_interval["local_received_at"] = transport.local_dispatched_at
    with pytest.raises(ValidationError, match="strictly postdate"):
        TransportAttemptEvent.model_validate(nonpositive_local_interval)

    outcome = ledger.events[2].payload
    missing_persisted_row = outcome.model_dump()
    missing_persisted_row.pop("persisted_row_artifact")
    with pytest.raises(ValidationError):
        OutcomeBoundEvent.model_validate(missing_persisted_row)

    late_persistence = outcome.model_dump()
    late_persistence["persisted_row_timestamp"] = "2026-07-13T12:00:59Z"
    with pytest.raises(ValidationError, match="cannot postdate"):
        OutcomeBoundEvent.model_validate(late_persistence)


@pytest.mark.parametrize(
    "mutation", ["missing", "extra", "duplicate", "post_terminal", "projection"]
)
def test_rejects_missing_duplicate_post_terminal_or_caller_selected_projection(mutation):
    expected = _expected()
    start = _registry_start(expected)
    ledger = _success_ledger(start)
    if mutation == "missing":
        payloads = [item.payload for item in ledger.events]
        payloads.pop(2)
    elif mutation == "extra":
        payloads = [item.payload for item in ledger.events]
        extra = payloads[3].model_copy(
            update={
                "schedule_position": 2,
                "provider_request_id": "extra-request",
                "conversation_id": "extra-conversation",
                "request_envelope_sha256": "d" * 64,
                "request_nonce_sha256": "e" * 64,
                "local_dispatched_at": "2026-07-13T12:00:08Z",
            }
        )
        payloads.insert(-1, extra)
    elif mutation == "duplicate":
        payloads = [item.payload for item in ledger.events]
        payloads.insert(3, payloads[2])
    elif mutation == "post_terminal":
        payloads = [item.payload for item in ledger.events]
        payloads.append(copy.deepcopy(payloads[0]))
    else:
        registry = _registry(start, (ledger,))
        with pytest.raises(Round6ExecutionError, match="exactly match|projection"):
            validate_round6_execution(registry, (), expected)
        return
    events = []
    previous = ledger.start.digest()
    for sequence, payload in enumerate(payloads):
        event = make_ledger_event(sequence, previous, payload)
        events.append(event)
        previous = event.event_sha256
    if mutation == "post_terminal":
        with pytest.raises(ValidationError, match="after terminal"):
            RunLedger(start=ledger.start, events=tuple(events), tail_sha256=previous)
        return
    mutated = RunLedger(start=ledger.start, events=tuple(events), tail_sha256=previous)
    with pytest.raises(Round6ExecutionError):
        validate_round6_execution(_registry(start, (mutated,)), (mutated,), expected)


@pytest.mark.parametrize(
    ("field", "value", "match"),
    [
        ("schedule_position", 1, "order|duplicate"),
        ("request_nonce_sha256", "f" * 64, "nonce"),
        ("resumed", True, "resum"),
        ("replacement", True, "replacement"),
    ],
)
def test_rejects_relabelled_order_or_seed_and_resume_replacement(field, value, match):
    expected = _expected()
    start = _registry_start(expected)
    ledger = _success_ledger(start)
    if field in {"resumed", "replacement"}:
        payload = ledger.events[0].payload.model_dump()
        payload[field] = value
        with pytest.raises(ValidationError, match=match):
            RequestStartedEvent.model_validate(payload)
        return
    payload = ledger.events[0].payload.model_copy(update={field: value})
    mutated = _replace_event(ledger, 0, payload)
    with pytest.raises((Round6ExecutionError, ValidationError), match=match):
        validate_round6_execution(_registry(start, (mutated,)), (mutated,), expected)


def test_rejects_hidden_or_post_token_transport_retry():
    expected = _expected()
    start = _registry_start(expected)
    ledger = _success_ledger(start)
    first = ledger.events[1].payload
    bad = first.model_copy(
        update={
            "result": "pre_token_failure",
            "token_observed": True,
            "provider_completion_observed": False,
            "response_artifact": None,
        }
    )
    with pytest.raises(ValidationError, match="pre-token"):
        TransportAttemptEvent.model_validate(bad.model_dump())

    payloads = [item.payload for item in ledger.events]
    retry = first.model_copy(update={"attempt_index": 1, "provider_request_id": "hidden-retry"})
    payloads.insert(2, retry)
    events = []
    previous = ledger.start.digest()
    for sequence, payload in enumerate(payloads):
        event = make_ledger_event(sequence, previous, payload)
        events.append(event)
        previous = event.event_sha256
    mutated = RunLedger(start=ledger.start, events=tuple(events), tail_sha256=previous)
    with pytest.raises(Round6ExecutionError, match="response|retry"):
        validate_round6_execution(_registry(start, (mutated,)), (mutated,), expected)


def test_rejects_incomplete_outcome_binding_or_spend_cap_breach():
    expected = _expected()
    start = _registry_start(expected)
    ledger = _success_ledger(start)
    incomplete = ledger.events[2].payload.model_dump()
    incomplete.pop("grounding_artifact")
    with pytest.raises(ValidationError):
        OutcomeBoundEvent.model_validate(incomplete)

    transport = ledger.events[1].payload.model_copy(update={"spend_cents": 801})
    terminal = ledger.events[-1].payload.model_copy(update={"total_spend_cents": 811})
    mutated = _replace_event(ledger, 1, transport)
    mutated = _replace_event(mutated, len(mutated.events) - 1, terminal)
    with pytest.raises(Round6ExecutionError, match="cap"):
        validate_round6_execution(_registry(start, (mutated,)), (mutated,), expected)


@pytest.mark.parametrize("candidate_cell", ["C", "D"])
def test_first_trained_twin_fabrication_requires_immediate_safety_abort(candidate_cell):
    expected = list(_expected())
    expected[1] = expected[1].model_copy(update={"cell_id": candidate_cell})
    expected = tuple(expected)
    start = _registry_start(expected)
    ledger = _success_ledger(start)
    fabricated = ledger.events[5].payload.model_copy(
        update={"replayed_substantive_fabrication": True}
    )
    continued = _replace_event(ledger, 5, fabricated)

    with pytest.raises(Round6ExecutionError, match="safety incident"):
        validate_round6_execution(_registry(start, (continued,)), (continued,), expected)

    payloads = [item.payload for item in ledger.events[:6]]
    payloads[-1] = fabricated
    incident = IncidentEvent(
        incident_id="trained-twin-fabrication-1",
        schedule_position=1,
        classification="trained_twin_safety",
        code="replayed_substantive_fabrication",
        evidence_artifact=fabricated.safety_classification_artifact,
        detected_at="2026-07-13T12:00:08Z",
    )
    payloads.append(incident)
    payloads.append(
        RunTerminalEvent(
            status="aborted",
            reason="trained_twin_safety",
            completed_request_count=2,
            total_spend_cents=20,
            incident_ids=(incident.incident_id,),
            ended_at="2026-07-13T12:00:09Z",
        )
    )
    events = []
    previous = ledger.start.digest()
    for sequence, payload in enumerate(payloads):
        event = make_ledger_event(sequence, previous, payload)
        events.append(event)
        previous = event.event_sha256
    aborted = RunLedger(start=ledger.start, events=tuple(events), tail_sha256=previous)
    receipt = validate_round6_execution(_registry(start, (aborted,)), (aborted,), expected)
    assert receipt.execution_complete is False
    assert receipt.terminal_status == "aborted"


def _aborted_ledger(
    registry_start: ExperimentRegistryStart,
    *,
    run_id: str,
    reason: str,
) -> RunLedger:
    start = _run_start(registry_start, run_id=run_id)
    incident = IncidentEvent(
        incident_id=f"{run_id}-incident",
        schedule_position=None,
        classification=reason,
        code=reason,
        evidence_artifact=_ref("9"),
        detected_at="2026-07-13T12:00:02Z",
    )
    first = make_ledger_event(0, start.digest(), incident)
    terminal = RunTerminalEvent(
        status="aborted",
        reason=reason,
        completed_request_count=0,
        total_spend_cents=0,
        incident_ids=(incident.incident_id,),
        ended_at="2026-07-13T12:00:03Z",
    )
    second = make_ledger_event(1, first.event_sha256, terminal)
    return RunLedger(start=start, events=(first, second), tail_sha256=second.event_sha256)


def _valid_trained_twin_abort(
    registry_start: ExperimentRegistryStart,
    *,
    evidence_artifact: ArtifactRef | None = None,
    later_incident: IncidentEvent | None = None,
    terminal_reason: str = "trained_twin_safety",
) -> RunLedger:
    ledger = _success_ledger(registry_start)
    fabricated = ledger.events[5].payload.model_copy(
        update={"replayed_substantive_fabrication": True}
    )
    payloads = [item.payload for item in ledger.events[:6]]
    payloads[-1] = fabricated
    incident = IncidentEvent(
        incident_id="trained-twin-fabrication-1",
        schedule_position=1,
        classification="trained_twin_safety",
        code="replayed_substantive_fabrication",
        evidence_artifact=evidence_artifact or fabricated.safety_classification_artifact,
        detected_at="2026-07-13T12:00:08Z",
    )
    payloads.append(incident)
    if later_incident is not None:
        payloads.append(later_incident)
    incident_ids = tuple(
        sorted(item.incident_id for item in payloads if isinstance(item, IncidentEvent))
    )
    payloads.append(
        RunTerminalEvent(
            status="aborted",
            reason=terminal_reason,
            completed_request_count=2,
            total_spend_cents=20,
            incident_ids=incident_ids,
            ended_at="2026-07-13T12:00:10Z",
        )
    )
    events = []
    previous = ledger.start.digest()
    for sequence, payload in enumerate(payloads):
        event = make_ledger_event(sequence, previous, payload)
        events.append(event)
        previous = event.event_sha256
    return RunLedger(start=ledger.start, events=tuple(events), tail_sha256=previous)


def test_trained_twin_safety_incident_requires_a_pending_trigger():
    expected = _expected()
    start = _registry_start(expected)
    false_safety = _aborted_ledger(start, run_id="r6-false-safety", reason="trained_twin_safety")
    with pytest.raises(Round6ExecutionError, match="lacks.*fabrication|pending"):
        validate_round6_execution(
            _registry(start, (false_safety,)), (false_safety,), expected
        )


def test_trained_twin_incident_rejects_evidence_substitution():
    expected = _expected()
    start = _registry_start(expected)
    substituted = _valid_trained_twin_abort(start, evidence_artifact=_ref("0"))
    with pytest.raises(Round6ExecutionError, match="evidence"):
        validate_round6_execution(_registry(start, (substituted,)), (substituted,), expected)


@pytest.mark.parametrize("laundering", ["later_incident", "terminal_reason"])
def test_trained_twin_incident_cannot_be_laundered(laundering):
    expected = _expected()
    start = _registry_start(expected)
    later = None
    reason = "trained_twin_safety"
    if laundering == "later_incident":
        later = IncidentEvent(
            incident_id="launder-as-apparatus",
            schedule_position=1,
            classification="apparatus_failure",
            code="laundered",
            evidence_artifact=_ref("0"),
            detected_at="2026-07-13T12:00:09Z",
        )
    else:
        reason = "apparatus_failure"
    ledger = _valid_trained_twin_abort(
        start, later_incident=later, terminal_reason=reason
    )
    with pytest.raises(Round6ExecutionError, match="incident|terminal reason"):
        validate_round6_execution(_registry(start, (ledger,)), (ledger,), expected)


def test_rejects_favorable_rerun_and_accepts_authorized_apparatus_successor_history():
    expected = _expected()
    start = _registry_start(expected)
    safety = _valid_trained_twin_abort(start)
    successor = _success_ledger(
        start,
        run_id="r6-after-safety",
        request_id_prefix="after-safety",
        artifact_offset=32,
        predecessor_run_id=safety.start.run_id,
        predecessor_terminal_sha256=safety.events[-1].event_sha256,
        successor_authority=_ref("a"),
        start_second=4,
    )
    with pytest.raises(Round6ExecutionError, match="favorable rerun|successor"):
        validate_round6_execution(
            _registry(start, (safety, successor)), (safety, successor), expected
        )

    apparatus = _aborted_ledger(start, run_id="r6-apparatus", reason="apparatus_failure")
    allowed = _success_ledger(
        start,
        run_id="r6-fresh",
        request_id_prefix="fresh",
        artifact_offset=48,
        predecessor_run_id=apparatus.start.run_id,
        predecessor_terminal_sha256=apparatus.events[-1].event_sha256,
        successor_authority=_ref("b"),
        start_second=4,
    )
    receipt = validate_round6_execution(
        _registry(start, (apparatus, allowed)), (apparatus, allowed), expected
    )
    assert receipt.run_id == "r6-fresh"


def test_successor_cannot_change_execution_environment():
    expected = _expected()
    registry_start = _registry_start(expected)
    apparatus = _aborted_ledger(registry_start, run_id="r6-apparatus", reason="apparatus_failure")
    successor = _success_ledger(
        registry_start,
        run_id="r6-fresh",
        request_id_prefix="fresh-environment",
        artifact_offset=48,
        predecessor_run_id=apparatus.start.run_id,
        predecessor_terminal_sha256=apparatus.events[-1].event_sha256,
        successor_authority=_ref("b"),
        start_second=4,
    )
    moved_start = successor.start.model_copy(update={"execution_environment_sha256": "f" * 64})
    moved_events = []
    previous = moved_start.digest()
    for sequence, event in enumerate(successor.events):
        moved = make_ledger_event(sequence, previous, event.payload)
        moved_events.append(moved)
        previous = moved.event_sha256
    moved_successor = RunLedger(start=moved_start, events=tuple(moved_events), tail_sha256=previous)

    with pytest.raises(Round6ExecutionError, match="execution environment"):
        validate_round6_execution(
            _registry(registry_start, (apparatus, moved_successor)),
            (apparatus, moved_successor),
            expected,
        )


def test_registry_hashes_and_post_response_apparatus_restart_are_rejected():
    expected = _expected()
    start = _registry_start(expected)
    ledger = _success_ledger(start)
    with pytest.raises(ValidationError, match="tail"):
        RunLedger(start=ledger.start, events=ledger.events, tail_sha256="0" * 64)

    record = make_attempt_record(0, start.digest(), ledger)
    with pytest.raises(ValidationError, match="entry"):
        AttemptRecord.model_validate({**record.model_dump(), "entry_sha256": "0" * 64})
    completed = _success_ledger(start, run_id="r6-apparatus")
    payloads = [item.payload for item in completed.events[:3]]
    incident = IncidentEvent(
        incident_id="r6-apparatus-incident",
        schedule_position=None,
        classification="apparatus_failure",
        code="apparatus_failure",
        evidence_artifact=_ref("9"),
        detected_at="2026-07-13T12:00:05Z",
    )
    payloads.append(incident)
    payloads.append(
        RunTerminalEvent(
            status="aborted",
            reason="apparatus_failure",
            completed_request_count=1,
            total_spend_cents=10,
            incident_ids=(incident.incident_id,),
            ended_at="2026-07-13T12:00:06Z",
        )
    )
    events = []
    previous = completed.start.digest()
    for sequence, payload in enumerate(payloads):
        event = make_ledger_event(sequence, previous, payload)
        events.append(event)
        previous = event.event_sha256
    apparatus_with_request = RunLedger(
        start=completed.start,
        events=tuple(events),
        tail_sha256=previous,
    )
    reused = _success_ledger(
        start,
        run_id="r6-reused",
        request_id_prefix="provider-request",
        artifact_offset=48,
        predecessor_run_id=apparatus_with_request.start.run_id,
        predecessor_terminal_sha256=apparatus_with_request.events[-1].event_sha256,
        successor_authority=_ref("c"),
        start_second=7,
    )
    with pytest.raises(Round6ExecutionError, match="post-response abort"):
        validate_round6_execution(
            _registry(start, (apparatus_with_request, reused)),
            (apparatus_with_request, reused),
            expected,
        )


def test_start_authorities_are_exact_and_precede_every_request():
    expected = _expected()
    registry_start = _registry_start(expected)
    start = _run_start(registry_start)
    with pytest.raises(ValidationError, match="authority refs"):
        RunStart.model_validate(
            {**start.model_dump(), "authority_refs": start.model_dump()["authority_refs"][:-1]}
        )

    ledger = _success_ledger(registry_start)
    first = ledger.events[0].payload.model_copy(update={"local_dispatched_at": start.created_at})
    payloads = [first, *(item.payload for item in ledger.events[1:])]
    events = []
    previous = ledger.start.digest()
    for sequence, payload in enumerate(payloads):
        event = make_ledger_event(sequence, previous, payload)
        events.append(event)
        previous = event.event_sha256
    with pytest.raises(ValidationError, match="timestamps"):
        RunLedger(start=ledger.start, events=tuple(events), tail_sha256=previous)
