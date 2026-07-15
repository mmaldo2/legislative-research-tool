from decimal import Decimal
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from lab.qualification.admission import AdmissionDeniedError, AdmissionPurpose
from lab.qualification.models import ArtifactRef
from lab.qualification.round6_execution import (
    _REQUIRED_START_AUTHORITIES,
    ExpectedRequestEnvelope,
    ExperimentRegistryStart,
    NamedAuthorityRef,
    ProviderCallEvent,
    ProviderReservationEvent,
    RequestStartedEvent,
    RunStart,
    expected_request_set_sha256,
)
from lab.qualification.round6_executor import (
    ProspectiveSpendGate,
    Round6ExecutorError,
    _execute_fresh_round6_run,
)

SHA = "a" * 64


def _expected(*, cell_id: str = "A") -> ExpectedRequestEnvelope:
    return ExpectedRequestEnvelope(
        schedule_position=0,
        cell_id=cell_id,
        population_kind="answerable",
        instance_id="instance-0",
        repetition=0,
        request_envelope_sha256=SHA,
        decoding_config_sha256="b" * 64,
        request_nonce_sha256="c" * 64,
        provider_seed=7,
    )


def _registry(**updates) -> ExperimentRegistryStart:
    payload = dict(
        experiment_id="round6-test",
        experiment_spec_sha256=SHA,
        execution_environment_sha256="b" * 64,
        governing_spec_commit_sha="c" * 40,
        governing_commit_timestamp="2026-07-14T11:00:00Z",
        authenticated_spec_authority_sha256="d" * 64,
        promotion_commit_sha="e" * 40,
        promotion_commit_timestamp="2026-07-14T11:30:00Z",
        promotion_authentication_sha256="f" * 64,
        created_at="2026-07-14T12:00:01Z",
        expected_request_count=381,
        expected_request_set_sha256="1" * 64,
    )
    payload.update(updates)
    return ExperimentRegistryStart(**payload)


def _started() -> RequestStartedEvent:
    return RequestStartedEvent(
        schedule_position=0,
        actual_provider="thinking-machines-tinker",
        local_episode_id="run:episode:0",
        local_conversation_id="run:episode:0:conversation",
        request_envelope_sha256=SHA,
        decoding_config_sha256="b" * 64,
        request_nonce_sha256="c" * 64,
        provider_seed=7,
        local_dispatched_at="2026-07-14T12:00:00Z",
    )


def _reservation(**updates) -> ProviderReservationEvent:
    payload = dict(
        schedule_position=0,
        turn_index=0,
        actual_provider="thinking-machines-tinker",
        local_episode_id="run:episode:0",
        local_call_id="run:episode:0:turn:0",
        cell_id="A",
        local_reserved_at="2026-07-14T12:00:00Z",
        prompt_token_count=100,
        max_sampled_tokens=2048,
        prefill_usd_per_million_tokens=Decimal("0.22"),
        sample_usd_per_million_tokens=Decimal("0.67"),
        reserved_max_spend_usd=Decimal("0.00139416"),
        cumulative_cell_worst_case_usd=Decimal("0.00139416"),
        cumulative_primary_worst_case_usd=Decimal("0"),
        cumulative_total_worst_case_usd=Decimal("0.00139416"),
    )
    payload.update(updates)
    return ProviderReservationEvent(**payload)


def test_reservation_maximum_is_exact_decimal_not_caller_asserted():
    assert _reservation().reserved_max_spend_usd == Decimal("0.00139416")
    with pytest.raises(ValidationError, match="exact token-rate maximum"):
        _reservation(reserved_max_spend_usd=Decimal("0.001"))


def test_registry_stage_fixes_cardinality_and_caps_without_cross_stage_relabeling():
    assert _registry().total_matrix_cap_cents == 3200
    smoke = _registry(
        execution_stage="apparatus_smoke",
        expected_request_count=4,
        per_arm_cap_cents=200,
        primary_pair_cap_cents=200,
        total_matrix_cap_cents=200,
    )
    assert smoke.execution_stage == "apparatus_smoke"
    with pytest.raises(ValidationError, match="caps"):
        _registry(execution_stage="apparatus_smoke", expected_request_count=4)
    with pytest.raises(ValidationError, match="request count"):
        _registry(expected_request_count=4)


def test_provider_call_allows_same_second_and_rejects_mixed_precision():
    reservation = _reservation()
    call = ProviderCallEvent(
        schedule_position=0,
        turn_index=0,
        actual_provider=reservation.actual_provider,
        local_episode_id=reservation.local_episode_id,
        local_call_id=reservation.local_call_id,
        reservation_event_sha256="d" * 64,
        local_dispatched_at="2026-07-14T12:00:01Z",
        local_received_at="2026-07-14T12:00:01Z",
        result="apparatus_failure",
        prompt_token_count=100,
        sampled_token_count=0,
        error_artifact={"uri": "error.json", "sha256": "e" * 64, "size_bytes": 1},
        reserved_max_spend_usd=reservation.reserved_max_spend_usd,
        billing_status="unknown_reserved",
    )
    assert call.local_received_at.endswith("Z")
    with pytest.raises(ValidationError, match="whole-second precision"):
        ProviderCallEvent.model_validate(
            {**call.model_dump(), "local_received_at": "2026-07-14T12:00:01.001Z"}
        )


class _Sink:
    def __init__(self):
        self.payloads = []

    def append(self, payload):
        self.payloads.append(payload)
        return SimpleNamespace(event_sha256="f" * 64)


def test_spend_gate_persists_reservation_before_returning_dispatch_authority():
    sink = _Sink()
    registry = SimpleNamespace(
        per_arm_cap_cents=200,
        primary_pair_cap_cents=200,
        total_matrix_cap_cents=200,
    )
    gate = ProspectiveSpendGate(
        registry_start=registry,
        prefill_usd_per_million_tokens=Decimal("0.22"),
        sample_usd_per_million_tokens=Decimal("0.67"),
        event_sink=sink,
        actual_provider="thinking-machines-tinker",
        clock=lambda: "2026-07-14T12:00:01Z",
    )
    gate.begin_episode(_expected(), _started())
    reservation_id = gate.reserve("A", 100, 2048)
    assert len(sink.payloads) == 1
    assert isinstance(sink.payloads[0], ProviderReservationEvent)
    assert gate.reservation_event_sha256(reservation_id) == "f" * 64


def test_spend_gate_rejects_prospective_breach_before_second_dispatch():
    sink = _Sink()
    registry = SimpleNamespace(
        per_arm_cap_cents=1,
        primary_pair_cap_cents=1,
        total_matrix_cap_cents=1,
    )
    gate = ProspectiveSpendGate(
        registry_start=registry,
        prefill_usd_per_million_tokens=Decimal("100"),
        sample_usd_per_million_tokens=Decimal("100"),
        event_sink=sink,
        actual_provider="thinking-machines-tinker",
        clock=lambda: "2026-07-14T12:00:00Z",
    )
    gate.begin_episode(_expected(), _started())
    with pytest.raises(Round6ExecutorError, match="prospective"):
        gate.reserve("A", 100, 2048)
    assert sink.payloads == []


def test_spend_gate_does_not_erase_reservation_when_actual_tokens_are_invalid():
    sink = _Sink()
    gate = ProspectiveSpendGate(
        registry_start=SimpleNamespace(
            per_arm_cap_cents=200,
            primary_pair_cap_cents=200,
            total_matrix_cap_cents=200,
        ),
        prefill_usd_per_million_tokens=Decimal("0.22"),
        sample_usd_per_million_tokens=Decimal("0.67"),
        event_sink=sink,
        actual_provider="thinking-machines-tinker",
        clock=lambda: "2026-07-14T12:00:00Z",
    )
    gate.begin_episode(_expected(), _started())
    reservation_id = gate.reserve("A", 100, 2048)
    with pytest.raises(Round6ExecutorError, match="exceeded"):
        gate.commit(reservation_id, 2049)
    assert gate.unresolved()[0][0] == reservation_id
    with pytest.raises(Round6ExecutorError, match="nonnegative integer"):
        gate.commit(reservation_id, True)
    assert gate.unresolved()[0][0] == reservation_id


def test_admission_exception_after_reservation_retains_unknown_worst_case_spend(
    monkeypatch: pytest.MonkeyPatch, tmp_path
):
    expected = tuple(
        ExpectedRequestEnvelope(
            schedule_position=position,
            cell_id=cell,
            population_kind="answerable",
            instance_id=f"instance-{position}",
            repetition=0,
            request_envelope_sha256=format(position + 1, "064x"),
            decoding_config_sha256="b" * 64,
            request_nonce_sha256=format(position + 5, "064x"),
            provider_seed=position,
        )
        for position, cell in enumerate("ABCD")
    )
    request_set = expected_request_set_sha256(expected)
    registry = _registry(
        execution_stage="apparatus_smoke",
        expected_request_count=4,
        expected_request_set_sha256=request_set,
        per_arm_cap_cents=200,
        primary_pair_cap_cents=200,
        total_matrix_cap_cents=200,
    )
    refs = tuple(
        NamedAuthorityRef(
            name=name,
            artifact=ArtifactRef(
                uri=f"authority/{index}-{name}.json",
                sha256=format(index + 1, "064x"),
                size_bytes=1,
            ),
        )
        for index, name in enumerate(_REQUIRED_START_AUTHORITIES)
    )
    run_start = RunStart(
        run_id="post-dispatch-admission-denial",
        experiment_id=registry.experiment_id,
        experiment_spec_sha256=registry.experiment_spec_sha256,
        execution_environment_sha256=registry.execution_environment_sha256,
        authenticated_spec_authority_sha256=registry.authenticated_spec_authority_sha256,
        promotion_authentication_sha256=registry.promotion_authentication_sha256,
        registry_start_sha256=registry.digest(),
        created_at="2026-07-14T12:00:02Z",
        expected_request_count=4,
        expected_request_set_sha256=request_set,
        authority_refs=refs,
    )

    def denied_after_reservation(context):
        context.spend_gate.reserve(context.expected_request.cell_id, 100, 2048)
        raise AdmissionDeniedError("simulated denial after possible dispatch")

    monkeypatch.setattr(
        "lab.qualification.round6_executor.enforce_admission", lambda *args, **kwargs: None
    )
    timestamps = iter(
        (
            "2026-07-14T12:00:03Z",
            "2026-07-14T12:00:03Z",
            "2026-07-14T12:00:03Z",
            "2026-07-14T12:00:03Z",
            "2026-07-14T12:00:04Z",
        )
    )
    result = _execute_fresh_round6_run(
        output_namespace=tmp_path,
        registry_start=registry,
        run_start=run_start,
        expected_requests=expected,
        actual_provider="tinker",
        episode_driver=denied_after_reservation,
        admission_controller=SimpleNamespace(),
        admission_decision=SimpleNamespace(),
        admission_purpose=AdmissionPurpose.APPARATUS_SMOKE,
        prefill_usd_per_million_tokens=Decimal("0.22"),
        sample_usd_per_million_tokens=Decimal("0.67"),
        clock=lambda: next(timestamps),
    )
    calls = [
        event.payload
        for event in result.ledger.events
        if isinstance(event.payload, ProviderCallEvent)
    ]
    assert len(calls) == 1
    assert calls[0].billing_status == "unknown_reserved"
    assert calls[0].reserved_max_spend_usd > 0
    assert result.ledger.events[-1].payload.total_worst_case_spend_usd == (
        calls[0].reserved_max_spend_usd
    )
