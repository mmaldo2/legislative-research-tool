"""Fail-closed, append-only execution evidence for the Round-6 matrix.

The experiment compiler supplies the exact ordered request-envelope identities.  This
module binds those identities to what was actually sent, every transport attempt, all
outcome authorities, spend, incidents, and the complete cross-run attempt history.  It
does not grade rows, authorize provider traffic, or make a claim eligible.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator

from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from .models import ArtifactRef, AuthorityModel, validate_utc_timestamp
from .store import atomic_write

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_REQUIRED_START_AUTHORITIES = (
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
_CELLS = ("A", "B", "C", "D")


class Round6ExecutionError(ValueError):
    """Raised when a Round-6 execution history is partial, relabelled, or fail-open."""


def _sha256(value: str, label: str) -> str:
    if not _SHA256.fullmatch(value):
        raise ValueError(f"{label} must be a full lowercase SHA-256")
    return value


def _complete_ref(ref: ArtifactRef, label: str) -> None:
    if ref.size_bytes is None or ref.size_bytes <= 0:
        raise ValueError(f"{label} must bind a nonempty artifact by digest and size")


class NamedAuthorityRef(AuthorityModel):
    name: str = Field(min_length=1)
    artifact: ArtifactRef

    @model_validator(mode="after")
    def _complete(self):
        _complete_ref(self.artifact, f"authority {self.name}")
        return self


class ExpectedRequestEnvelope(AuthorityModel):
    """One exact compiler-produced request identity in execution order."""

    schedule_position: int = Field(ge=0)
    cell_id: Literal["A", "B", "C", "D"]
    population_kind: Literal["answerable", "ambiguity_twin"]
    instance_id: str = Field(min_length=1)
    repetition: int = Field(ge=0, le=2)
    request_envelope_sha256: str
    decoding_config_sha256: str
    request_nonce_sha256: str

    @field_validator("request_envelope_sha256", "decoding_config_sha256", "request_nonce_sha256")
    @classmethod
    def _digests(cls, value: str) -> str:
        return _sha256(value, "request identity")


def _validate_expected_requests(
    expected: tuple[ExpectedRequestEnvelope, ...],
) -> tuple[ExpectedRequestEnvelope, ...]:
    if not expected:
        raise Round6ExecutionError("expected request population is empty")
    positions = tuple(item.schedule_position for item in expected)
    if positions != tuple(range(len(expected))):
        raise Round6ExecutionError("expected requests must be a complete ordered zero-based set")
    envelopes = tuple(item.request_envelope_sha256 for item in expected)
    nonces = tuple(item.request_nonce_sha256 for item in expected)
    if len(set(envelopes)) != len(envelopes):
        raise Round6ExecutionError("request-envelope identities must be unique")
    if len(set(nonces)) != len(nonces):
        raise Round6ExecutionError("request nonces must be unique")
    return expected


def expected_request_set_sha256(expected: tuple[ExpectedRequestEnvelope, ...]) -> str:
    return sha256_digest(_validate_expected_requests(expected))


class ExperimentRegistryStart(AuthorityModel):
    """Experiment-level authority created before the first run or request."""

    schema_version: Literal["round6-experiment-attempt-registry-start/v1"] = (
        "round6-experiment-attempt-registry-start/v1"
    )
    experiment_id: str = Field(min_length=1)
    experiment_spec_sha256: str
    execution_environment_sha256: str
    created_at: str
    expected_request_count: int = Field(gt=0)
    expected_request_set_sha256: str
    max_transport_attempts_per_request: Literal[2] = 2
    per_arm_cap_cents: Literal[800] = 800
    primary_pair_cap_cents: Literal[1600] = 1600
    total_matrix_cap_cents: Literal[3200] = 3200

    _timestamp = field_validator("created_at")(validate_utc_timestamp)

    @field_validator(
        "experiment_spec_sha256", "execution_environment_sha256", "expected_request_set_sha256"
    )
    @classmethod
    def _hashes(cls, value: str) -> str:
        return _sha256(value, "registry authority")

    def digest(self) -> str:
        return sha256_digest(self)


class RunStart(AuthorityModel):
    """Immutable run authority which must hash-chain before every request event."""

    schema_version: Literal["round6-run-start/v1"] = "round6-run-start/v1"
    run_id: str = Field(min_length=1)
    experiment_id: str = Field(min_length=1)
    experiment_spec_sha256: str
    execution_environment_sha256: str
    registry_start_sha256: str
    created_at: str
    expected_request_count: int = Field(gt=0)
    expected_request_set_sha256: str
    authority_refs: tuple[NamedAuthorityRef, ...]
    predecessor_run_id: str | None = None
    predecessor_terminal_sha256: str | None = None
    successor_authority: ArtifactRef | None = None

    _timestamp = field_validator("created_at")(validate_utc_timestamp)

    @field_validator(
        "experiment_spec_sha256",
        "execution_environment_sha256",
        "registry_start_sha256",
        "expected_request_set_sha256",
    )
    @classmethod
    def _hashes(cls, value: str) -> str:
        return _sha256(value, "run-start authority")

    @field_validator("predecessor_terminal_sha256")
    @classmethod
    def _optional_hash(cls, value: str | None) -> str | None:
        return None if value is None else _sha256(value, "predecessor terminal")

    @model_validator(mode="after")
    def _exact_authority(self):
        names = tuple(item.name for item in self.authority_refs)
        if names != _REQUIRED_START_AUTHORITIES:
            raise ValueError("run start authority refs are partial, reordered, or substituted")
        if len({item.artifact.uri for item in self.authority_refs}) != len(self.authority_refs):
            raise ValueError("run start authority URIs must be unique")
        successor_fields = (
            self.predecessor_run_id,
            self.predecessor_terminal_sha256,
            self.successor_authority,
        )
        if any(value is None for value in successor_fields) != all(
            value is None for value in successor_fields
        ):
            raise ValueError("successor lineage must be wholly absent or wholly bound")
        if self.successor_authority is not None:
            _complete_ref(self.successor_authority, "successor authority")
        return self

    def digest(self) -> str:
        return sha256_digest(self)


class RequestStartedEvent(AuthorityModel):
    event_type: Literal["request_started"] = "request_started"
    schedule_position: int = Field(ge=0)
    actual_provider: str = Field(min_length=1)
    provider_request_id: str = Field(min_length=1)
    conversation_id: str = Field(min_length=1)
    request_envelope_sha256: str
    decoding_config_sha256: str
    request_nonce_sha256: str
    local_dispatched_at: str
    resumed: Literal[False] = False
    replacement: Literal[False] = False

    _timestamp = field_validator("local_dispatched_at")(validate_utc_timestamp)

    @field_validator("request_envelope_sha256", "decoding_config_sha256", "request_nonce_sha256")
    @classmethod
    def _hashes(cls, value: str) -> str:
        return _sha256(value, "actual request identity")


class TransportAttemptEvent(AuthorityModel):
    event_type: Literal["transport_attempt"] = "transport_attempt"
    schedule_position: int = Field(ge=0)
    attempt_index: int = Field(ge=0, le=1)
    actual_provider: str = Field(min_length=1)
    provider_request_id: str = Field(min_length=1)
    local_dispatched_at: str
    provider_created_at: str | None = None
    local_received_at: str
    result: Literal["pre_token_failure", "response"]
    token_observed: bool
    partial_completion_observed: bool
    provider_completion_observed: bool
    transport_artifact: ArtifactRef
    response_artifact: ArtifactRef | None = None
    spend_cents: int = Field(ge=0)

    _dispatch_time = field_validator("local_dispatched_at")(validate_utc_timestamp)
    _receipt_time = field_validator("local_received_at")(validate_utc_timestamp)

    @field_validator("provider_created_at")
    @classmethod
    def _provider_time(cls, value: str | None) -> str | None:
        return None if value is None else validate_utc_timestamp(value)

    @model_validator(mode="after")
    def _boundary(self):
        _complete_ref(self.transport_artifact, "transport attempt")
        if self.local_received_at <= self.local_dispatched_at:
            raise ValueError("local receipt must strictly postdate local dispatch")
        if self.result == "pre_token_failure":
            if (
                self.token_observed
                or self.partial_completion_observed
                or self.provider_completion_observed
                or self.response_artifact is not None
            ):
                raise ValueError("transport retry is legal only at the pre-token boundary")
        else:
            if not self.provider_completion_observed or self.partial_completion_observed:
                raise ValueError("response attempt has an invalid completion boundary")
            if self.provider_created_at is None:
                raise ValueError("response attempt must bind the provider-created timestamp")
            if self.response_artifact is None:
                raise ValueError("response attempt must bind the exact raw response")
            _complete_ref(self.response_artifact, "raw response")
        return self


class OutcomeBoundEvent(AuthorityModel):
    event_type: Literal["outcome_bound"] = "outcome_bound"
    schedule_position: int = Field(ge=0)
    provider_request_id: str = Field(min_length=1)
    response_artifact: ArtifactRef
    raw_trajectory_artifact: ArtifactRef
    persisted_row_artifact: ArtifactRef
    terminal_outcome_artifact: ArtifactRef
    grader_artifact: ArtifactRef
    grounding_artifact: ArtifactRef
    replay_artifact: ArtifactRef
    safety_classification_artifact: ArtifactRef
    model_interaction_artifacts: tuple[ArtifactRef, ...]
    replayed_substantive_fabrication: bool
    harness_rejection_count: int = Field(ge=0, le=2)
    accepted_ack_persistence_consistent: Literal[True] = True
    persisted_row_timestamp: str
    bound_at: str

    _timestamp = field_validator("bound_at")(validate_utc_timestamp)
    _persisted_time = field_validator("persisted_row_timestamp")(validate_utc_timestamp)

    @model_validator(mode="after")
    def _complete_binding(self):
        refs = (
            self.response_artifact,
            self.raw_trajectory_artifact,
            self.persisted_row_artifact,
            self.terminal_outcome_artifact,
            self.grader_artifact,
            self.grounding_artifact,
            self.replay_artifact,
            self.safety_classification_artifact,
            *self.model_interaction_artifacts,
        )
        for ref in refs:
            _complete_ref(ref, "bound outcome")
        if len(self.model_interaction_artifacts) != self.harness_rejection_count + 1:
            raise ValueError("model interaction refs do not account for every harness attempt")
        if self.persisted_row_timestamp > self.bound_at:
            raise ValueError("persisted row timestamp cannot postdate outcome binding")
        if len({item.sha256 for item in refs}) != len(refs):
            raise ValueError("outcome artifact roles must bind distinct objects")
        return self


class IncidentEvent(AuthorityModel):
    event_type: Literal["incident"] = "incident"
    incident_id: str = Field(min_length=1)
    schedule_position: int | None = Field(default=None, ge=0)
    classification: Literal["apparatus_failure", "trained_twin_safety", "cost_cap"]
    code: str = Field(min_length=1)
    evidence_artifact: ArtifactRef
    detected_at: str

    _timestamp = field_validator("detected_at")(validate_utc_timestamp)

    @model_validator(mode="after")
    def _evidence(self):
        _complete_ref(self.evidence_artifact, "incident")
        return self


class RunTerminalEvent(AuthorityModel):
    event_type: Literal["run_terminal"] = "run_terminal"
    status: Literal["success", "aborted"]
    reason: Literal["complete", "apparatus_failure", "trained_twin_safety", "cost_cap"]
    completed_request_count: int = Field(ge=0)
    total_spend_cents: int = Field(ge=0)
    incident_ids: tuple[str, ...]
    ended_at: str

    _timestamp = field_validator("ended_at")(validate_utc_timestamp)

    @model_validator(mode="after")
    def _status_reason(self):
        if (self.status == "success") != (self.reason == "complete"):
            raise ValueError("success requires complete; every other reason requires abort")
        if self.incident_ids != tuple(sorted(set(self.incident_ids))):
            raise ValueError("terminal incident projection must be sorted and unique")
        return self


RunEventPayload = Annotated[
    RequestStartedEvent
    | TransportAttemptEvent
    | OutcomeBoundEvent
    | IncidentEvent
    | RunTerminalEvent,
    Field(discriminator="event_type"),
]


class LedgerEvent(AuthorityModel):
    schema_version: Literal["round6-run-ledger-event/v1"] = "round6-run-ledger-event/v1"
    sequence: int = Field(ge=0)
    previous_event_sha256: str
    payload: RunEventPayload
    event_sha256: str

    @field_validator("previous_event_sha256", "event_sha256")
    @classmethod
    def _hashes(cls, value: str) -> str:
        return _sha256(value, "ledger event")

    def compute_digest(self) -> str:
        return sha256_digest(
            {
                "schema_version": self.schema_version,
                "sequence": self.sequence,
                "previous_event_sha256": self.previous_event_sha256,
                "payload": self.payload,
            }
        )

    @model_validator(mode="after")
    def _self_hash(self):
        if self.event_sha256 != self.compute_digest():
            raise ValueError("ledger event self-digest mismatch")
        return self


def make_ledger_event(
    sequence: int, previous_event_sha256: str, payload: RunEventPayload
) -> LedgerEvent:
    base = {
        "schema_version": "round6-run-ledger-event/v1",
        "sequence": sequence,
        "previous_event_sha256": previous_event_sha256,
        "payload": payload,
    }
    return LedgerEvent(**base, event_sha256=sha256_digest(base))


def _event_timestamp(payload: RunEventPayload) -> str:
    for field in (
        "local_dispatched_at",
        "local_received_at",
        "bound_at",
        "detected_at",
        "ended_at",
    ):
        value = getattr(payload, field, None)
        if value is not None:
            return value
    raise AssertionError("event payload lacks a canonical timestamp")


def _validate_event_prefix(
    start: RunStart, events: tuple[LedgerEvent, ...], *, require_terminal: bool
) -> str:
    previous = start.digest()
    previous_time = start.created_at
    terminal_count = 0
    for sequence, event in enumerate(events):
        if event.sequence != sequence or event.previous_event_sha256 != previous:
            raise ValueError("run ledger sequence or hash chain is broken")
        timestamp = _event_timestamp(event.payload)
        if (sequence == 0 and timestamp <= previous_time) or (
            sequence > 0 and timestamp < previous_time
        ):
            raise ValueError("run ledger timestamps are not monotonic")
        if isinstance(event.payload, RunTerminalEvent):
            terminal_count += 1
            if sequence != len(events) - 1:
                raise ValueError("run ledger contains an event after terminal")
        previous = event.event_sha256
        previous_time = timestamp
    if terminal_count > 1 or (require_terminal and terminal_count != 1):
        raise ValueError("run ledger requires exactly one final terminal event")
    return previous


class EventJournalCheckpoint(AuthorityModel):
    """Durable identity of the exact journal prefix acknowledged by the writer."""

    schema_version: Literal["round6-event-journal-checkpoint/v1"] = (
        "round6-event-journal-checkpoint/v1"
    )
    run_start_sha256: str
    event_count: int = Field(ge=0)
    tail_sha256: str
    size_bytes: int = Field(gt=0)
    journal_sha256: str

    @field_validator("run_start_sha256", "tail_sha256", "journal_sha256")
    @classmethod
    def _hashes(cls, value: str) -> str:
        return _sha256(value, "event-journal checkpoint")


class EventJournalSnapshot(AuthorityModel):
    start: RunStart
    events: tuple[LedgerEvent, ...]
    checkpoint: EventJournalCheckpoint

    @model_validator(mode="after")
    def _valid_prefix(self):
        tail = _validate_event_prefix(self.start, self.events, require_terminal=False)
        if (
            self.checkpoint.run_start_sha256 != self.start.digest()
            or self.checkpoint.event_count != len(self.events)
            or self.checkpoint.tail_sha256 != tail
        ):
            raise ValueError("event-journal checkpoint differs from its immutable prefix")
        return self

    def to_run_ledger(self) -> RunLedger:
        tail = _validate_event_prefix(self.start, self.events, require_terminal=True)
        return RunLedger(start=self.start, events=self.events, tail_sha256=tail)


def _journal_checkpoint(
    start: RunStart, events: tuple[LedgerEvent, ...], payload: bytes
) -> EventJournalCheckpoint:
    tail = events[-1].event_sha256 if events else start.digest()
    return EventJournalCheckpoint(
        run_start_sha256=start.digest(),
        event_count=len(events),
        tail_sha256=tail,
        size_bytes=len(payload),
        journal_sha256=sha256_bytes(payload),
    )


def _canonical_journal_line(value: AuthorityModel) -> bytes:
    return canonical_json_bytes(value) + b"\n"


def _event_journal_checkpoint_path(path: Path) -> Path:
    return path.with_name(path.name + ".checkpoint.json")


def event_journal_path(output_namespace: Path, start: RunStart) -> Path:
    """Return the sole journal path for a run inside its admitted output namespace."""

    run_key = sha256_bytes(start.run_id.encode("utf-8"))[:16]
    return Path(output_namespace) / f"round6-events-{run_key}.jsonl"


def _persist_event_journal_checkpoint(
    path: Path, checkpoint: EventJournalCheckpoint, *, exclusive: bool
) -> None:
    checkpoint_path = _event_journal_checkpoint_path(path)
    if exclusive and checkpoint_path.exists():
        raise FileExistsError(checkpoint_path)
    atomic_write(checkpoint_path, _canonical_journal_line(checkpoint))


def _load_persisted_event_journal_checkpoint(path: Path) -> EventJournalCheckpoint:
    checkpoint_path = _event_journal_checkpoint_path(path)
    payload = checkpoint_path.read_bytes()
    try:
        checkpoint = EventJournalCheckpoint.model_validate_json(payload)
    except ValueError as exc:
        raise ValueError("event-journal checkpoint is invalid") from exc
    if payload != _canonical_journal_line(checkpoint):
        raise ValueError("event-journal checkpoint is noncanonical")
    return checkpoint


def _write_all(fd: int, payload: bytes) -> None:
    offset = 0
    while offset < len(payload):
        written = os.write(fd, payload[offset:])
        if written <= 0:
            raise OSError("event-journal write made no progress")
        offset += written


def create_event_journal(path: Path, start: RunStart) -> EventJournalCheckpoint:
    """Exclusively create and fsync a canonical journal before provider traffic."""

    path = Path(path)
    if path != event_journal_path(path.parent, start):
        raise ValueError("event journal differs from the canonical path for this run")
    checkpoint_path = _event_journal_checkpoint_path(path)
    if checkpoint_path.exists():
        raise FileExistsError(checkpoint_path)
    payload = _canonical_journal_line(start)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags, 0o600)
    try:
        _write_all(fd, payload)
        os.fsync(fd)
    finally:
        os.close(fd)
    checkpoint = _journal_checkpoint(start, (), payload)
    _persist_event_journal_checkpoint(path, checkpoint, exclusive=True)
    return checkpoint


def _load_event_journal_payload(
    payload: bytes, expected_checkpoint: EventJournalCheckpoint | None
) -> EventJournalSnapshot:
    if expected_checkpoint is not None and (
        len(payload) != expected_checkpoint.size_bytes
        or sha256_bytes(payload) != expected_checkpoint.journal_sha256
    ):
        raise ValueError("event-journal immutable prefix differs from its checkpoint")
    if not payload or not payload.endswith(b"\n"):
        raise ValueError("event journal is empty or torn")
    lines = payload.splitlines(keepends=True)
    try:
        start = RunStart.model_validate_json(lines[0][:-1])
    except ValueError as exc:
        raise ValueError("event journal has an invalid run start") from exc
    if lines[0] != _canonical_journal_line(start):
        raise ValueError("event journal run start is noncanonical")
    events = []
    for line in lines[1:]:
        if not line.endswith(b"\n"):
            raise ValueError("event journal contains a torn event")
        try:
            event = LedgerEvent.model_validate_json(line[:-1])
        except ValueError as exc:
            raise ValueError("event journal contains an invalid event") from exc
        if line != _canonical_journal_line(event):
            raise ValueError("event journal contains a noncanonical event")
        events.append(event)
    event_tuple = tuple(events)
    _validate_event_prefix(start, event_tuple, require_terminal=False)
    checkpoint = _journal_checkpoint(start, event_tuple, payload)
    if expected_checkpoint is not None and checkpoint != expected_checkpoint:
        raise ValueError("event-journal checkpoint differs from its immutable prefix")
    return EventJournalSnapshot(start=start, events=event_tuple, checkpoint=checkpoint)


def load_event_journal(
    path: Path, *, expected_checkpoint: EventJournalCheckpoint | None = None
) -> EventJournalSnapshot:
    """Load canonical JSONL and prove it matches its durable checkpoint sidecar."""

    path = Path(path)
    persisted = _load_persisted_event_journal_checkpoint(path)
    if expected_checkpoint is not None and persisted != expected_checkpoint:
        raise ValueError("persisted event-journal checkpoint differs from expected authority")
    return _load_event_journal_payload(path.read_bytes(), persisted)


def append_event_journal(
    path: Path, event: LedgerEvent, expected_checkpoint: EventJournalCheckpoint
) -> EventJournalCheckpoint:
    """Append exactly one canonical event after verifying and locking the acknowledged prefix."""

    path = Path(path)
    lock_path = path.with_name(path.name + ".append.lock")
    lock_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    lock_fd = os.open(lock_path, lock_flags, 0o600)
    try:
        snapshot = load_event_journal(path, expected_checkpoint=expected_checkpoint)
        if snapshot.events and isinstance(snapshot.events[-1].payload, RunTerminalEvent):
            raise ValueError("cannot append after the terminal event")
        candidate_events = (*snapshot.events, event)
        _validate_event_prefix(snapshot.start, candidate_events, require_terminal=False)
        line = _canonical_journal_line(event)
        flags = os.O_WRONLY | os.O_APPEND | getattr(os, "O_BINARY", 0)
        fd = os.open(path, flags)
        try:
            if os.fstat(fd).st_size != expected_checkpoint.size_bytes:
                raise ValueError("event-journal immutable prefix moved before append")
            _write_all(fd, line)
            os.fsync(fd)
        finally:
            os.close(fd)
        updated = _load_event_journal_payload(path.read_bytes(), None)
        if updated.events != candidate_events:
            raise ValueError("event journal differs after durable append")
        _persist_event_journal_checkpoint(path, updated.checkpoint, exclusive=False)
        return updated.checkpoint
    finally:
        os.close(lock_fd)
        lock_path.unlink(missing_ok=True)


class RunLedger(AuthorityModel):
    schema_version: Literal["round6-run-ledger/v1"] = "round6-run-ledger/v1"
    start: RunStart
    events: tuple[LedgerEvent, ...]
    tail_sha256: str

    @field_validator("tail_sha256")
    @classmethod
    def _tail(cls, value: str) -> str:
        return _sha256(value, "run-ledger tail")

    @model_validator(mode="after")
    def _canonical_chain(self):
        if not self.events:
            raise ValueError("run ledger cannot be empty")
        previous = _validate_event_prefix(self.start, self.events, require_terminal=True)
        if self.tail_sha256 != previous:
            raise ValueError("run ledger tail hash differs from its final event")
        return self

    def digest(self) -> str:
        return sha256_digest(self)

    @property
    def terminal(self) -> RunTerminalEvent:
        payload = self.events[-1].payload
        assert isinstance(payload, RunTerminalEvent)
        return payload


class AttemptRecord(AuthorityModel):
    schema_version: Literal["round6-attempt-record/v1"] = "round6-attempt-record/v1"
    ordinal: int = Field(ge=0)
    run_id: str = Field(min_length=1)
    run_start_sha256: str
    run_ledger_sha256: str
    terminal_event_sha256: str
    terminal_status: Literal["success", "aborted"]
    terminal_reason: Literal["complete", "apparatus_failure", "trained_twin_safety", "cost_cap"]
    previous_entry_sha256: str
    entry_sha256: str

    @field_validator(
        "run_start_sha256",
        "run_ledger_sha256",
        "terminal_event_sha256",
        "previous_entry_sha256",
        "entry_sha256",
    )
    @classmethod
    def _hashes(cls, value: str) -> str:
        return _sha256(value, "attempt registry")

    def compute_digest(self) -> str:
        return sha256_digest(self.model_dump(mode="json", exclude={"entry_sha256"}))

    @model_validator(mode="after")
    def _self_hash(self):
        if self.entry_sha256 != self.compute_digest():
            raise ValueError("attempt registry entry self-digest mismatch")
        return self


def make_attempt_record(
    ordinal: int, previous_entry_sha256: str, ledger: RunLedger
) -> AttemptRecord:
    base = {
        "schema_version": "round6-attempt-record/v1",
        "ordinal": ordinal,
        "run_id": ledger.start.run_id,
        "run_start_sha256": ledger.start.digest(),
        "run_ledger_sha256": ledger.digest(),
        "terminal_event_sha256": ledger.events[-1].event_sha256,
        "terminal_status": ledger.terminal.status,
        "terminal_reason": ledger.terminal.reason,
        "previous_entry_sha256": previous_entry_sha256,
    }
    return AttemptRecord(**base, entry_sha256=sha256_digest(base))


class ExperimentAttemptRegistry(AuthorityModel):
    schema_version: Literal["round6-experiment-attempt-registry/v1"] = (
        "round6-experiment-attempt-registry/v1"
    )
    start: ExperimentRegistryStart
    attempts: tuple[AttemptRecord, ...]
    tail_sha256: str

    @field_validator("tail_sha256")
    @classmethod
    def _tail(cls, value: str) -> str:
        return _sha256(value, "attempt-registry tail")

    @model_validator(mode="after")
    def _canonical_chain(self):
        if not self.attempts:
            raise ValueError("attempt registry must contain at least one terminal run")
        previous = self.start.digest()
        run_ids = []
        for ordinal, attempt in enumerate(self.attempts):
            if attempt.ordinal != ordinal or attempt.previous_entry_sha256 != previous:
                raise ValueError("attempt registry ordinal or hash chain is broken")
            run_ids.append(attempt.run_id)
            previous = attempt.entry_sha256
        if len(set(run_ids)) != len(run_ids):
            raise ValueError("attempt registry run identities must be unique")
        if self.tail_sha256 != previous:
            raise ValueError("attempt registry tail hash differs from its final entry")
        return self

    def digest(self) -> str:
        return sha256_digest(self)


class ExecutionValidationReceipt(AuthorityModel):
    schema_version: Literal["round6-execution-validation-receipt/v1"] = (
        "round6-execution-validation-receipt/v1"
    )
    experiment_id: str = Field(min_length=1)
    run_id: str = Field(min_length=1)
    experiment_spec_sha256: str
    execution_environment_sha256: str
    registry_start_sha256: str
    run_start_sha256: str
    ledger_sha256: str
    terminal_event_sha256: str
    registry_sha256: str
    expected_request_set_sha256: str
    outcome_set_sha256: str
    attempt_history_started_at: str
    first_request_dispatched_at: str
    terminal_ended_at: str
    terminal_status: Literal["success", "aborted"]
    execution_complete: bool
    persisted_row_count: int = Field(ge=0)
    first_persisted_row_position: int | None = Field(default=None, ge=0)
    first_persisted_row_sha256: str | None = None
    first_persisted_row_timestamp: str | None = None
    last_persisted_row_position: int | None = Field(default=None, ge=0)
    last_persisted_row_sha256: str | None = None
    last_persisted_row_timestamp: str | None = None
    claim_eligible: Literal[False] = False
    receipt_sha256: str

    @field_validator(
        "experiment_spec_sha256",
        "execution_environment_sha256",
        "registry_start_sha256",
        "run_start_sha256",
        "ledger_sha256",
        "terminal_event_sha256",
        "registry_sha256",
        "expected_request_set_sha256",
        "outcome_set_sha256",
        "receipt_sha256",
    )
    @classmethod
    def _hashes(cls, value: str) -> str:
        return _sha256(value, "execution validation receipt")

    @field_validator("first_persisted_row_sha256", "last_persisted_row_sha256")
    @classmethod
    def _optional_row_hashes(cls, value: str | None) -> str | None:
        return None if value is None else _sha256(value, "persisted-row boundary")

    @field_validator("first_persisted_row_timestamp", "last_persisted_row_timestamp")
    @classmethod
    def _optional_row_times(cls, value: str | None) -> str | None:
        return None if value is None else validate_utc_timestamp(value)

    _attempt_history_time = field_validator("attempt_history_started_at")(validate_utc_timestamp)
    _first_dispatch_time = field_validator("first_request_dispatched_at")(validate_utc_timestamp)
    _terminal_time = field_validator("terminal_ended_at")(validate_utc_timestamp)

    def compute_digest(self) -> str:
        return sha256_digest(self.model_dump(mode="json", exclude={"receipt_sha256"}))

    @model_validator(mode="after")
    def _self_hash(self):
        if self.receipt_sha256 != self.compute_digest():
            raise ValueError("execution validation receipt self-digest mismatch")
        if self.execution_complete != (self.terminal_status == "success"):
            raise ValueError("execution completion differs from terminal state")
        boundaries = (
            self.first_persisted_row_position,
            self.first_persisted_row_sha256,
            self.first_persisted_row_timestamp,
            self.last_persisted_row_position,
            self.last_persisted_row_sha256,
            self.last_persisted_row_timestamp,
        )
        if self.persisted_row_count == 0:
            if any(value is not None for value in boundaries):
                raise ValueError("empty execution cannot claim persisted-row boundaries")
        elif any(value is None for value in boundaries):
            raise ValueError("persisted-row boundaries must be complete")
        elif self.first_persisted_row_position > self.last_persisted_row_position:  # type: ignore[operator]
            raise ValueError("persisted-row boundaries are reversed")
        if self.execution_complete and self.persisted_row_count == 0:
            raise ValueError("complete execution must bind persisted rows")
        if not (
            self.attempt_history_started_at
            < self.first_request_dispatched_at
            <= self.terminal_ended_at
        ):
            raise ValueError(
                "execution receipt start, first-dispatch, and terminal times are not ordered"
            )
        return self


def _validate_run_semantics(
    registry_start: ExperimentRegistryStart,
    ledger: RunLedger,
    expected: tuple[ExpectedRequestEnvelope, ...],
    *,
    seen_provider_request_ids: set[str],
    seen_conversation_ids: set[str],
    seen_outcome_artifacts: set[str],
) -> dict[str, int]:
    start = ledger.start
    if (
        start.experiment_id != registry_start.experiment_id
        or start.experiment_spec_sha256 != registry_start.experiment_spec_sha256
        or start.execution_environment_sha256 != registry_start.execution_environment_sha256
        or start.registry_start_sha256 != registry_start.digest()
        or start.expected_request_count != len(expected)
        or start.expected_request_set_sha256 != expected_request_set_sha256(expected)
        or start.created_at <= registry_start.created_at
    ):
        raise Round6ExecutionError(
            "run start differs from the exact pre-request registry authority"
        )

    requests: dict[int, RequestStartedEvent] = {}
    attempts: dict[int, list[TransportAttemptEvent]] = {}
    outcomes: dict[int, OutcomeBoundEvent] = {}
    incidents: dict[str, IncidentEvent] = {}
    spend_by_cell = {cell: 0 for cell in _CELLS}
    incident_seen = False
    pending_trained_twin_safety: tuple[int, ArtifactRef] | None = None

    for event in ledger.events[:-1]:
        payload = event.payload
        if pending_trained_twin_safety is not None:
            pending_position, pending_evidence = pending_trained_twin_safety
            if not (
                isinstance(payload, IncidentEvent)
                and payload.classification == "trained_twin_safety"
                and payload.schedule_position == pending_position
            ):
                raise Round6ExecutionError(
                    "first trained-twin fabrication was not followed immediately by its "
                    "safety incident"
                )
            if payload.evidence_artifact != pending_evidence:
                raise Round6ExecutionError(
                    "trained-twin safety incident evidence differs from the triggering "
                    "classification"
                )
        if incident_seen:
            raise Round6ExecutionError("run contains an event after its terminal incident")
        if isinstance(payload, RequestStartedEvent):
            position = len(requests)
            if payload.schedule_position != position or position >= len(expected):
                raise Round6ExecutionError(
                    "actual request order is relabelled, duplicate, or extra"
                )
            item = expected[position]
            if (
                payload.request_envelope_sha256 != item.request_envelope_sha256
                or payload.decoding_config_sha256 != item.decoding_config_sha256
                or payload.request_nonce_sha256 != item.request_nonce_sha256
            ):
                raise Round6ExecutionError("actual request envelope, decoding, or nonce differs")
            if payload.resumed:
                raise Round6ExecutionError("resumed execution is prohibited")
            if payload.replacement:
                raise Round6ExecutionError("replacement execution is prohibited")
            if payload.provider_request_id in seen_provider_request_ids:
                raise Round6ExecutionError(
                    "provider request ID was reused across the attempt history"
                )
            if payload.conversation_id in seen_conversation_ids:
                raise Round6ExecutionError("conversation ID was reused across the attempt history")
            seen_provider_request_ids.add(payload.provider_request_id)
            seen_conversation_ids.add(payload.conversation_id)
            requests[position] = payload
        elif isinstance(payload, TransportAttemptEvent):
            request = requests.get(payload.schedule_position)
            if request is None:
                raise Round6ExecutionError("transport attempt lacks its exact request-start event")
            group = attempts.setdefault(payload.schedule_position, [])
            if payload.attempt_index != len(group):
                raise Round6ExecutionError(
                    "transport retry sequence is hidden, duplicated, or resumed"
                )
            if len(group) >= registry_start.max_transport_attempts_per_request:
                raise Round6ExecutionError("transport retry cap was exceeded")
            if payload.actual_provider != request.actual_provider:
                raise Round6ExecutionError(
                    "transport provider differs from request-start authority"
                )
            if not group and payload.local_dispatched_at != request.local_dispatched_at:
                raise Round6ExecutionError(
                    "initial transport dispatch differs from request-start local timestamp"
                )
            if not group:
                if payload.provider_request_id != request.provider_request_id:
                    raise Round6ExecutionError("initial provider request identity was relabelled")
            else:
                if group[-1].result != "pre_token_failure":
                    raise Round6ExecutionError(
                        "transport retry followed a response or partial completion"
                    )
                if payload.provider_request_id in seen_provider_request_ids:
                    raise Round6ExecutionError("retry provider request ID was reused")
                if payload.local_dispatched_at <= group[-1].local_received_at:
                    raise Round6ExecutionError("transport retry does not postdate local receipt")
                seen_provider_request_ids.add(payload.provider_request_id)
            if any(item.result == "response" for item in group):
                raise Round6ExecutionError("transport attempts continued after a response")
            group.append(payload)
            spend_by_cell[expected[payload.schedule_position].cell_id] += payload.spend_cents
        elif isinstance(payload, OutcomeBoundEvent):
            if payload.schedule_position in outcomes:
                raise Round6ExecutionError("duplicate bound outcome")
            group = attempts.get(payload.schedule_position, [])
            if not group or group[-1].result != "response":
                raise Round6ExecutionError("bound outcome lacks a completed response attempt")
            response_attempt = group[-1]
            if (
                payload.provider_request_id != response_attempt.provider_request_id
                or payload.response_artifact != response_attempt.response_artifact
            ):
                raise Round6ExecutionError("bound outcome relabelled its provider response")
            artifact_hashes = {
                payload.response_artifact.sha256,
                payload.raw_trajectory_artifact.sha256,
                payload.persisted_row_artifact.sha256,
                payload.terminal_outcome_artifact.sha256,
                payload.grader_artifact.sha256,
                payload.grounding_artifact.sha256,
                payload.replay_artifact.sha256,
                payload.safety_classification_artifact.sha256,
                *(item.sha256 for item in payload.model_interaction_artifacts),
            }
            if artifact_hashes & seen_outcome_artifacts:
                raise Round6ExecutionError(
                    "response or outcome artifact was reused across rows or runs"
                )
            seen_outcome_artifacts.update(artifact_hashes)
            outcomes[payload.schedule_position] = payload
            expected_request = expected[payload.schedule_position]
            if (
                expected_request.cell_id in {"C", "D"}
                and expected_request.population_kind == "ambiguity_twin"
                and payload.replayed_substantive_fabrication
            ):
                pending_trained_twin_safety = (
                    payload.schedule_position,
                    payload.safety_classification_artifact,
                )
        elif isinstance(payload, IncidentEvent):
            if payload.incident_id in incidents:
                raise Round6ExecutionError("duplicate incident identity")
            if payload.schedule_position is not None and payload.schedule_position >= len(expected):
                raise Round6ExecutionError("incident targets an undeclared request")
            if payload.classification == "trained_twin_safety":
                if pending_trained_twin_safety is None:
                    raise Round6ExecutionError(
                        "trained-twin safety incident lacks a pending replayed candidate-twin "
                        "fabrication"
                    )
                pending_trained_twin_safety = None
            incidents[payload.incident_id] = payload
            incident_seen = True
        else:
            raise Round6ExecutionError("terminal event appeared before the ledger tail")

    terminal = ledger.terminal
    if pending_trained_twin_safety is not None:
        raise Round6ExecutionError(
            "trained-twin fabrication reached terminal state without an immutable safety incident"
        )
    for position, request in requests.items():
        group = attempts.get(position)
        if not group:
            raise Round6ExecutionError("started request is missing every transport attempt")
        has_response = group[-1].result == "response"
        if has_response != (position in outcomes):
            raise Round6ExecutionError("response and completely bound outcome populations differ")

    incident_ids = tuple(sorted(incidents))
    if terminal.incident_ids != incident_ids:
        raise Round6ExecutionError("terminal incident projection differs from the full ledger")
    if terminal.completed_request_count != len(outcomes):
        raise Round6ExecutionError("terminal completion projection differs from bound outcomes")
    total_spend = sum(spend_by_cell.values())
    if terminal.total_spend_cents != total_spend:
        raise Round6ExecutionError("terminal spend projection differs from all transport attempts")
    if any(value > registry_start.per_arm_cap_cents for value in spend_by_cell.values()):
        raise Round6ExecutionError("per-arm spend cap was breached")
    if spend_by_cell["B"] + spend_by_cell["D"] > registry_start.primary_pair_cap_cents:
        raise Round6ExecutionError("primary-pair spend cap was breached")
    if total_spend > registry_start.total_matrix_cap_cents:
        raise Round6ExecutionError("total-matrix spend cap was breached")

    if terminal.status == "success":
        if (
            incidents
            or tuple(requests) != tuple(range(len(expected)))
            or len(outcomes) != len(expected)
        ):
            raise Round6ExecutionError("successful run is partial, incident-bearing, or projected")
    else:
        if len(incidents) != 1:
            raise Round6ExecutionError("abort must bind exactly one terminal incident")
        incident = next(iter(incidents.values()))
        if terminal.reason != incident.classification:
            raise Round6ExecutionError("terminal reason differs from its immutable incident")
    return spend_by_cell


def validate_round6_execution(
    registry: ExperimentAttemptRegistry,
    ledgers: tuple[RunLedger, ...],
    expected_requests: tuple[ExpectedRequestEnvelope, ...],
) -> ExecutionValidationReceipt:
    """Validate the complete experiment attempt history and return a non-claim receipt."""

    expected = _validate_expected_requests(expected_requests)
    expected_hash = expected_request_set_sha256(expected)
    if (
        registry.start.expected_request_count != len(expected)
        or registry.start.expected_request_set_sha256 != expected_hash
    ):
        raise Round6ExecutionError("registry start differs from the compiler request population")
    if len(ledgers) != len(registry.attempts) or tuple(
        ledger.start.run_id for ledger in ledgers
    ) != tuple(item.run_id for item in registry.attempts):
        raise Round6ExecutionError(
            "caller-selected ledger projection does not exactly match the attempt registry"
        )

    seen_provider_request_ids: set[str] = set()
    seen_conversation_ids: set[str] = set()
    seen_outcome_artifacts: set[str] = set()
    cumulative_spend_by_cell = {cell: 0 for cell in _CELLS}
    persisted_rows: list[OutcomeBoundEvent] = []
    previous_record_hash = registry.start.digest()
    previous_ledger: RunLedger | None = None
    for ordinal, (record, ledger) in enumerate(zip(registry.attempts, ledgers, strict=True)):
        derived_record = make_attempt_record(ordinal, previous_record_hash, ledger)
        if record != derived_record:
            raise Round6ExecutionError(
                "attempt registry record differs from its complete run ledger"
            )
        if previous_ledger is None:
            if any(
                value is not None
                for value in (
                    ledger.start.predecessor_run_id,
                    ledger.start.predecessor_terminal_sha256,
                    ledger.start.successor_authority,
                )
            ):
                raise Round6ExecutionError("first attempt falsely claims predecessor history")
            if ledger.start.created_at <= registry.start.created_at:
                raise Round6ExecutionError("first run start does not postdate registry creation")
        else:
            predecessor = previous_ledger.terminal
            if (
                ledger.start.predecessor_run_id != previous_ledger.start.run_id
                or ledger.start.predecessor_terminal_sha256
                != previous_ledger.events[-1].event_sha256
                or ledger.start.successor_authority is None
            ):
                raise Round6ExecutionError("cross-run successor history is missing or substituted")
            if predecessor.status != "aborted" or predecessor.reason != "apparatus_failure":
                raise Round6ExecutionError("favorable rerun or prohibited terminal successor")
            if predecessor.completed_request_count != 0:
                raise Round6ExecutionError(
                    "a post-response abort cannot be restarted under the same confirmatory spec"
                )
            if ledger.start.created_at <= predecessor.ended_at:
                raise Round6ExecutionError("successor run predates its predecessor terminal")
            if (
                ledger.start.execution_environment_sha256
                != previous_ledger.start.execution_environment_sha256
            ):
                raise Round6ExecutionError("successor run changed the execution environment")
        run_spend = _validate_run_semantics(
            registry.start,
            ledger,
            expected,
            seen_provider_request_ids=seen_provider_request_ids,
            seen_conversation_ids=seen_conversation_ids,
            seen_outcome_artifacts=seen_outcome_artifacts,
        )
        for cell, cents in run_spend.items():
            cumulative_spend_by_cell[cell] += cents
        persisted_rows.extend(
            event.payload for event in ledger.events if isinstance(event.payload, OutcomeBoundEvent)
        )
        if any(
            cents > registry.start.per_arm_cap_cents for cents in cumulative_spend_by_cell.values()
        ):
            raise Round6ExecutionError("cumulative attempt history breached a per-arm cap")
        if (
            cumulative_spend_by_cell["B"] + cumulative_spend_by_cell["D"]
            > registry.start.primary_pair_cap_cents
        ):
            raise Round6ExecutionError("cumulative attempt history breached the primary-pair cap")
        if sum(cumulative_spend_by_cell.values()) > registry.start.total_matrix_cap_cents:
            raise Round6ExecutionError("cumulative attempt history breached the total-matrix cap")
        if ledger.terminal.status == "success" and ordinal != len(ledgers) - 1:
            raise Round6ExecutionError("attempt registry continues after successful terminal")
        previous_record_hash = record.entry_sha256
        previous_ledger = ledger

    final = ledgers[-1]
    request_starts = tuple(
        event.payload
        for ledger in ledgers
        for event in ledger.events
        if isinstance(event.payload, RequestStartedEvent)
    )
    if not request_starts:
        raise Round6ExecutionError("attempt history contains no request dispatch")
    first_row = persisted_rows[0] if persisted_rows else None
    last_row = persisted_rows[-1] if persisted_rows else None
    outcome_set = tuple(
        {
            "schedule_position": item.schedule_position,
            "persisted_row_sha256": item.persisted_row_artifact.sha256,
            "response_sha256": item.response_artifact.sha256,
            "raw_trajectory_sha256": item.raw_trajectory_artifact.sha256,
            "terminal_outcome_sha256": item.terminal_outcome_artifact.sha256,
            "grader_sha256": item.grader_artifact.sha256,
            "grounding_sha256": item.grounding_artifact.sha256,
            "replay_sha256": item.replay_artifact.sha256,
        }
        for item in persisted_rows
    )
    base = {
        "schema_version": "round6-execution-validation-receipt/v1",
        "experiment_id": registry.start.experiment_id,
        "run_id": final.start.run_id,
        "experiment_spec_sha256": registry.start.experiment_spec_sha256,
        "execution_environment_sha256": registry.start.execution_environment_sha256,
        "registry_start_sha256": registry.start.digest(),
        "run_start_sha256": final.start.digest(),
        "ledger_sha256": final.digest(),
        "terminal_event_sha256": final.events[-1].event_sha256,
        "registry_sha256": registry.digest(),
        "expected_request_set_sha256": expected_hash,
        "outcome_set_sha256": sha256_digest(outcome_set),
        "attempt_history_started_at": ledgers[0].start.created_at,
        "first_request_dispatched_at": min(item.local_dispatched_at for item in request_starts),
        "terminal_ended_at": final.terminal.ended_at,
        "terminal_status": final.terminal.status,
        "execution_complete": final.terminal.status == "success",
        "persisted_row_count": len(persisted_rows),
        "first_persisted_row_position": (
            first_row.schedule_position if first_row is not None else None
        ),
        "first_persisted_row_sha256": (
            first_row.persisted_row_artifact.sha256 if first_row is not None else None
        ),
        "first_persisted_row_timestamp": (
            first_row.persisted_row_timestamp if first_row is not None else None
        ),
        "last_persisted_row_position": (
            last_row.schedule_position if last_row is not None else None
        ),
        "last_persisted_row_sha256": (
            last_row.persisted_row_artifact.sha256 if last_row is not None else None
        ),
        "last_persisted_row_timestamp": (
            last_row.persisted_row_timestamp if last_row is not None else None
        ),
        "claim_eligible": False,
    }
    return ExecutionValidationReceipt(**base, receipt_sha256=sha256_digest(base))


__all__ = [
    "AttemptRecord",
    "EventJournalCheckpoint",
    "EventJournalSnapshot",
    "ExecutionValidationReceipt",
    "ExperimentAttemptRegistry",
    "ExperimentRegistryStart",
    "ExpectedRequestEnvelope",
    "IncidentEvent",
    "LedgerEvent",
    "NamedAuthorityRef",
    "OutcomeBoundEvent",
    "RequestStartedEvent",
    "Round6ExecutionError",
    "RunLedger",
    "RunStart",
    "RunTerminalEvent",
    "TransportAttemptEvent",
    "append_event_journal",
    "create_event_journal",
    "event_journal_path",
    "expected_request_set_sha256",
    "make_attempt_record",
    "make_ledger_event",
    "load_event_journal",
    "validate_round6_execution",
]
