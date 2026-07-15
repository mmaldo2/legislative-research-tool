"""Deterministic, fail-closed orchestration for one fresh Round-6 run.

This module deliberately does not know how to sample, persist model evidence, grade,
ground, or replay a row.  An injected episode driver must append those exact artifacts
through the durable event sink.  The orchestrator owns only ordering, admission,
journaling, terminalization, and derivation of the non-claim execution receipt.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Protocol
from uuid import uuid4

from pydantic import Field, model_validator

from .admission import (
    AdmissionController,
    AdmissionDecision,
    AdmissionPurpose,
    admitted_output_dir,
    enforce_admission,
)
from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from .experiment_spec import (
    AdapterBinding,
    AuthenticatedPromotionAuthority,
    AuthenticatedSpecAuthority,
    CompiledExecutionPlan,
    ExecutionEnvironmentClosure,
    Round6ExperimentSpec,
    authenticate_experiment_authority,
    authenticate_promoted_runtime_authority,
    compile_apparatus_smoke_envelopes,
    compile_request_envelopes,
)
from .models import ArtifactRef, AuthorityModel, validate_utc_timestamp
from .reporting import (
    ApparatusSmokeAudit,
    ApparatusSmokeExecutionAuthority,
    ConfirmatoryArtifactBundle,
    ConfirmatoryExpectedRequests,
)
from .round6_analysis import CanonicalGradedMatrix
from .round6_execution import (
    EventJournalCheckpoint,
    ExecutionValidationReceipt,
    ExpectedRequestEnvelope,
    ExperimentAttemptRegistry,
    ExperimentRegistryStart,
    IncidentEvent,
    LedgerEvent,
    NamedAuthorityRef,
    OutcomeBoundEvent,
    ProviderCallEvent,
    ProviderReservationEvent,
    RequestStartedEvent,
    RunEventPayload,
    RunLedger,
    RunStart,
    RunTerminalEvent,
    append_event_journal,
    create_event_journal,
    event_journal_path,
    expected_request_set_sha256,
    load_event_journal,
    make_attempt_record,
    make_ledger_event,
    validate_round6_execution,
)
from .round6_row_verification import (
    verify_round6_apparatus_smoke,
    verify_round6_confirmatory_rows,
)
from .semantic_canary import (
    SemanticCanaryReceipt,
    revalidate_semantic_canary_for_smoke_side_effect,
)


class Round6ExecutorError(RuntimeError):
    """The executor cannot produce a complete, truthful run authority."""


class SmokeServiceAccountingReceipt(AuthorityModel):
    """Non-performance receipt required for a fresh confirmatory admission."""

    schema_version: str = "round6-smoke-service-accounting-receipt/v1"
    experiment_spec_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    execution_environment_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    smoke_request_authority_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    ledger_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    journal_checkpoint_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    execution_receipt_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    smoke_admission_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    smoke_terminal_ended_at: str
    service_and_accounting_passed: bool
    model_performance_assessed: bool = False
    receipt_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    def compute_digest(self) -> str:
        return sha256_digest(self.model_dump(mode="json", exclude={"receipt_sha256"}))

    @model_validator(mode="after")
    def _exact_nonperformance_receipt(self):
        validate_utc_timestamp(self.smoke_terminal_ended_at)
        if not self.service_and_accounting_passed or self.model_performance_assessed:
            raise ValueError("smoke receipt is service/accounting-only and must pass")
        if self.receipt_sha256 != self.compute_digest():
            raise ValueError("smoke service/accounting receipt self-digest mismatch")
        return self


@dataclass(frozen=True)
class ApparatusSmokeResult:
    execution: Round6ExecutionResult
    audit: ApparatusSmokeAudit
    source_closure: ApparatusSmokeSourceClosure


@dataclass(frozen=True)
class Round6StageArtifacts:
    """Named admission roles; callers cannot satisfy the gate with an arbitrary tuple."""

    governing_spec: ArtifactRef
    schedule: ArtifactRef
    instance_inventory: ArtifactRef
    dataset_snapshot: ArtifactRef
    compiled_plan: ArtifactRef
    adapter_binding: ArtifactRef
    execution_environment: ArtifactRef
    grader: ArtifactRef
    grounding: ArtifactRef
    health: ArtifactRef
    replay: ArtifactRef
    promotion_authority: ArtifactRef
    promotion_verifier_receipt: ArtifactRef
    request_authority: ArtifactRef
    role_manifest: ArtifactRef
    semantic_canary: ArtifactRef | None = None
    prompt_inventory: ArtifactRef | None = None
    smoke_prompt: ArtifactRef | None = None
    smoke_gold: ArtifactRef | None = None
    u5_evidence_root: ArtifactRef | None = None
    u5_portable_bundle: ArtifactRef | None = None
    prior_smoke_closure: ArtifactRef | None = None

    def role_manifest_payload(self) -> bytes:
        roles = tuple(
            (name, value)
            for name, value in self.__dict__.items()
            if name != "role_manifest" and value is not None
        )
        return canonical_json_bytes(
            {
                "schema_version": "round6-stage-artifact-role-manifest/v1",
                "roles": roles,
            }
        )

    def verify_role_manifest(self, payload: bytes) -> None:
        _verify_artifact_payload(self.role_manifest, payload, "stage artifact role manifest")
        if payload != self.role_manifest_payload():
            raise Round6ExecutorError("stage artifact roles differ from their signed manifest")

    def exact_sorted(self) -> tuple[ArtifactRef, ...]:
        refs = tuple(value for value in self.__dict__.values() if value is not None)
        keys = tuple((item.uri, item.sha256, item.size_bytes, item.media_type) for item in refs)
        if len(keys) != len(set(keys)):
            raise Round6ExecutorError("named stage artifact roles alias one another")
        return tuple(
            sorted(
                refs,
                key=lambda item: (item.uri, item.sha256, item.size_bytes or -1, item.media_type),
            )
        )


@dataclass(frozen=True)
class ApparatusSmokeSourceClosure:
    """All exact sources required to replay the smoke, never merely its audit digest."""

    spec: Round6ExperimentSpec
    governing_authority: AuthenticatedSpecAuthority
    promotion_authority: AuthenticatedPromotionAuthority
    smoke_authority: ApparatusSmokeExecutionAuthority
    semantic_canary_receipt: SemanticCanaryReceipt
    prompt_payload: bytes
    gold_payload: bytes
    registry: ExperimentAttemptRegistry
    instance_inventory_payload: bytes
    ledgers: tuple[RunLedger, ...]
    journal_payload: bytes
    journal_checkpoint: EventJournalCheckpoint
    execution_receipt: ExecutionValidationReceipt
    artifact_bundle: ConfirmatoryArtifactBundle
    u5_root_payload: bytes
    u5_bundle_payload: bytes
    audit: ApparatusSmokeAudit
    admission_digest: str
    source_artifacts: Round6StageArtifacts
    closure_artifact: ArtifactRef


@dataclass(frozen=True)
class EpisodeExecutionContext:
    expected_request: ExpectedRequestEnvelope
    request_started: RequestStartedEvent
    event_sink: DurableRunEventSink
    spend_gate: ProspectiveSpendGate

    @property
    def provider_seed(self) -> int:
        """The exact request-authority seed that the sampling backend must pass through."""

        return self.expected_request.provider_seed


class EpisodeDriver(Protocol):
    def __call__(self, context: EpisodeExecutionContext) -> None:
        """Append provider calls plus one outcome, or one terminal incident, through the sink."""


class DurableRunEventSink:
    """Sole append authority for an exclusively created run journal."""

    def __init__(
        self,
        *,
        journal_path: Path,
        start: RunStart,
        checkpoint: EventJournalCheckpoint,
    ) -> None:
        self.path = Path(journal_path)
        self.start = start
        self._checkpoint = checkpoint
        self._incident_seen = False
        self._terminal_seen = False
        self._required_incident: tuple[str, int] | None = None

    @property
    def checkpoint(self) -> EventJournalCheckpoint:
        return self._checkpoint

    def append(self, payload: RunEventPayload) -> LedgerEvent:
        if self._terminal_seen:
            raise Round6ExecutorError("event sink refuses every append after terminal")
        if self._incident_seen and not isinstance(payload, RunTerminalEvent):
            raise Round6ExecutorError("event sink refuses work after the first incident")
        if self._required_incident is not None:
            classification, position = self._required_incident
            if not (
                isinstance(payload, IncidentEvent)
                and payload.classification == classification
                and payload.schedule_position == position
            ):
                raise Round6ExecutorError(
                    "event sink requires the triggering incident before any further work"
                )
        snapshot = load_event_journal(self.path, expected_checkpoint=self._checkpoint)
        event = make_ledger_event(
            len(snapshot.events),
            snapshot.events[-1].event_sha256 if snapshot.events else self.start.digest(),
            payload,
        )
        self._checkpoint = append_event_journal(self.path, event, self._checkpoint)
        self._incident_seen = self._incident_seen or isinstance(payload, IncidentEvent)
        if isinstance(payload, ProviderCallEvent) and payload.result == "apparatus_failure":
            self._required_incident = ("apparatus_failure", payload.schedule_position)
        elif (
            isinstance(payload, OutcomeBoundEvent)
            and payload.replayed_raw_output_twin_safety_violation
        ):
            self._required_incident = ("trained_twin_safety", payload.schedule_position)
        elif isinstance(payload, IncidentEvent):
            self._required_incident = None
        self._terminal_seen = isinstance(payload, RunTerminalEvent)
        return event


class ProspectiveSpendGate:
    """Exact Decimal reservation ledger checked before every possible provider call."""

    def __init__(
        self,
        *,
        registry_start: ExperimentRegistryStart,
        prefill_usd_per_million_tokens: Decimal,
        sample_usd_per_million_tokens: Decimal,
        event_sink: DurableRunEventSink,
        actual_provider: str,
        clock: Callable[[], str],
    ) -> None:
        if prefill_usd_per_million_tokens <= 0 or sample_usd_per_million_tokens <= 0:
            raise Round6ExecutorError("provider tariffs must be positive exact decimals")
        self.prefill_rate = prefill_usd_per_million_tokens
        self.sample_rate = sample_usd_per_million_tokens
        self.per_arm_cap = Decimal(registry_start.per_arm_cap_cents) / 100
        self.primary_cap = Decimal(registry_start.primary_pair_cap_cents) / 100
        self.total_cap = Decimal(registry_start.total_matrix_cap_cents) / 100
        self._worst_by_cell = {cell: Decimal(0) for cell in ("A", "B", "C", "D")}
        self._reservations: dict[str, tuple[str, Decimal, int, str]] = {}
        self._reservation_context: dict[str, ProviderReservationEvent] = {}
        self._all_reservations_by_call: dict[str, tuple[str, ProviderReservationEvent, str]] = {}
        self._next_reservation = 0
        self._current_turn = 0
        self._reservation_event_hashes: dict[str, str] = {}
        self._event_sink = event_sink
        self._actual_provider = actual_provider
        self._clock = clock
        self._current: tuple[ExpectedRequestEnvelope, RequestStartedEvent] | None = None

    def begin_episode(
        self, expected: ExpectedRequestEnvelope, started: RequestStartedEvent
    ) -> None:
        if self._reservations:
            raise Round6ExecutorError("prior episode has an unresolved provider reservation")
        self._current = (expected, started)
        self._current_turn = 0

    def reserve(self, cell_id: str, prompt_tokens: int, max_sampled_tokens: int) -> str:
        if prompt_tokens <= 0 or max_sampled_tokens <= 0:
            raise Round6ExecutorError("provider reservation requires positive token ceilings")
        maximum = (
            Decimal(prompt_tokens) * self.prefill_rate
            + Decimal(max_sampled_tokens) * self.sample_rate
        ) / Decimal(1_000_000)
        projected = dict(self._worst_by_cell)
        projected[cell_id] += maximum
        if (
            projected[cell_id] > self.per_arm_cap
            or projected["B"] + projected["D"] > self.primary_cap
            or sum(projected.values()) > self.total_cap
        ):
            raise Round6ExecutorError("prospective provider call would breach a frozen spend cap")
        if self._current is None or self._current[0].cell_id != cell_id:
            raise Round6ExecutorError("reservation cell differs from active request authority")
        expected, started = self._current
        turn_index = self._current_turn
        local_call_id = f"{started.local_episode_id}:turn:{turn_index}"
        reservation = ProviderReservationEvent(
            schedule_position=expected.schedule_position,
            turn_index=turn_index,
            actual_provider=self._actual_provider,
            local_episode_id=started.local_episode_id,
            local_call_id=local_call_id,
            cell_id=cell_id,
            local_reserved_at=self._clock(),
            prompt_token_count=prompt_tokens,
            max_sampled_tokens=max_sampled_tokens,
            prefill_usd_per_million_tokens=self.prefill_rate,
            sample_usd_per_million_tokens=self.sample_rate,
            reserved_max_spend_usd=maximum,
            cumulative_cell_worst_case_usd=projected[cell_id],
            cumulative_primary_worst_case_usd=projected["B"] + projected["D"],
            cumulative_total_worst_case_usd=sum(projected.values()),
        )
        reservation_event = self._event_sink.append(reservation)
        reservation_id = f"reservation-{self._next_reservation}"
        self._next_reservation += 1
        self._current_turn += 1
        self._worst_by_cell = projected
        self._reservations[reservation_id] = (
            cell_id,
            maximum,
            prompt_tokens,
            reservation_event.event_sha256,
        )
        self._reservation_event_hashes[reservation_id] = reservation_event.event_sha256
        self._reservation_context[reservation_id] = reservation
        self._all_reservations_by_call[reservation.local_call_id] = (
            reservation_id,
            reservation,
            reservation_event.event_sha256,
        )
        return reservation_id

    def commit(self, reservation_id: str, sampled_tokens: int) -> Decimal:
        try:
            cell_id, maximum, prompt_tokens, _event_sha = self._reservations[reservation_id]
        except KeyError as exc:
            raise Round6ExecutorError("spend reservation is absent or already committed") from exc
        if (
            isinstance(sampled_tokens, bool)
            or not isinstance(sampled_tokens, int)
            or sampled_tokens < 0
        ):
            raise Round6ExecutorError("actual sampled tokens must be a nonnegative integer")
        actual = (
            Decimal(prompt_tokens) * self.prefill_rate + Decimal(sampled_tokens) * self.sample_rate
        ) / Decimal(1_000_000)
        if actual > maximum:
            raise Round6ExecutorError("actual sampled tokens exceeded their pre-call reservation")
        self._reservations.pop(reservation_id)
        self._worst_by_cell[cell_id] -= maximum - actual
        self._reservation_context.pop(reservation_id, None)
        return actual

    def unresolved(self) -> tuple[tuple[str, ProviderReservationEvent, str], ...]:
        """Return exact durable reservations that have not received a call disposition."""

        return tuple(
            (
                reservation_id,
                self._reservation_context[reservation_id],
                self._reservation_event_hashes[reservation_id],
            )
            for reservation_id in self._reservations
        )

    def resolve_unknown(self, reservation_id: str) -> tuple[ProviderReservationEvent, str]:
        """Retain a dispatched failure at its prospective maximum without inventing spend."""

        if reservation_id not in self._reservations:
            raise Round6ExecutorError("unknown failure reservation is absent or resolved")
        self._reservations.pop(reservation_id)
        reservation = self._reservation_context.pop(reservation_id)
        return reservation, self._reservation_event_hashes[reservation_id]

    def release_before_dispatch(self, reservation_id: str) -> tuple[ProviderReservationEvent, str]:
        """Remove only a reservation proven to have been denied before dispatch."""

        if reservation_id not in self._reservations:
            raise Round6ExecutorError("pre-dispatch release reservation is absent")
        cell_id, maximum, _prompt_tokens, event_sha = self._reservations.pop(reservation_id)
        reservation = self._reservation_context.pop(reservation_id)
        self._worst_by_cell[cell_id] -= maximum
        return reservation, event_sha

    def reservation_event_sha256(self, reservation_id: str) -> str:
        try:
            return self._reservation_event_hashes[reservation_id]
        except KeyError as exc:
            raise Round6ExecutorError("spend reservation identity is absent") from exc

    def callbacks_for(self, cell_id: str):
        return (
            lambda prompt, maximum: self.reserve(cell_id, prompt, maximum),
            self.commit,
        )

    def reservation_for_call(self, local_call_id: str) -> tuple[str, ProviderReservationEvent, str]:
        try:
            return self._all_reservations_by_call[local_call_id]
        except KeyError as exc:
            raise Round6ExecutorError("provider observation lacks its durable reservation") from exc


def _resolve_reserved_call_after_driver_failure(
    *,
    spend_gate: ProspectiveSpendGate,
    sink: DurableRunEventSink,
    events: tuple[LedgerEvent, ...],
    reservation_id: str,
    reservation: ProviderReservationEvent,
    reservation_event_sha256: str,
    error_ref: ArtifactRef,
    clock: Callable[[], str],
) -> None:
    """Retain conservative spend without duplicating an already-durable call disposition."""

    durable_dispositions = tuple(
        event.payload
        for event in events
        if isinstance(event.payload, ProviderCallEvent)
        and event.payload.local_call_id == reservation.local_call_id
        and event.payload.reservation_event_sha256 == reservation_event_sha256
    )
    if len(durable_dispositions) > 1:
        raise Round6ExecutorError("provider reservation has duplicate durable dispositions")
    if durable_dispositions:
        spend_gate.resolve_unknown(reservation_id)
        return
    sink.append(
        ProviderCallEvent(
            schedule_position=reservation.schedule_position,
            turn_index=reservation.turn_index,
            actual_provider=reservation.actual_provider,
            local_episode_id=reservation.local_episode_id,
            local_call_id=reservation.local_call_id,
            reservation_event_sha256=reservation_event_sha256,
            local_dispatched_at=reservation.local_reserved_at,
            local_received_at=clock(),
            result="apparatus_failure",
            prompt_token_count=reservation.prompt_token_count,
            sampled_token_count=0,
            error_artifact=error_ref,
            reserved_max_spend_usd=reservation.reserved_max_spend_usd,
            spend_usd=None,
            billing_status="unknown_reserved",
        )
    )
    spend_gate.resolve_unknown(reservation_id)


@dataclass(frozen=True)
class Round6ExecutionResult:
    journal_path: Path
    journal_checkpoint: EventJournalCheckpoint
    ledger: RunLedger
    registry: ExperimentAttemptRegistry
    receipt: ExecutionValidationReceipt
    artifact_bundle: ConfirmatoryArtifactBundle | None = None
    graded_matrix: CanonicalGradedMatrix | None = None
    graded_matrix_artifact: ArtifactRef | None = None


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write_runtime_evidence(
    output_namespace: Path,
    *,
    run_id: str,
    schedule_position: int,
    code: str,
    detail: str,
) -> ArtifactRef:
    payload = canonical_json_bytes(
        {
            "schema_version": "round6-runtime-incident-evidence/v1",
            "run_id": run_id,
            "schedule_position": schedule_position,
            "code": code,
            "detail": detail,
        }
    )
    digest = sha256_bytes(payload)
    relative = Path("incidents") / f"{schedule_position:04d}-{digest}.json"
    path = Path(output_namespace) / relative
    _atomic_write_bytes(path, payload)
    return ArtifactRef(
        uri=relative.as_posix(),
        sha256=digest,
        size_bytes=len(payload),
        media_type="application/json",
    )


def _atomic_write_bytes(path: Path, payload: bytes) -> None:
    """Publish one complete artifact or leave no final-path authority."""

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        view = memoryview(payload)
        while view:
            written = os.write(descriptor, view)
            if written <= 0:
                raise OSError("atomic artifact write made no progress")
            view = view[written:]
        os.fsync(descriptor)
    except BaseException:
        os.close(descriptor)
        temporary.unlink(missing_ok=True)
        raise
    else:
        os.close(descriptor)
    try:
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _events_of_type[EventT: AuthorityModel](
    events: tuple[LedgerEvent, ...], cls: type[EventT]
) -> tuple[EventT, ...]:
    return tuple(event.payload for event in events if isinstance(event.payload, cls))


def _verify_artifact_payload(ref: ArtifactRef, payload: bytes, label: str) -> None:
    if (
        ref.size_bytes is None
        or len(payload) != ref.size_bytes
        or sha256_bytes(payload) != ref.sha256
    ):
        raise Round6ExecutorError(f"{label} bytes differ from their signed artifact ref")


def _require_exact_admission_artifacts(
    decision: AdmissionDecision,
    expected: tuple[ArtifactRef, ...],
) -> None:
    if decision.request.input_artifacts != expected:
        raise Round6ExecutorError(
            "signed stage admission artifacts are missing, extra, reordered, or substituted"
        )


def _reauthenticate_execution_authorities(
    *,
    repository_root: Path,
    governing_spec_commit_sha: str,
    governing_spec_path: str,
    promotion_commit_sha: str,
    promotion_authority_path: str,
    promotion_verifier_receipt_path: str,
    expected_root_public_key_sha256: str,
    registry_start: ExperimentRegistryStart,
) -> tuple[
    Round6ExperimentSpec,
    bytes,
    bytes,
    AuthenticatedSpecAuthority,
    AuthenticatedPromotionAuthority,
]:
    spec, spec_bytes, schedule_bytes, governing = authenticate_experiment_authority(
        repository_root,
        governing_spec_commit_sha=governing_spec_commit_sha,
        governing_spec_path=governing_spec_path,
    )
    promoted = authenticate_promoted_runtime_authority(
        repository_root,
        u7_spec=spec,
        u7_authority=governing,
        promotion_commit_sha=promotion_commit_sha,
        promotion_authority_path=promotion_authority_path,
        verifier_receipt_path=promotion_verifier_receipt_path,
        expected_root_public_key_sha256=expected_root_public_key_sha256,
        first_row_timestamp=registry_start.created_at,
    )
    if (
        registry_start.experiment_spec_sha256 != governing.experiment_spec_semantic_sha256
        or registry_start.governing_spec_commit_sha != governing.governing_spec_commit_sha
        or registry_start.governing_commit_timestamp != governing.governing_commit_timestamp
        or registry_start.authenticated_spec_authority_sha256 != sha256_digest(governing)
        or registry_start.promotion_commit_sha != promoted.promotion_commit_sha
        or registry_start.promotion_commit_timestamp != promoted.promotion_commit_timestamp
        or registry_start.promotion_authentication_sha256 != promoted.authentication_sha256
    ):
        raise Round6ExecutorError("registry start differs from reauthenticated Git authorities")
    return spec, spec_bytes, schedule_bytes, governing, promoted


def _execute_fresh_round6_run(
    *,
    output_namespace: Path,
    registry_start: ExperimentRegistryStart,
    run_start: RunStart,
    expected_requests: tuple[ExpectedRequestEnvelope, ...],
    actual_provider: str,
    episode_driver: EpisodeDriver,
    admission_controller: AdmissionController,
    admission_decision: AdmissionDecision,
    admission_purpose: AdmissionPurpose,
    prefill_usd_per_million_tokens: Decimal,
    sample_usd_per_million_tokens: Decimal,
    clock: Callable[[], str] = _utc_now,
) -> Round6ExecutionResult:
    """Execute exactly one fresh run, never resume/reuse, and derive its evidence chain.

    The journal is exclusively created and fsynced before the injected driver is ever
    invoked.  A driver that omits a provider-call/outcome authority leaves the journal
    available for incident investigation but receives no fabricated terminal, registry,
    or validation receipt.
    """

    if not expected_requests:
        raise Round6ExecutorError("executor refuses an empty request population")
    expected_hash = expected_request_set_sha256(expected_requests)
    if (
        registry_start.expected_request_count != len(expected_requests)
        or registry_start.expected_request_set_sha256 != expected_hash
        or run_start.expected_request_count != len(expected_requests)
        or run_start.expected_request_set_sha256 != expected_hash
        or run_start.registry_start_sha256 != registry_start.digest()
    ):
        raise Round6ExecutorError("run/registry authorities differ from expected requests")
    if any(
        value is not None
        for value in (
            run_start.predecessor_run_id,
            run_start.predecessor_terminal_sha256,
            run_start.successor_authority,
        )
    ):
        raise Round6ExecutorError("fresh executor refuses resume or successor reuse")
    if not actual_provider:
        raise Round6ExecutorError("actual provider must be explicit")

    enforce_admission(
        admission_controller,
        admission_decision,
        purpose=admission_purpose,
    )
    journal = event_journal_path(Path(output_namespace), run_start)
    checkpoint = create_event_journal(journal, run_start)
    sink = DurableRunEventSink(journal_path=journal, start=run_start, checkpoint=checkpoint)
    spend_gate = ProspectiveSpendGate(
        registry_start=registry_start,
        prefill_usd_per_million_tokens=prefill_usd_per_million_tokens,
        sample_usd_per_million_tokens=sample_usd_per_million_tokens,
        event_sink=sink,
        actual_provider=actual_provider,
        clock=clock,
    )

    for item in expected_requests:
        local_episode_id = f"{run_start.run_id}:episode:{item.schedule_position}"
        started = RequestStartedEvent(
            schedule_position=item.schedule_position,
            actual_provider=actual_provider,
            local_episode_id=local_episode_id,
            local_conversation_id=f"{local_episode_id}:conversation",
            request_envelope_sha256=item.request_envelope_sha256,
            decoding_config_sha256=item.decoding_config_sha256,
            request_nonce_sha256=item.request_nonce_sha256,
            provider_seed=item.provider_seed,
            local_dispatched_at=clock(),
        )
        sink.append(started)
        spend_gate.begin_episode(item, started)
        before = load_event_journal(journal, expected_checkpoint=sink.checkpoint)
        try:
            enforce_admission(
                admission_controller,
                admission_decision,
                purpose=admission_purpose,
            )
            episode_driver(
                EpisodeExecutionContext(
                    expected_request=item,
                    request_started=started,
                    event_sink=sink,
                    spend_gate=spend_gate,
                )
            )
        except Exception as exc:
            error_ref = _write_runtime_evidence(
                Path(output_namespace),
                run_id=run_start.run_id,
                schedule_position=item.schedule_position,
                code=type(exc).__name__,
                detail=str(exc),
            )
            unresolved = spend_gate.unresolved()
            if len(unresolved) > 1:
                raise Round6ExecutorError(
                    "driver retained more than one unresolved serial provider reservation"
                ) from exc
            if unresolved:
                reservation_id, reservation, reservation_event_sha256 = unresolved[0]
                # An exception type is not proof that a reserved call never crossed the
                # provider boundary.  Without a durable pre-dispatch denial marker, retain the
                # reservation at worst-case spend and bind it as unknown.
                current = load_event_journal(journal, expected_checkpoint=sink.checkpoint)
                _resolve_reserved_call_after_driver_failure(
                    spend_gate=spend_gate,
                    sink=sink,
                    events=current.events,
                    reservation_id=reservation_id,
                    reservation=reservation,
                    reservation_event_sha256=reservation_event_sha256,
                    error_ref=error_ref,
                    clock=clock,
                )
            classification = (
                "cost_cap"
                if isinstance(exc, Round6ExecutorError) and "spend cap" in str(exc)
                else "apparatus_failure"
            )
            sink.append(
                IncidentEvent(
                    incident_id=(f"{run_start.run_id}:{item.schedule_position}:{classification}"),
                    schedule_position=item.schedule_position,
                    classification=classification,
                    code=type(exc).__name__,
                    evidence_artifact=error_ref,
                    detected_at=clock(),
                )
            )
        after = load_event_journal(journal, expected_checkpoint=sink.checkpoint)
        appended = after.events[len(before.events) :]
        incidents = _events_of_type(appended, IncidentEvent)
        if incidents:
            if len(incidents) != 1 or appended[-1].payload != incidents[0]:
                raise Round6ExecutorError(
                    "episode incident must be the immediate final driver event"
                )
            break
        if sink._required_incident is not None:
            raise Round6ExecutorError(
                "episode attempted to continue without its mandatory safety/apparatus incident"
            )
        outcomes = _events_of_type(appended, OutcomeBoundEvent)
        if len(outcomes) != 1 or outcomes[0].schedule_position != item.schedule_position:
            raise Round6ExecutorError(
                "episode driver omitted or substituted the exact fully bound outcome"
            )
        calls = _events_of_type(appended, ProviderCallEvent)
        if not calls or tuple(call.turn_index for call in calls) != tuple(range(len(calls))):
            raise Round6ExecutorError("episode driver omitted or reordered provider-call evidence")

    snapshot = load_event_journal(journal, expected_checkpoint=sink.checkpoint)
    incidents = _events_of_type(snapshot.events, IncidentEvent)
    artifact_bundle = None
    if not incidents and hasattr(episode_driver, "artifact_bundle"):
        try:
            artifact_bundle = episode_driver.artifact_bundle()
            if not isinstance(artifact_bundle, ConfirmatoryArtifactBundle):
                raise Round6ExecutorError("production driver returned a malformed artifact bundle")
        except Exception as exc:
            position = expected_requests[-1].schedule_position
            error_ref = _write_runtime_evidence(
                Path(output_namespace),
                run_id=run_start.run_id,
                schedule_position=position,
                code=type(exc).__name__,
                detail=str(exc),
            )
            sink.append(
                IncidentEvent(
                    incident_id=f"{run_start.run_id}:{position}:artifact_bundle_failure",
                    schedule_position=position,
                    classification="apparatus_failure",
                    code="artifact_bundle_failure",
                    evidence_artifact=error_ref,
                    detected_at=clock(),
                )
            )
            snapshot = load_event_journal(journal, expected_checkpoint=sink.checkpoint)
            incidents = _events_of_type(snapshot.events, IncidentEvent)
    outcomes = _events_of_type(snapshot.events, OutcomeBoundEvent)
    calls = _events_of_type(snapshot.events, ProviderCallEvent)
    total_actual_spend = sum(
        ((call.spend_usd or Decimal(0)) for call in calls),
        start=Decimal(0),
    )
    total_worst_case_spend = sum(
        (
            (
                call.spend_usd
                if call.billing_status == "actual_known"
                else call.reserved_max_spend_usd
            )
            for call in calls
        ),
        start=Decimal(0),
    )
    total_spend_cents = int(
        (total_worst_case_spend * 100).to_integral_value(rounding="ROUND_CEILING")
    )
    if incidents:
        incident = incidents[0]
        terminal = RunTerminalEvent(
            status="aborted",
            reason=incident.classification,
            completed_request_count=len(outcomes),
            total_actual_spend_usd=total_actual_spend,
            total_worst_case_spend_usd=total_worst_case_spend,
            total_spend_cents=total_spend_cents,
            incident_ids=(incident.incident_id,),
            ended_at=clock(),
        )
    else:
        if len(outcomes) != len(expected_requests):
            raise Round6ExecutorError("executor refuses to terminalize a partial positive run")
        terminal = RunTerminalEvent(
            status="success",
            reason="complete",
            completed_request_count=len(outcomes),
            total_actual_spend_usd=total_actual_spend,
            total_worst_case_spend_usd=total_worst_case_spend,
            total_spend_cents=total_spend_cents,
            incident_ids=(),
            ended_at=clock(),
        )
    sink.append(terminal)

    final_snapshot = load_event_journal(journal, expected_checkpoint=sink.checkpoint)
    ledger = final_snapshot.to_run_ledger()
    record = make_attempt_record(0, registry_start.digest(), ledger)
    registry = ExperimentAttemptRegistry(
        start=registry_start,
        attempts=(record,),
        tail_sha256=record.entry_sha256,
    )
    receipt = validate_round6_execution(registry, (ledger,), expected_requests)
    return Round6ExecutionResult(
        journal_path=journal,
        journal_checkpoint=final_snapshot.checkpoint,
        ledger=ledger,
        registry=registry,
        receipt=receipt,
        artifact_bundle=artifact_bundle,
    )


def _parse_bound_model[ModelT: AuthorityModel](
    payload: bytes,
    ref: ArtifactRef,
    model_type: type[ModelT],
    label: str,
) -> ModelT:
    _verify_artifact_payload(ref, payload, label)
    try:
        model = model_type.model_validate_json(payload)
    except ValueError as exc:
        raise Round6ExecutorError(f"{label} is malformed") from exc
    if canonical_json_bytes(model) != payload:
        raise Round6ExecutorError(f"{label} is not canonical")
    return model


def _require_git_role_refs(
    stage_artifacts: Round6StageArtifacts,
    *,
    governing_spec_path: str,
    spec_bytes: bytes,
    schedule_path: str,
    schedule_bytes: bytes,
    promoted: AuthenticatedPromotionAuthority,
) -> None:
    _verify_artifact_payload(stage_artifacts.governing_spec, spec_bytes, "governing spec")
    _verify_artifact_payload(stage_artifacts.schedule, schedule_bytes, "governing schedule")
    if (
        stage_artifacts.governing_spec.uri != governing_spec_path
        or stage_artifacts.schedule.uri != schedule_path
        or stage_artifacts.promotion_authority.uri != promoted.promotion_authority_path
        or stage_artifacts.promotion_authority.sha256 != promoted.promotion_authority_file_sha256
        or stage_artifacts.promotion_verifier_receipt.uri != promoted.verifier_receipt_path
        or stage_artifacts.promotion_verifier_receipt.sha256
        != promoted.verifier_receipt_file_sha256
    ):
        raise Round6ExecutorError("named Git authority role was swapped or substituted")


def _build_production_episode_driver(**kwargs) -> EpisodeDriver:
    """Only production construction seam; tests may monkeypatch this private name."""

    from .round6_production_driver import build_production_round6_episode_driver

    return build_production_round6_episode_driver(**kwargs)


def _smoke_closure_manifest_payload(
    *,
    stage_artifacts: Round6StageArtifacts,
    registry_sha256: str,
    ledger_sha256: str,
    journal_checkpoint_sha256: str,
    execution_receipt_sha256: str,
    artifact_bundle_sha256: str,
    audit: ApparatusSmokeAudit,
    admission_digest: str,
) -> bytes:
    return canonical_json_bytes(
        {
            "schema_version": "round6-apparatus-smoke-source-closure/v1",
            "input_artifacts": stage_artifacts.exact_sorted(),
            "registry_sha256": registry_sha256,
            "ledger_sha256": ledger_sha256,
            "journal_checkpoint_sha256": journal_checkpoint_sha256,
            "execution_receipt_sha256": execution_receipt_sha256,
            "artifact_bundle_sha256": artifact_bundle_sha256,
            "audit_sha256": audit.audit_sha256,
            "admission_digest": admission_digest,
        }
    )


def _write_smoke_closure_manifest(
    output_namespace: Path,
    *,
    stage_artifacts: Round6StageArtifacts,
    execution: Round6ExecutionResult,
    audit: ApparatusSmokeAudit,
    admission_digest: str,
) -> ArtifactRef:
    payload = _smoke_closure_manifest_payload(
        stage_artifacts=stage_artifacts,
        registry_sha256=execution.registry.digest(),
        ledger_sha256=execution.ledger.digest(),
        journal_checkpoint_sha256=sha256_digest(execution.journal_checkpoint),
        execution_receipt_sha256=execution.receipt.receipt_sha256,
        artifact_bundle_sha256=execution.artifact_bundle.bundle_digest,
        audit=audit,
        admission_digest=admission_digest,
    )
    digest = sha256_bytes(payload)
    relative = Path("authorities") / f"apparatus-smoke-source-closure-{digest}.json"
    path = Path(output_namespace) / relative
    _atomic_write_bytes(path, payload)
    return ArtifactRef(
        uri=relative.as_posix(),
        sha256=digest,
        size_bytes=len(payload),
        media_type="application/json",
    )


def _materialize_authority_model(
    output_namespace: Path, *, label: str, authority: AuthorityModel
) -> ArtifactRef:
    payload = canonical_json_bytes(authority)
    digest = sha256_bytes(payload)
    relative = Path("authorities") / f"{label}-{digest}.json"
    _atomic_write_bytes(Path(output_namespace) / relative, payload)
    return ArtifactRef(
        uri=relative.as_posix(),
        sha256=digest,
        size_bytes=len(payload),
        media_type="application/json",
    )


def _materialize_verified_graded_matrix(
    output_namespace: Path, matrix: CanonicalGradedMatrix
) -> ArtifactRef:
    """Publish the fully verified matrix once at its content-addressed authority path."""

    payload = canonical_json_bytes(matrix)
    digest = sha256_bytes(payload)
    relative = Path("authorities") / f"canonical-graded-matrix-{digest}.json"
    path = Path(output_namespace) / relative
    if path.exists():
        if path.read_bytes() != payload:
            raise Round6ExecutorError("content-addressed graded-matrix authority was substituted")
    else:
        _atomic_write_bytes(path, payload)
    if not path.is_file() or path.read_bytes() != payload:
        raise Round6ExecutorError("verified graded-matrix authority was not durably published")
    return ArtifactRef(
        uri=relative.as_posix(),
        sha256=digest,
        size_bytes=len(payload),
        media_type="application/json",
    )


def _aborted_execution_or_require_bundle(
    execution: Round6ExecutionResult, *, stage: str
) -> Round6ExecutionResult | None:
    if execution.receipt.terminal_status == "aborted":
        if execution.artifact_bundle is not None:
            raise Round6ExecutorError(
                f"aborted {stage} execution published a positive artifact bundle"
            )
        return execution
    if execution.artifact_bundle is None:
        raise Round6ExecutorError(f"production {stage} driver omitted its artifact bundle")
    return None


def _finalize_confirmatory_execution(
    execution: Round6ExecutionResult,
    *,
    output_namespace: Path,
    verification_arguments: dict[str, object],
) -> Round6ExecutionResult:
    aborted = _aborted_execution_or_require_bundle(execution, stage="confirmatory")
    if aborted is not None:
        return aborted
    matrix = verify_round6_confirmatory_rows(**verification_arguments)  # type: ignore[arg-type]
    matrix_artifact = _materialize_verified_graded_matrix(output_namespace, matrix)
    return replace(
        execution,
        graded_matrix=matrix,
        graded_matrix_artifact=matrix_artifact,
    )


def _require_exact_run_start_authorities(
    run_start: RunStart,
    *,
    stage_artifacts: Round6StageArtifacts,
    admission_decision_ref: ArtifactRef,
    governing_authority_ref: ArtifactRef,
    promotion_authority_ref: ArtifactRef,
) -> None:
    expected = tuple(
        NamedAuthorityRef(name=name, artifact=artifact)
        for name, artifact in (
            ("adapter_binding", stage_artifacts.adapter_binding),
            ("admission_decision", admission_decision_ref),
            ("compiled_plan", stage_artifacts.compiled_plan),
            ("experiment_spec", stage_artifacts.governing_spec),
            ("execution_environment", stage_artifacts.execution_environment),
            ("grader", stage_artifacts.grader),
            ("grounding", stage_artifacts.grounding),
            ("health", stage_artifacts.health),
            ("promotion_authority", promotion_authority_ref),
            ("replay", stage_artifacts.replay),
            ("schedule", stage_artifacts.schedule),
            ("source_snapshot", stage_artifacts.dataset_snapshot),
            ("spec_authority", governing_authority_ref),
        )
    )
    if run_start.authority_refs != expected:
        raise Round6ExecutorError("run-start authority values are swapped, stale, or substituted")


def execute_round6_apparatus_smoke(
    *,
    stage_artifacts: Round6StageArtifacts,
    role_manifest_payload: bytes,
    request_authority_payload: bytes,
    compiled_plan_payload: bytes,
    adapter_binding_payload: bytes,
    execution_environment_payload: bytes,
    instance_inventory_payload: bytes,
    dataset_snapshot_payload: bytes,
    prompt_payload: bytes,
    gold_payload: bytes,
    semantic_canary_receipt: SemanticCanaryReceipt,
    semantic_canary_payload: bytes,
    u5_root_payload: bytes,
    u5_bundle_payload: bytes,
    governing_spec_commit_sha: str,
    governing_spec_path: str,
    promotion_commit_sha: str,
    promotion_authority_path: str,
    promotion_verifier_receipt_path: str,
    registry_start: ExperimentRegistryStart,
    run_start: RunStart,
    admission_controller: AdmissionController,
    admission_decision: AdmissionDecision,
) -> ApparatusSmokeResult | Round6ExecutionResult:
    """Run and fully replay the exact four-cell holdout smoke behind U8+U9 authority."""

    stage_artifacts.verify_role_manifest(role_manifest_payload)
    repository_root = admission_controller.repository_root.resolve()
    if repository_root != admission_controller.workspace_root.resolve():
        raise Round6ExecutorError("production repository differs from signed workspace root")
    output_namespace = admitted_output_dir(
        admission_controller, admission_decision, purpose=AdmissionPurpose.APPARATUS_SMOKE
    )
    if admission_decision.request.purpose != AdmissionPurpose.APPARATUS_SMOKE:
        raise Round6ExecutorError("apparatus smoke requires its fixed stage admission purpose")
    if registry_start.execution_stage != "apparatus_smoke":
        raise Round6ExecutorError("apparatus smoke requires exact $2 smoke registry authority")
    if any(
        value is None
        for value in (
            stage_artifacts.semantic_canary,
            stage_artifacts.smoke_prompt,
            stage_artifacts.smoke_gold,
            stage_artifacts.u5_evidence_root,
            stage_artifacts.u5_portable_bundle,
        )
    ):
        raise Round6ExecutorError("apparatus smoke admission omits a named replay source role")
    root = admission_controller.expected_root_public_key_sha256
    if root is None:
        raise Round6ExecutorError("apparatus smoke requires a signed production root")
    _require_exact_admission_artifacts(admission_decision, stage_artifacts.exact_sorted())
    spec, spec_bytes, authenticated_schedule_bytes, governing, promoted = (
        _reauthenticate_execution_authorities(
            repository_root=repository_root,
            governing_spec_commit_sha=governing_spec_commit_sha,
            governing_spec_path=governing_spec_path,
            promotion_commit_sha=promotion_commit_sha,
            promotion_authority_path=promotion_authority_path,
            promotion_verifier_receipt_path=promotion_verifier_receipt_path,
            expected_root_public_key_sha256=root,
            registry_start=registry_start,
        )
    )
    _require_git_role_refs(
        stage_artifacts,
        governing_spec_path=governing.governing_spec_path,
        spec_bytes=spec_bytes,
        schedule_path=spec.randomization.schedule.path,
        schedule_bytes=authenticated_schedule_bytes,
        promoted=promoted,
    )
    _verify_artifact_payload(
        stage_artifacts.dataset_snapshot, dataset_snapshot_payload, "frozen dataset snapshot"
    )
    if (
        stage_artifacts.dataset_snapshot.uri != spec.population.dataset_snapshot.path
        or stage_artifacts.dataset_snapshot.sha256 != spec.population.dataset_snapshot.sha256
        or stage_artifacts.dataset_snapshot.size_bytes
        != spec.population.dataset_snapshot.size_bytes
    ):
        raise Round6ExecutorError("dataset snapshot role differs from the frozen spec pin")
    compiled_plan = _parse_bound_model(
        compiled_plan_payload, stage_artifacts.compiled_plan, CompiledExecutionPlan, "compiled plan"
    )
    adapter_binding = _parse_bound_model(
        adapter_binding_payload, stage_artifacts.adapter_binding, AdapterBinding, "adapter binding"
    )
    environment = _parse_bound_model(
        execution_environment_payload,
        stage_artifacts.execution_environment,
        ExecutionEnvironmentClosure,
        "execution environment",
    )
    envelopes = compile_apparatus_smoke_envelopes(
        spec,
        instance_inventory_payload=instance_inventory_payload,
        prompt_payload=prompt_payload,
        gold_payload=gold_payload,
        compiled_plan=compiled_plan,
        adapter_binding=adapter_binding,
        execution_environment=environment,
        repo=repository_root,
        authority=governing,
        promoted_authority=promoted,
        expected_root_public_key_sha256=root,
    )
    authority_payload = {
        "schema_version": "round6-apparatus-smoke-execution/v2",
        "experiment_id": registry_start.experiment_id,
        "experiment_spec_hash": spec.digest(),
        "execution_environment_sha256": environment.closure_sha256,
        "instance_id": spec.stages.apparatus_smoke_instance_id,
        "prompt_authority": stage_artifacts.smoke_prompt,
        "gold_authority": stage_artifacts.smoke_gold,
        "request_envelopes": envelopes,
        "statistical_weight": 0,
        "confirmatory_response_reuse_permitted": False,
    }
    request_authority = ApparatusSmokeExecutionAuthority(
        **authority_payload, authority_digest=sha256_digest(authority_payload)
    )
    if (
        _parse_bound_model(
            request_authority_payload,
            stage_artifacts.request_authority,
            ApparatusSmokeExecutionAuthority,
            "smoke request authority",
        )
        != request_authority
    ):
        raise Round6ExecutorError("smoke request authority differs from compiler output")
    admission_decision_ref = _materialize_authority_model(
        output_namespace, label="apparatus-smoke-admission", authority=admission_decision
    )
    governing_authority_ref = _materialize_authority_model(
        output_namespace, label="authenticated-spec-authority", authority=governing
    )
    promotion_authority_ref = _materialize_authority_model(
        output_namespace, label="authenticated-promotion-authority", authority=promoted
    )
    _require_exact_run_start_authorities(
        run_start,
        stage_artifacts=stage_artifacts,
        admission_decision_ref=admission_decision_ref,
        governing_authority_ref=governing_authority_ref,
        promotion_authority_ref=promotion_authority_ref,
    )
    revalidate_semantic_canary_for_smoke_side_effect(
        semantic_canary_receipt,
        semantic_canary_payload,
        authority_path=spec.stages.deterministic_semantic_canary_authority.path,
        authority_sha256=spec.stages.deterministic_semantic_canary_authority.sha256,
        authority_size_bytes=spec.stages.deterministic_semantic_canary_authority.size_bytes,
        experiment_spec_sha256=spec.digest(),
        runtime_dependency_set_sha256=spec.runtime_dependencies.dependency_set_sha256,
    )
    driver = _build_production_episode_driver(
        spec=spec,
        promotion_authority=promoted,
        adapter_binding=adapter_binding,
        execution_environment=environment,
        request_envelopes=envelopes,
        prompt_inventory_payload=None,
        smoke_prompt_payload=prompt_payload,
        smoke_gold_payload=gold_payload,
        instance_inventory_payload=instance_inventory_payload,
        dataset_snapshot_payload=dataset_snapshot_payload,
        u5_root_payload=u5_root_payload,
        u5_bundle_payload=u5_bundle_payload,
        repository_root=repository_root,
        output_namespace=output_namespace,
        admission_controller=admission_controller,
        admission_decision=admission_decision,
    )
    if not callable(getattr(driver, "artifact_bundle", None)):
        raise Round6ExecutorError("production smoke driver lacks exact artifact-bundle authority")
    first = envelopes[0]
    execution = _execute_fresh_round6_run(
        output_namespace=output_namespace,
        registry_start=registry_start,
        run_start=run_start,
        expected_requests=request_authority.expected_requests,
        actual_provider="tinker",
        episode_driver=driver,
        admission_controller=admission_controller,
        admission_decision=admission_decision,
        admission_purpose=AdmissionPurpose.APPARATUS_SMOKE,
        prefill_usd_per_million_tokens=Decimal(str(first.prefill_usd_per_million_tokens)),
        sample_usd_per_million_tokens=Decimal(str(first.sample_usd_per_million_tokens)),
        clock=_utc_now,
    )
    aborted = _aborted_execution_or_require_bundle(execution, stage="smoke")
    if aborted is not None:
        return aborted
    audit = verify_round6_apparatus_smoke(
        spec=spec,
        governing_authority=governing,
        promotion_authority=promoted,
        smoke_authority=request_authority,
        semantic_canary_receipt=semantic_canary_receipt,
        prompt_payload=prompt_payload,
        gold_payload=gold_payload,
        registry=execution.registry,
        journal_payload=execution.journal_path.read_bytes(),
        journal_checkpoint=execution.journal_checkpoint,
        execution_receipt=execution.receipt,
        instance_inventory_payload=instance_inventory_payload,
        ledgers=(execution.ledger,),
        artifact_bundle=execution.artifact_bundle,
        u5_root_payload=u5_root_payload,
        u5_bundle_payload=u5_bundle_payload,
        expected_root_public_key_sha256=root,
        repo=repository_root,
    )
    if audit.total_spend_cents > spec.stages.apparatus_smoke_cap_cents:
        raise Round6ExecutorError("apparatus smoke exceeded its exact frozen $2 total cap")
    closure_artifact = _write_smoke_closure_manifest(
        output_namespace,
        stage_artifacts=stage_artifacts,
        execution=execution,
        audit=audit,
        admission_digest=admission_decision.authorization_digest,
    )
    closure = ApparatusSmokeSourceClosure(
        spec=spec,
        governing_authority=governing,
        promotion_authority=promoted,
        smoke_authority=request_authority,
        semantic_canary_receipt=semantic_canary_receipt,
        prompt_payload=prompt_payload,
        gold_payload=gold_payload,
        registry=execution.registry,
        instance_inventory_payload=instance_inventory_payload,
        ledgers=(execution.ledger,),
        journal_payload=execution.journal_path.read_bytes(),
        journal_checkpoint=execution.journal_checkpoint,
        execution_receipt=execution.receipt,
        artifact_bundle=execution.artifact_bundle,
        u5_root_payload=u5_root_payload,
        u5_bundle_payload=u5_bundle_payload,
        audit=audit,
        admission_digest=admission_decision.authorization_digest,
        source_artifacts=stage_artifacts,
        closure_artifact=closure_artifact,
    )
    return ApparatusSmokeResult(execution=execution, audit=audit, source_closure=closure)


def execute_round6_confirmatory(
    *,
    stage_artifacts: Round6StageArtifacts,
    role_manifest_payload: bytes,
    request_authority_payload: bytes,
    compiled_plan_payload: bytes,
    adapter_binding_payload: bytes,
    execution_environment_payload: bytes,
    schedule_payload: bytes,
    prompt_inventory_payload: bytes,
    instance_inventory_payload: bytes,
    dataset_snapshot_payload: bytes,
    smoke_source_closure: ApparatusSmokeSourceClosure,
    governing_spec_commit_sha: str,
    governing_spec_path: str,
    promotion_commit_sha: str,
    promotion_authority_path: str,
    promotion_verifier_receipt_path: str,
    registry_start: ExperimentRegistryStart,
    run_start: RunStart,
    admission_controller: AdmissionController,
    admission_decision: AdmissionDecision,
) -> Round6ExecutionResult:
    """Run 381 frozen rows only after fresh re-verification of the complete smoke closure."""

    stage_artifacts.verify_role_manifest(role_manifest_payload)
    repository_root = admission_controller.repository_root.resolve()
    if repository_root != admission_controller.workspace_root.resolve():
        raise Round6ExecutorError("production repository differs from signed workspace root")
    output_namespace = admitted_output_dir(
        admission_controller,
        admission_decision,
        purpose=AdmissionPurpose.CONFIRMATORY_EVALUATION,
    )
    if admission_decision.request.purpose != AdmissionPurpose.CONFIRMATORY_EVALUATION:
        raise Round6ExecutorError("confirmatory execution requires its fixed admission purpose")
    if registry_start.execution_stage != "confirmatory":
        raise Round6ExecutorError("confirmatory execution requires exact matrix registry authority")
    if stage_artifacts.prompt_inventory is None or stage_artifacts.prior_smoke_closure is None:
        raise Round6ExecutorError("confirmatory admission omits prompt or prior-smoke source role")
    root = admission_controller.expected_root_public_key_sha256
    if root is None:
        raise Round6ExecutorError("confirmatory execution requires a signed production root")
    if stage_artifacts.prior_smoke_closure != smoke_source_closure.closure_artifact:
        raise Round6ExecutorError("confirmatory artifacts omit or substitute the smoke closure")
    reconstructed_closure_payload = _smoke_closure_manifest_payload(
        stage_artifacts=smoke_source_closure.source_artifacts,
        registry_sha256=smoke_source_closure.registry.digest(),
        ledger_sha256=smoke_source_closure.ledgers[-1].digest(),
        journal_checkpoint_sha256=sha256_digest(smoke_source_closure.journal_checkpoint),
        execution_receipt_sha256=smoke_source_closure.execution_receipt.receipt_sha256,
        artifact_bundle_sha256=smoke_source_closure.artifact_bundle.bundle_digest,
        audit=smoke_source_closure.audit,
        admission_digest=smoke_source_closure.admission_digest,
    )
    if (
        sha256_bytes(reconstructed_closure_payload) != smoke_source_closure.closure_artifact.sha256
        or len(reconstructed_closure_payload) != smoke_source_closure.closure_artifact.size_bytes
    ):
        raise Round6ExecutorError("prior smoke closure manifest no longer matches its sources")
    _require_exact_admission_artifacts(admission_decision, stage_artifacts.exact_sorted())
    spec, spec_bytes, authenticated_schedule_bytes, governing, promoted = (
        _reauthenticate_execution_authorities(
            repository_root=repository_root,
            governing_spec_commit_sha=governing_spec_commit_sha,
            governing_spec_path=governing_spec_path,
            promotion_commit_sha=promotion_commit_sha,
            promotion_authority_path=promotion_authority_path,
            promotion_verifier_receipt_path=promotion_verifier_receipt_path,
            expected_root_public_key_sha256=root,
            registry_start=registry_start,
        )
    )
    _require_git_role_refs(
        stage_artifacts,
        governing_spec_path=governing.governing_spec_path,
        spec_bytes=spec_bytes,
        schedule_path=spec.randomization.schedule.path,
        schedule_bytes=authenticated_schedule_bytes,
        promoted=promoted,
    )
    _verify_artifact_payload(
        stage_artifacts.dataset_snapshot, dataset_snapshot_payload, "frozen dataset snapshot"
    )
    if (
        stage_artifacts.dataset_snapshot.uri != spec.population.dataset_snapshot.path
        or stage_artifacts.dataset_snapshot.sha256 != spec.population.dataset_snapshot.sha256
        or stage_artifacts.dataset_snapshot.size_bytes
        != spec.population.dataset_snapshot.size_bytes
    ):
        raise Round6ExecutorError("dataset snapshot role differs from the frozen spec pin")
    if schedule_payload != authenticated_schedule_bytes:
        raise Round6ExecutorError("confirmatory schedule payload differs from Git authority")
    fresh_smoke_audit = verify_round6_apparatus_smoke(
        spec=smoke_source_closure.spec,
        governing_authority=smoke_source_closure.governing_authority,
        promotion_authority=smoke_source_closure.promotion_authority,
        smoke_authority=smoke_source_closure.smoke_authority,
        semantic_canary_receipt=smoke_source_closure.semantic_canary_receipt,
        prompt_payload=smoke_source_closure.prompt_payload,
        gold_payload=smoke_source_closure.gold_payload,
        registry=smoke_source_closure.registry,
        journal_payload=smoke_source_closure.journal_payload,
        journal_checkpoint=smoke_source_closure.journal_checkpoint,
        execution_receipt=smoke_source_closure.execution_receipt,
        instance_inventory_payload=smoke_source_closure.instance_inventory_payload,
        ledgers=smoke_source_closure.ledgers,
        artifact_bundle=smoke_source_closure.artifact_bundle,
        u5_root_payload=smoke_source_closure.u5_root_payload,
        u5_bundle_payload=smoke_source_closure.u5_bundle_payload,
        expected_root_public_key_sha256=root,
        repo=repository_root,
    )
    if (
        fresh_smoke_audit != smoke_source_closure.audit
        or spec != smoke_source_closure.spec
        or governing != smoke_source_closure.governing_authority
        or promoted != smoke_source_closure.promotion_authority
        or datetime.fromisoformat(admission_decision.issued_at.replace("Z", "+00:00"))
        <= datetime.fromisoformat(fresh_smoke_audit.terminal_ended_at.replace("Z", "+00:00"))
        or admission_decision.authorization_digest == smoke_source_closure.admission_digest
    ):
        raise Round6ExecutorError("confirmatory admission lacks a fresh exact prior smoke pass")
    compiled_plan = _parse_bound_model(
        compiled_plan_payload, stage_artifacts.compiled_plan, CompiledExecutionPlan, "compiled plan"
    )
    adapter_binding = _parse_bound_model(
        adapter_binding_payload, stage_artifacts.adapter_binding, AdapterBinding, "adapter binding"
    )
    environment = _parse_bound_model(
        execution_environment_payload,
        stage_artifacts.execution_environment,
        ExecutionEnvironmentClosure,
        "execution environment",
    )
    envelopes = compile_request_envelopes(
        spec,
        schedule_payload=schedule_payload,
        prompt_inventory_payload=prompt_inventory_payload,
        compiled_plan=compiled_plan,
        adapter_binding=adapter_binding,
        execution_environment=environment,
        repo=repository_root,
        authority=governing,
        promoted_authority=promoted,
        expected_root_public_key_sha256=root,
    )
    authority_payload = {
        "schema_version": "round6-confirmatory-expected-requests/v2",
        "experiment_spec_sha256": spec.digest(),
        "execution_environment_sha256": environment.closure_sha256,
        "request_envelopes": envelopes,
    }
    request_authority = ConfirmatoryExpectedRequests(
        **authority_payload, authority_digest=sha256_digest(authority_payload)
    )
    if (
        _parse_bound_model(
            request_authority_payload,
            stage_artifacts.request_authority,
            ConfirmatoryExpectedRequests,
            "confirmatory request authority",
        )
        != request_authority
    ):
        raise Round6ExecutorError("confirmatory request authority differs from compiler output")
    admission_decision_ref = _materialize_authority_model(
        output_namespace, label="confirmatory-admission", authority=admission_decision
    )
    governing_authority_ref = _materialize_authority_model(
        output_namespace, label="authenticated-spec-authority", authority=governing
    )
    promotion_authority_ref = _materialize_authority_model(
        output_namespace, label="authenticated-promotion-authority", authority=promoted
    )
    _require_exact_run_start_authorities(
        run_start,
        stage_artifacts=stage_artifacts,
        admission_decision_ref=admission_decision_ref,
        governing_authority_ref=governing_authority_ref,
        promotion_authority_ref=promotion_authority_ref,
    )
    driver = _build_production_episode_driver(
        spec=spec,
        promotion_authority=promoted,
        adapter_binding=adapter_binding,
        execution_environment=environment,
        request_envelopes=envelopes,
        prompt_inventory_payload=prompt_inventory_payload,
        smoke_prompt_payload=None,
        smoke_gold_payload=None,
        instance_inventory_payload=instance_inventory_payload,
        dataset_snapshot_payload=dataset_snapshot_payload,
        u5_root_payload=smoke_source_closure.u5_root_payload,
        u5_bundle_payload=smoke_source_closure.u5_bundle_payload,
        repository_root=repository_root,
        output_namespace=output_namespace,
        admission_controller=admission_controller,
        admission_decision=admission_decision,
    )
    if not callable(getattr(driver, "artifact_bundle", None)):
        raise Round6ExecutorError(
            "production confirmatory driver lacks exact artifact-bundle authority"
        )
    first = envelopes[0]
    execution = _execute_fresh_round6_run(
        output_namespace=output_namespace,
        registry_start=registry_start,
        run_start=run_start,
        expected_requests=request_authority.expected_requests,
        actual_provider="tinker",
        episode_driver=driver,
        admission_controller=admission_controller,
        admission_decision=admission_decision,
        admission_purpose=AdmissionPurpose.CONFIRMATORY_EVALUATION,
        prefill_usd_per_million_tokens=Decimal(str(first.prefill_usd_per_million_tokens)),
        sample_usd_per_million_tokens=Decimal(str(first.sample_usd_per_million_tokens)),
        clock=_utc_now,
    )
    return _finalize_confirmatory_execution(
        execution,
        output_namespace=output_namespace,
        verification_arguments={
            "spec": spec,
            "governing_authority": governing,
            "promotion_authority": promoted,
            "schedule_payload": schedule_payload,
            "prompt_inventory_payload": prompt_inventory_payload,
            "expected_requests": request_authority,
            "registry": execution.registry,
            "ledgers": (execution.ledger,),
            "journal_payloads": (execution.journal_path.read_bytes(),),
            "journal_checkpoints": (execution.journal_checkpoint,),
            "execution_receipt": execution.receipt,
            "artifact_bundle": execution.artifact_bundle,
            "instance_inventory_payload": instance_inventory_payload,
            "dataset_snapshot_payload": dataset_snapshot_payload,
            "u5_root_payload": smoke_source_closure.u5_root_payload,
            "u5_bundle_payload": smoke_source_closure.u5_bundle_payload,
            "expected_root_public_key_sha256": root,
            "repo": repository_root,
        },
    )


__all__ = [
    "DurableRunEventSink",
    "EpisodeDriver",
    "EpisodeExecutionContext",
    "Round6ExecutionResult",
    "Round6ExecutorError",
    "SmokeServiceAccountingReceipt",
    "execute_round6_apparatus_smoke",
    "execute_round6_confirmatory",
]
