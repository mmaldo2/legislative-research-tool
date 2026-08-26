"""Small, resumable scientific-evaluation kernel for the active U8B Gate 2 run.

Historical V1-V6 modules remain read-only compatibility code.  This module deliberately
contains no provider client construction and no successor-proposal machinery.  Provider
adapters must hand it a strict :class:`ProviderEvidence` record at the dispatch boundary.
"""

from __future__ import annotations

import json
import os
import platform
import subprocess
import tempfile
import uuid
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from importlib import metadata
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from pydantic import Field, JsonValue, field_validator, model_validator

from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from .models import AuthorityModel
from .store import atomic_write, atomic_write_new

Route = Literal["claude", "tinker"]
CapBasis = Literal["incremental_new_run", "combined_with_historical_liability"]
PositionStatus = Literal["not_sent", "dispatch_intent", "raw_saved", "completed"]

ACTIVE_RUNTIME_PATHS = (
    "lab/qualification/u8b_gate2_active.py",
    "lab/qualification/u8b_gate2_v2_selection.py",
    "lab/qualification/u8b_gate2_v2_protocol.py",
    "lab/qualification/u8b_gate2_v2_production.py",
    "lab/qualification/u8b_gate2_v3_execution.py",
    "lab/qualification/canonical.py",
    "lab/qualification/store.py",
    "lab/qualification/models.py",
    "lab/graders.py",
    "lab/solvers.py",
    "lab/grounding.py",
    "lab/qualification/replay.py",
    "lab/experiments/lift_analysis.py",
    "lab/qualification/reporting.py",
    "lab/qualification/claim_reporting.py",
)
REQUIRED_PACKAGES = ("pydantic", "claude-agent-sdk", "tinker", "tinker-cookbook")
ACTIVE_TRANSMISSION_CATEGORIES = (
    "prompts",
    "legislative_context",
    "tool_observations",
    "model_interactions",
    "model_outputs",
    "provider_usage_receipts",
)
MAXIMUM_ELAPSED = timedelta(hours=72)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _money(value: str | Decimal, *, label: str) -> Decimal:
    try:
        parsed = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError(f"{label} is not valid money") from exc
    if not parsed.is_finite() or parsed < 0:
        raise ValueError(f"{label} must be finite and nonnegative")
    return parsed


def _parse_time(value: str, *, label: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{label} must be ISO-8601") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"{label} must include a timezone")
    return parsed.astimezone(UTC)


def semantic_artifact_digest(payload: bytes) -> str:
    """Identity for structured JSON that ignores whitespace and newline representation."""

    try:
        value = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("structured scientific artifact is not valid JSON") from exc
    return sha256_digest(value)


def semantic_source_digest(repo: Path, paths: tuple[str, ...]) -> str:
    """Digest scientific source while ignoring platform newline representation."""

    normalized = tuple(
        (
            path,
            (repo / path).read_text(encoding="utf-8").replace("\r\n", "\n").replace("\r", "\n"),
        )
        for path in paths
    )
    return sha256_digest(normalized)


class SchedulePosition(AuthorityModel):
    position: int = Field(ge=0)
    candidate_id: str = Field(min_length=1)
    route: Route
    model: str = Field(min_length=1)
    adapter_id: str | None = None
    maximum_debit_usd: str

    @model_validator(mode="after")
    def _route_identity(self) -> SchedulePosition:
        _money(self.maximum_debit_usd, label="position reservation")
        if self.route == "claude" and self.adapter_id is not None:
            raise ValueError("Claude schedule positions cannot carry an adapter")
        if self.route == "tinker" and not self.adapter_id:
            raise ValueError("Tinker schedule positions require an adapter")
        return self


class ScientificProtocol(AuthorityModel):
    schema_version: Literal["u8b-gate2-scientific-protocol/v1"] = "u8b-gate2-scientific-protocol/v1"
    schedule: tuple[SchedulePosition, ...]
    candidate_set_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    provider_policy_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    tool_surface_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    grader_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    analysis_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    exposure_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    required_transmission_categories: tuple[str, ...]
    maximum_elapsed_hours: Literal[72] = 72
    fixed_denominator: int = Field(ge=1)
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> ScientificProtocol:
        if self.fixed_denominator != len(self.schedule):
            raise ValueError("fixed denominator differs from the schedule")
        if tuple(item.position for item in self.schedule) != tuple(range(len(self.schedule))):
            raise ValueError("schedule positions must be contiguous and ordered")
        if len({item.candidate_id for item in self.schedule}) != len(self.schedule):
            raise ValueError("schedule repeats a candidate")
        if not self.required_transmission_categories or len(
            set(self.required_transmission_categories)
        ) != len(self.required_transmission_categories):
            raise ValueError("required transmission categories must be nonempty and unique")
        expected = sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
        if self.record_sha256 != expected:
            raise ValueError("scientific protocol identity differs")
        return self

    @classmethod
    def create(
        cls, *, schedule: Sequence[SchedulePosition | Mapping[str, Any]], **values: Any
    ) -> ScientificProtocol:
        normalized = tuple(
            item if isinstance(item, SchedulePosition) else SchedulePosition.model_validate(item)
            for item in schedule
        )
        body = {**values, "schedule": normalized, "fixed_denominator": len(normalized)}
        draft = cls.model_construct(**body, record_sha256="0" * 64)
        return cls(
            **body,
            record_sha256=sha256_digest(draft.model_dump(mode="json", exclude={"record_sha256"})),
        )


class ExecutionIdentity(AuthorityModel):
    schema_version: Literal["qualification-execution-identity/v1"] = (
        "qualification-execution-identity/v1"
    )
    implementation_commit: str = Field(pattern=r"^[0-9a-f]{40}$")
    active_runtime_paths: tuple[str, ...]
    python_version: str = Field(min_length=1)
    required_packages: dict[str, str]
    lockfile_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    container_image_id: str | None = None

    @model_validator(mode="after")
    def _bounded(self) -> ExecutionIdentity:
        if not self.active_runtime_paths or len(set(self.active_runtime_paths)) != len(
            self.active_runtime_paths
        ):
            raise ValueError("active runtime paths must be nonempty and unique")
        if not self.required_packages:
            raise ValueError("required package versions are empty")
        return self


def _path_is_within(path: str, root: str) -> bool:
    candidate = PurePosixPath(path.replace("\\", "/"))
    bounded = PurePosixPath(root.replace("\\", "/"))
    return candidate.is_relative_to(bounded)


def verify_execution_identity(
    repo: Path,
    identity: ExecutionIdentity,
    *,
    observed_commit: str | None = None,
    dirty_paths: Sequence[str] | None = None,
    python_version: str | None = None,
    package_versions: Mapping[str, str] | None = None,
    container_image_id: str | None = None,
) -> None:
    """Perform one bounded source/environment check immediately before dispatch."""

    repo = repo.resolve()
    if observed_commit is None:
        observed_commit = subprocess.check_output(
            ["git", "-C", str(repo), "rev-parse", "HEAD"], text=True
        ).strip()
    if observed_commit != identity.implementation_commit:
        raise RuntimeError("implementation revision differs")
    if dirty_paths is None:
        output = subprocess.check_output(
            [
                "git",
                "-C",
                str(repo),
                "status",
                "--porcelain=v1",
                "-z",
                "--untracked-files=all",
                "--",
                *identity.active_runtime_paths,
            ]
        )
        entries = output.split(b"\0")
        parsed_paths: list[str] = []
        index = 0
        while index < len(entries) and entries[index]:
            record = entries[index]
            parsed_paths.append(record[3:].decode(errors="surrogateescape").replace("\\", "/"))
            if any(marker in record[:2] for marker in (b"R", b"C")):
                index += 1
                if index < len(entries) and entries[index]:
                    parsed_paths.append(
                        entries[index].decode(errors="surrogateescape").replace("\\", "/")
                    )
            index += 1
        dirty_paths = tuple(parsed_paths)
    bounded_dirty = tuple(
        path
        for path in dirty_paths
        if any(_path_is_within(path, root) for root in identity.active_runtime_paths)
    )
    if bounded_dirty:
        raise RuntimeError(f"active runtime path is dirty: {bounded_dirty[0]}")
    observed_python = python_version or platform.python_version()
    if observed_python != identity.python_version:
        raise RuntimeError("Python version differs")
    observed_packages = dict(package_versions or {})
    if package_versions is None:
        observed_packages = {name: metadata.version(name) for name in identity.required_packages}
    if observed_packages != identity.required_packages:
        raise RuntimeError("required package versions differ")
    if (
        identity.container_image_id is not None
        and container_image_id != identity.container_image_id
    ):
        raise RuntimeError("required container image identity differs")


class ScopedAuthorization(AuthorityModel):
    schema_version: Literal["qualification-scoped-authorization/v1"] = (
        "qualification-scoped-authorization/v1"
    )
    run_id: str = Field(pattern=r"^[A-Za-z0-9._-]{1,128}$")
    protocol_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    provider_routes: tuple[Route, ...]
    model_routes: tuple[str, ...]
    transmission_categories: tuple[str, ...]
    spend_cap_usd: str
    cap_basis: CapBasis
    historical_liability_usd: str = "0"
    expires_at: str
    execution_scope: Literal["external", "local_simulation"] = "external"
    authorization_id: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> ScopedAuthorization:
        cap = _money(self.spend_cap_usd, label="authorization cap")
        liability = _money(self.historical_liability_usd, label="historical liability")
        if self.cap_basis == "incremental_new_run" and liability != 0:
            raise ValueError("incremental cap must report historical liability separately")
        if self.cap_basis == "combined_with_historical_liability" and liability > cap:
            raise ValueError("historical liability exceeds the combined cap")
        _parse_time(self.expires_at, label="authorization expiry")
        for label, values in (
            ("provider routes", self.provider_routes),
            ("model routes", self.model_routes),
            ("transmission categories", self.transmission_categories),
        ):
            if not values or len(set(values)) != len(values):
                raise ValueError(f"{label} must be nonempty and unique")
        expected = sha256_digest(self.model_dump(mode="json", exclude={"authorization_id"}))
        if self.authorization_id != expected:
            raise ValueError("authorization identity differs")
        return self

    @property
    def new_run_cap_usd(self) -> Decimal:
        cap = Decimal(self.spend_cap_usd)
        if self.cap_basis == "combined_with_historical_liability":
            return cap - Decimal(self.historical_liability_usd)
        return cap

    @classmethod
    def create(cls, **values: Any) -> ScopedAuthorization:
        draft = cls.model_construct(**values, authorization_id="0" * 64)
        return cls(
            **values,
            authorization_id=sha256_digest(
                draft.model_dump(mode="json", exclude={"authorization_id"})
            ),
        )


class AuthorizationRevocation(AuthorityModel):
    schema_version: Literal["qualification-authorization-revocation/v1"] = (
        "qualification-authorization-revocation/v1"
    )
    authorization_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    revoked_at: str
    reason: str = Field(min_length=1)

    @field_validator("revoked_at")
    @classmethod
    def _time(cls, value: str) -> str:
        _parse_time(value, label="revocation timestamp")
        return value


class EvidenceMessage(AuthorityModel):
    role: Literal["system", "user", "assistant", "tool"]
    content: str
    tool_use_id: str | None = None


class EvidenceToolCall(AuthorityModel):
    call_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    arguments: JsonValue


class EvidenceToolObservation(AuthorityModel):
    call_id: str = Field(min_length=1)
    content: JsonValue


class ProviderEvidence(AuthorityModel):
    schema_version: Literal["qualification-provider-evidence/v1"] = (
        "qualification-provider-evidence/v1"
    )
    schedule_position: int = Field(ge=0)
    candidate_id: str = Field(min_length=1)
    provider: Route
    model: str = Field(min_length=1)
    adapter_id: str | None
    answer: JsonValue
    messages: tuple[EvidenceMessage, ...]
    tool_calls: tuple[EvidenceToolCall, ...]
    tool_observations: tuple[EvidenceToolObservation, ...]
    usage: dict[str, int | str | None]
    stop_reason: str | None
    started_at: str
    completed_at: str

    @model_validator(mode="after")
    def _times(self) -> ProviderEvidence:
        if not self.messages:
            raise ValueError("provider evidence has no messages")
        _parse_time(self.started_at, label="provider start")
        _parse_time(self.completed_at, label="provider completion")
        return self


class ActiveOutcomeKind(StrEnum):
    SUCCESS = "success"
    MODEL_FAILURE = "model_failure"
    UNKNOWN_DISPATCH = "unknown_dispatch"


class ApparatusPauseError(RuntimeError):
    """A newly observed apparatus outcome was persisted; operator review is required."""

    def __init__(self, position: int, code: str) -> None:
        self.position = position
        self.code = code
        super().__init__(
            f"apparatus outcome at position {position} ({code}); resume requires operator review"
        )


class ActiveOutcome(AuthorityModel):
    kind: ActiveOutcomeKind
    code: str = Field(min_length=1)
    owner: Literal["model", "apparatus"]
    intention_to_treat: Literal[True] = True

    @model_validator(mode="after")
    def _owner_matches_kind(self) -> ActiveOutcome:
        expected = "apparatus" if self.kind == ActiveOutcomeKind.UNKNOWN_DISPATCH else "model"
        if self.owner != expected:
            raise ValueError("active outcome owner differs from its kind")
        return self


class GradeResult(AuthorityModel):
    outcome: ActiveOutcome
    correct: bool | None
    details: JsonValue | None = None

    @model_validator(mode="after")
    def _correctness_matches_outcome(self) -> GradeResult:
        expected = {
            ActiveOutcomeKind.SUCCESS: True,
            ActiveOutcomeKind.MODEL_FAILURE: False,
            ActiveOutcomeKind.UNKNOWN_DISPATCH: None,
        }[self.outcome.kind]
        if self.correct is not expected:
            raise ValueError("correctness verdict differs from the typed outcome")
        return self


def extract_provider_evidence(
    payload: Mapping[str, Any],
    *,
    schedule_position: int,
    candidate_id: str,
    provider: Route,
    model: str,
    adapter_id: str | None,
) -> tuple[ProviderEvidence, tuple[str, ...]]:
    """Construct evidence from an explicit allowlist; unknown values are never inspected."""

    known = {
        "answer",
        "messages",
        "tool_calls",
        "tool_observations",
        "usage",
        "stop_reason",
        "started_at",
        "completed_at",
    }
    ignored = tuple(
        sorted(
            f"{key}:{type(value).__name__}" for key, value in payload.items() if key not in known
        )
    )
    messages = tuple(EvidenceMessage.model_validate(item) for item in payload.get("messages", ()))
    calls = tuple(EvidenceToolCall.model_validate(item) for item in payload.get("tool_calls", ()))
    observations = tuple(
        EvidenceToolObservation.model_validate(item)
        for item in payload.get("tool_observations", ())
    )
    usage_raw = payload.get("usage", {})
    if not isinstance(usage_raw, Mapping):
        raise ValueError("provider usage must be a mapping")
    allowed_usage = {"input_tokens", "output_tokens", "cost_usd", "request_id"}
    usage = {key: usage_raw[key] for key in allowed_usage if key in usage_raw}
    return (
        ProviderEvidence(
            schedule_position=schedule_position,
            candidate_id=candidate_id,
            provider=provider,
            model=model,
            adapter_id=adapter_id,
            answer=payload["answer"],
            messages=messages,
            tool_calls=calls,
            tool_observations=observations,
            usage=usage,
            stop_reason=payload.get("stop_reason"),
            started_at=payload["started_at"],
            completed_at=payload["completed_at"],
        ),
        ignored,
    )


class PositionState(AuthorityModel):
    schema_version: Literal["qualification-position-state/v1"] = "qualification-position-state/v1"
    position: int = Field(ge=0)
    candidate_id: str = Field(min_length=1)
    status: PositionStatus
    call_id: str = Field(min_length=1)
    reserved_usd: str
    dispatch_intent_at: str
    raw_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    outcome: ActiveOutcome | None = None
    correct: bool | None = None
    grade_details: JsonValue | None = None
    not_sent_proofs: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _transition_shape(self) -> PositionState:
        _money(self.reserved_usd, label="position reservation")
        _parse_time(self.dispatch_intent_at, label="dispatch intent")
        if self.status == "not_sent" and not self.not_sent_proofs:
            raise ValueError("not-sent state lacks provider-side proof")
        if self.status == "raw_saved" and self.raw_sha256 is None:
            raise ValueError("raw-saved state lacks evidence identity")
        if self.status == "completed":
            if self.outcome is None:
                raise ValueError("completed state lacks an outcome")
            GradeResult(outcome=self.outcome, correct=self.correct)
        return self


class RunReport(AuthorityModel):
    schema_version: Literal["qualification-run-report/v1"] = "qualification-run-report/v1"
    total_positions: int
    completed_positions: int
    correct_positions: int
    unknown_positions: tuple[int, ...]
    reserved_usd: str
    final_manifest_sha256: str


class RunLockedError(RuntimeError):
    pass


class DispatchUncertainError(RuntimeError):
    pass


class ProviderNoSendProof(AuthorityModel):
    schema_version: Literal["qualification-provider-no-send/v1"] = (
        "qualification-provider-no-send/v1"
    )
    schedule_position: int = Field(ge=0)
    call_id: str = Field(min_length=1)
    provider: Route
    checked_at: str
    status: Literal["not_sent"] = "not_sent"

    @field_validator("checked_at")
    @classmethod
    def _checked_time(cls, value: str) -> str:
        _parse_time(value, label="provider no-send check")
        return value


class DispatchNotSentError(RuntimeError):
    """A provider adapter has authoritative evidence that no network send occurred."""

    def __init__(self, proof: ProviderNoSendProof):
        self.proof = ProviderNoSendProof.model_validate_json(canonical_json_bytes(proof))
        super().__init__(f"provider confirms no send for {self.proof.call_id}")


class _RunLock(AbstractContextManager["_RunLock"]):
    def __init__(self, path: Path, *, blocking: bool):
        self.path = path
        self.blocking = blocking
        self._file: Any = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._file = self.path.open("a+b")
        self._file.seek(0, os.SEEK_END)
        if self._file.tell() == 0:
            self._file.write(b"0")
            self._file.flush()
        self._file.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                mode = msvcrt.LK_LOCK if self.blocking else msvcrt.LK_NBLCK
                msvcrt.locking(self._file.fileno(), mode, 1)
            else:
                import fcntl

                flags = fcntl.LOCK_EX | (0 if self.blocking else fcntl.LOCK_NB)
                fcntl.flock(self._file.fileno(), flags)
        except OSError as exc:
            self._file.close()
            self._file = None
            raise RunLockedError(f"run is already active: {self.path.parent}") from exc
        return self

    def __exit__(self, exc_type, exc, tb):
        if self._file is not None:
            try:
                if os.name == "nt":
                    import msvcrt

                    self._file.seek(0)
                    msvcrt.locking(self._file.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(self._file.fileno(), fcntl.LOCK_UN)
            finally:
                self._file.close()
        return False


class ActiveRunStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.state_dir = self.root / "positions"
        self.raw_dir = self.root / "raw"

    def lock(self, *, blocking: bool = True) -> _RunLock:
        return _RunLock(self.root / "run.lock", blocking=blocking)

    def _state_path(self, position: int) -> Path:
        return self.state_dir / f"{position:04d}.json"

    def _raw_path(self, position: int) -> Path:
        return self.raw_dir / f"{position:04d}.json"

    @staticmethod
    def _bind_immutable(path: Path, payload: bytes, *, label: str) -> None:
        if path.exists():
            if path.read_bytes() != payload:
                raise RuntimeError(f"run {label} already differs")
            return
        atomic_write_new(path, payload)

    def publish_revocation(
        self, revocation: AuthorizationRevocation, authorization: ScopedAuthorization
    ) -> None:
        if revocation.authorization_id != authorization.authorization_id:
            raise RuntimeError("revocation covers a different authorization")
        self._bind_immutable(
            self.root / "revocation.json",
            canonical_json_bytes(revocation),
            label="revocation",
        )

    def load_revocation(self) -> AuthorizationRevocation | None:
        path = self.root / "revocation.json"
        return (
            AuthorizationRevocation.model_validate_json(path.read_bytes())
            if path.exists()
            else None
        )

    def bind_authority(
        self,
        protocol: ScientificProtocol,
        authorization: ScopedAuthorization,
        revocation: AuthorizationRevocation | None,
        execution_identity: ExecutionIdentity | None,
    ) -> AuthorizationRevocation | None:
        self._bind_immutable(
            self.root / "protocol.json",
            canonical_json_bytes(protocol),
            label="scientific protocol",
        )
        self._bind_immutable(
            self.root / "authorization.json",
            canonical_json_bytes(authorization),
            label="authorization",
        )
        if execution_identity is not None:
            self._bind_immutable(
                self.root / "execution_identity.json",
                canonical_json_bytes(execution_identity),
                label="execution identity",
            )
        revocation_path = self.root / "revocation.json"
        if revocation is not None:
            if revocation.authorization_id != authorization.authorization_id:
                raise RuntimeError("revocation covers a different authorization")
            self._bind_immutable(
                revocation_path,
                canonical_json_bytes(revocation),
                label="revocation",
            )
        return self.load_revocation()

    def position_state(self, position: int) -> PositionState | None:
        path = self._state_path(position)
        return PositionState.model_validate_json(path.read_bytes()) if path.exists() else None

    def position_states(self) -> tuple[PositionState, ...]:
        if not self.state_dir.exists():
            return ()
        return tuple(
            PositionState.model_validate_json(path.read_bytes())
            for path in sorted(self.state_dir.glob("*.json"))
        )

    def reserved_usd(self) -> Decimal:
        return sum(
            (
                Decimal(state.reserved_usd)
                for state in self.position_states()
                if state.status != "not_sent"
            ),
            Decimal(0),
        )

    def reserve_intent(
        self,
        position: SchedulePosition,
        authorization: ScopedAuthorization,
        *,
        now: datetime,
        live_reservation_usd: Decimal | None = None,
        reserved_before_usd: Decimal | None = None,
    ) -> PositionState:
        previous = self.position_state(position.position)
        if previous is not None and previous.status != "not_sent":
            raise RuntimeError("schedule position already has durable state")
        reservation = (
            Decimal(position.maximum_debit_usd)
            if live_reservation_usd is None
            else live_reservation_usd
        )
        cap = authorization.new_run_cap_usd
        reserved_before = (
            self.reserved_usd() if reserved_before_usd is None else reserved_before_usd
        )
        if reserved_before + reservation > cap:
            raise RuntimeError("next reservation exceeds the authorized remaining cap")
        state = PositionState(
            position=position.position,
            candidate_id=position.candidate_id,
            status="dispatch_intent",
            call_id=f"{authorization.run_id}-{position.position:04d}-{uuid.uuid4().hex}",
            reserved_usd=format(reservation, "f"),
            dispatch_intent_at=now.astimezone(UTC).isoformat(),
            not_sent_proofs=previous.not_sent_proofs if previous is not None else (),
        )
        atomic_write(self._state_path(position.position), canonical_json_bytes(state))
        return state

    def mark_not_sent(self, position: int, *, proof: str) -> None:
        current = self.position_state(position)
        if current is None or current.status != "dispatch_intent":
            raise RuntimeError("not-sent proof lacks a matching dispatch intent")
        updated = current.model_copy(
            update={
                "status": "not_sent",
                "reserved_usd": "0",
                "not_sent_proofs": (*current.not_sent_proofs, proof),
            }
        )
        atomic_write(self._state_path(position), canonical_json_bytes(updated))

    def persist_raw(self, position: int, evidence: ProviderEvidence) -> str:
        current = self.position_state(position)
        if current is None or current.status != "dispatch_intent":
            raise RuntimeError("raw evidence overwrite refused without a dispatch intent")
        payload = canonical_json_bytes(evidence)
        atomic_write_new(self._raw_path(position), payload)
        digest = sha256_bytes(payload)
        updated = current.model_copy(update={"status": "raw_saved", "raw_sha256": digest})
        atomic_write(self._state_path(position), canonical_json_bytes(updated))
        return digest

    def recover_raw(self, expected: SchedulePosition) -> bool:
        """Repair the crash window after raw publication but before state update."""

        current = self.position_state(expected.position)
        path = self._raw_path(expected.position)
        if current is None or current.status != "dispatch_intent" or not path.exists():
            return False
        payload = path.read_bytes()
        evidence = ProviderEvidence.model_validate_json(payload)
        if (
            evidence.schedule_position != expected.position
            or evidence.candidate_id != expected.candidate_id
            or evidence.provider != expected.route
            or evidence.model != expected.model
            or evidence.adapter_id != expected.adapter_id
        ):
            raise RuntimeError("orphaned raw evidence belongs to another frozen position")
        updated = current.model_copy(
            update={"status": "raw_saved", "raw_sha256": sha256_bytes(payload)}
        )
        atomic_write(self._state_path(expected.position), canonical_json_bytes(updated))
        return True

    def load_raw(self, position: int) -> ProviderEvidence:
        state = self.position_state(position)
        if state is None or state.raw_sha256 is None:
            raise RuntimeError("position has no durable raw evidence")
        payload = self._raw_path(position).read_bytes()
        if sha256_bytes(payload) != state.raw_sha256:
            raise RuntimeError("raw evidence identity differs from position state")
        return ProviderEvidence.model_validate_json(payload)

    def complete(self, position: int, *, result: GradeResult) -> None:
        result = GradeResult.model_validate_json(canonical_json_bytes(result))
        current = self.position_state(position)
        if current is None or current.status not in {"dispatch_intent", "raw_saved"}:
            raise RuntimeError("position cannot transition to completed")
        if (
            current.status == "dispatch_intent"
            and result.outcome.kind != ActiveOutcomeKind.UNKNOWN_DISPATCH
        ):
            raise RuntimeError("intent without raw evidence can only become unknown")
        updated = PositionState.model_validate(
            {
                **current.model_dump(),
                "status": "completed",
                "outcome": result.outcome,
                "correct": result.correct,
                "grade_details": result.details,
            }
        )
        atomic_write(self._state_path(position), canonical_json_bytes(updated))

    def final_manifest(
        self, protocol: ScientificProtocol, authorization: ScopedAuthorization
    ) -> str:
        states = self.position_states()
        manifest = {
            "schema_version": "qualification-run-manifest/v1",
            "protocol_sha256": protocol.record_sha256,
            "authorization_id": authorization.authorization_id,
            "positions": [
                {
                    "position": state.position,
                    "candidate_id": state.candidate_id,
                    "status": state.status,
                    "reserved_usd": state.reserved_usd,
                    "raw_sha256": state.raw_sha256,
                    "outcome": (
                        state.outcome.model_dump(mode="json") if state.outcome is not None else None
                    ),
                    "correct": state.correct,
                    "grade_details": state.grade_details,
                }
                for state in states
            ],
        }
        digest = sha256_digest(manifest)
        payload = canonical_json_bytes({**manifest, "manifest_sha256": digest})
        path = self.root / "manifest.json"
        if path.exists():
            if path.read_bytes() != payload:
                raise RuntimeError("final manifest already exists with divergent evidence")
        else:
            atomic_write_new(path, payload)
        return digest


Dispatch = Callable[[SchedulePosition, str], ProviderEvidence]
Grade = Callable[[SchedulePosition, ProviderEvidence], GradeResult]
ProviderTransport = Callable[[SchedulePosition, str], Mapping[str, Any]]


@dataclass
class ProviderBoundaryCounters:
    local_adapter_calls: int = 0
    external_provider_calls: int = 0
    network_calls: int = 0
    credential_resolutions: int = 0
    training_calls: int = 0


class ActiveProviderAdapter:
    """One allowlisting boundary shared by local fixtures and future live transports."""

    def __init__(
        self,
        transports: Mapping[Route, ProviderTransport],
        *,
        transmission_categories: Sequence[str],
        counters: ProviderBoundaryCounters,
        external: bool,
        runtime_paths: Sequence[str] = (),
    ) -> None:
        if set(transports) != {"claude", "tinker"}:
            raise ValueError("provider adapter must bind both frozen routes")
        categories = tuple(transmission_categories)
        if not categories or len(set(categories)) != len(categories):
            raise ValueError("adapter transmission categories must be nonempty and unique")
        paths = tuple(runtime_paths)
        if external and not paths:
            raise ValueError("external provider transports require bounded runtime paths")
        self.transports = dict(transports)
        self.transmission_categories = categories
        self.counters = counters
        self.external = external
        self.runtime_paths = paths

    def __call__(self, position: SchedulePosition, call_id: str) -> ProviderEvidence:
        if self.external:
            self.counters.external_provider_calls += 1
            self.counters.network_calls += 1
        else:
            self.counters.local_adapter_calls += 1
        payload = self.transports[position.route](position, call_id)
        evidence, _ignored = extract_provider_evidence(
            payload,
            schedule_position=position.position,
            candidate_id=position.candidate_id,
            provider=position.route,
            model=position.model,
            adapter_id=position.adapter_id,
        )
        return evidence


def _validate_provider_evidence(
    position: SchedulePosition, state: PositionState, evidence: ProviderEvidence
) -> None:
    if (
        evidence.schedule_position != position.position
        or evidence.candidate_id != position.candidate_id
        or evidence.provider != position.route
        or evidence.model != position.model
        or evidence.adapter_id != position.adapter_id
    ):
        raise RuntimeError("provider evidence differs from the frozen position")
    cost = evidence.usage.get("cost_usd")
    if cost is not None and _money(str(cost), label="provider receipt") > Decimal(
        state.reserved_usd
    ):
        raise RuntimeError("provider receipt exceeds the conservative reservation")


class ActiveGate2Runner:
    def __init__(
        self,
        protocol: ScientificProtocol,
        authorization: ScopedAuthorization,
        store: ActiveRunStore,
        dispatch: Dispatch,
        grade: Grade,
        *,
        revocation: AuthorizationRevocation | None = None,
        now: Callable[[], datetime] = _utc_now,
        execution_identity: ExecutionIdentity | None = None,
        repo: Path | None = None,
        container_image_id: str | None = None,
    ):
        self.protocol = ScientificProtocol.model_validate_json(canonical_json_bytes(protocol))
        self.authorization = ScopedAuthorization.model_validate_json(
            canonical_json_bytes(authorization)
        )
        self.store = store
        self.dispatch = dispatch
        self.grade = grade
        self.revocation = (
            AuthorizationRevocation.model_validate_json(canonical_json_bytes(revocation))
            if revocation is not None
            else None
        )
        self.now = now
        self.execution_identity = (
            ExecutionIdentity.model_validate_json(canonical_json_bytes(execution_identity))
            if execution_identity is not None
            else None
        )
        self.repo = repo.resolve() if repo is not None else None
        self.container_image_id = container_image_id

    def _validate_scope(self) -> None:
        if self.authorization.protocol_sha256 != self.protocol.record_sha256:
            raise RuntimeError("authorization covers a different scientific protocol")
        routes = {position.route for position in self.protocol.schedule}
        models = {position.model for position in self.protocol.schedule}
        if not routes <= set(self.authorization.provider_routes) or not models <= set(
            self.authorization.model_routes
        ):
            raise RuntimeError("authorization route scope differs")
        if self.authorization.execution_scope == "external":
            if not isinstance(self.dispatch, ActiveProviderAdapter) or not self.dispatch.external:
                raise RuntimeError("external execution requires the bound provider adapter")
            required = set(self.protocol.required_transmission_categories)
            if required != set(self.dispatch.transmission_categories):
                raise RuntimeError("provider adapter transmission scope differs")
            if not required <= set(self.authorization.transmission_categories):
                raise RuntimeError("authorization transmission scope differs")

    def _authorize_dispatch(self, first_dispatch_at: datetime | None) -> None:
        self.revocation = self.store.load_revocation() or self.revocation
        if (
            self.revocation is not None
            and self.revocation.authorization_id == self.authorization.authorization_id
        ):
            raise RuntimeError("authorization has been revoked")
        if self.now() >= _parse_time(self.authorization.expires_at, label="authorization expiry"):
            raise RuntimeError("authorization has expired")
        if first_dispatch_at is not None and self.now() - first_dispatch_at > MAXIMUM_ELAPSED:
            raise RuntimeError("confirmatory execution window has elapsed")
        if self.authorization.execution_scope == "external":
            if self.execution_identity is None or self.repo is None:
                raise RuntimeError("external dispatch requires a bound execution identity")
            expected_paths = (*ACTIVE_RUNTIME_PATHS, *self.dispatch.runtime_paths)
            if self.execution_identity.active_runtime_paths != expected_paths or len(
                set(expected_paths)
            ) != len(expected_paths):
                raise RuntimeError("execution identity uses the wrong active runtime paths")
            if set(self.execution_identity.required_packages) != set(REQUIRED_PACKAGES):
                raise RuntimeError("execution identity uses the wrong required package set")
            verify_execution_identity(
                self.repo,
                self.execution_identity,
                container_image_id=self.container_image_id,
            )

    def run(
        self,
        *,
        preflight: Callable[[], None] | None = None,
        before_closure: Callable[[], None] | None = None,
        reservation_price: Callable[[SchedulePosition], Decimal] | None = None,
    ) -> RunReport:
        with self.store.lock():
            self._validate_scope()
            self.revocation = self.store.bind_authority(
                self.protocol,
                self.authorization,
                self.revocation,
                self.execution_identity,
            )
            initial_states = self.store.position_states()
            states_by_position = {state.position: state for state in initial_states}
            reserved_total = sum(
                (
                    Decimal(state.reserved_usd)
                    for state in initial_states
                    if state.status != "not_sent"
                ),
                Decimal(0),
            )
            intent_times = tuple(
                _parse_time(state.dispatch_intent_at, label="dispatch intent")
                for state in initial_states
                if state.status != "not_sent"
            )
            first_dispatch_at = min(intent_times) if intent_times else None
            if first_dispatch_at is not None and self.now() - first_dispatch_at > MAXIMUM_ELAPSED:
                raise RuntimeError("confirmatory execution window has elapsed")
            requires_dispatch = any(
                (state := states_by_position.get(position.position)) is None
                or state.status == "not_sent"
                for position in self.protocol.schedule
            )
            if requires_dispatch:
                self._authorize_dispatch(first_dispatch_at)
            if preflight is not None and requires_dispatch:
                preflight()
            for position in self.protocol.schedule:
                state = states_by_position.get(position.position)
                if state is not None and state.candidate_id != position.candidate_id:
                    raise RuntimeError("position state belongs to another scientific protocol")
                if state is not None and state.status == "completed":
                    continue
                if state is not None and state.status == "dispatch_intent":
                    if self.store.recover_raw(position):
                        state = self.store.position_state(position.position)
                    else:
                        result = GradeResult(
                            outcome=ActiveOutcome(
                                kind=ActiveOutcomeKind.UNKNOWN_DISPATCH,
                                code="dispatch_intent_without_durable_output",
                                owner="apparatus",
                            ),
                            correct=None,
                        )
                        self.store.complete(
                            position.position,
                            result=result,
                        )
                        raise ApparatusPauseError(position.position, result.outcome.code)
                if state is None or state.status == "not_sent":
                    self._authorize_dispatch(first_dispatch_at)
                    frozen_reservation = Decimal(position.maximum_debit_usd)
                    live_reservation = (
                        reservation_price(position)
                        if reservation_price is not None
                        else frozen_reservation
                    )
                    reservation = max(frozen_reservation, live_reservation)
                    state = self.store.reserve_intent(
                        position,
                        self.authorization,
                        now=self.now(),
                        live_reservation_usd=reservation,
                        reserved_before_usd=reserved_total,
                    )
                    reserved_total += reservation
                    if first_dispatch_at is None:
                        first_dispatch_at = _parse_time(
                            state.dispatch_intent_at, label="dispatch intent"
                        )
                    try:
                        evidence = self.dispatch(position, state.call_id)
                    except DispatchNotSentError as exc:
                        proof = exc.proof
                        if (
                            proof.schedule_position != position.position
                            or proof.call_id != state.call_id
                            or proof.provider != position.route
                        ):
                            raise RuntimeError(
                                "provider no-send proof differs from dispatch intent"
                            )
                        self.store.mark_not_sent(
                            position.position,
                            proof=canonical_json_bytes(proof).decode("utf-8"),
                        )
                        reserved_total -= reservation
                        raise
                    self.store.persist_raw(position.position, evidence)
                evidence = self.store.load_raw(position.position)
                state = self.store.position_state(position.position)
                if state is None:
                    raise RuntimeError("position state disappeared after raw persistence")
                _validate_provider_evidence(position, state, evidence)
                result = self.grade(position, evidence)
                self.store.complete(position.position, result=result)
                if result.outcome.kind == ActiveOutcomeKind.UNKNOWN_DISPATCH:
                    raise ApparatusPauseError(position.position, result.outcome.code)
            if before_closure is not None:
                before_closure()
            states = self.store.position_states()
            if len(states) != self.protocol.fixed_denominator or any(
                state.status != "completed" for state in states
            ):
                raise RuntimeError("run cannot close before the fixed schedule is complete")
            states_by_position = {state.position: state for state in states}
            for position in self.protocol.schedule:
                state = states_by_position[position.position]
                if state.raw_sha256 is None:
                    continue
                replayed = self.grade(position, self.store.load_raw(position.position))
                if (
                    state.outcome != replayed.outcome
                    or state.correct != replayed.correct
                    or state.grade_details != replayed.details
                ):
                    raise RuntimeError("cached result differs from raw replay")
            if self.store.reserved_usd() > self.authorization.new_run_cap_usd:
                raise RuntimeError("durable reservations exceed the authorized cap")
            manifest = self.store.final_manifest(self.protocol, self.authorization)
            unknown = tuple(
                state.position
                for state in states
                if state.outcome is not None
                and state.outcome.kind == ActiveOutcomeKind.UNKNOWN_DISPATCH
            )
            return RunReport(
                total_positions=self.protocol.fixed_denominator,
                completed_positions=len(states),
                correct_positions=sum(state.correct is True for state in states),
                unknown_positions=unknown,
                reserved_usd=format(self.store.reserved_usd(), "f"),
                final_manifest_sha256=manifest,
            )


class LocalReadinessReport(AuthorityModel):
    schema_version: Literal["u8b-gate2-local-readiness/v1"] = "u8b-gate2-local-readiness/v1"
    total_positions: Literal[162] = 162
    implementation_commit: str = Field(pattern=r"^[0-9a-f]{40}$")
    protocol_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    schedule_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    route_counts: dict[str, int]
    completed_positions: Literal[162] = 162
    unknown_positions: tuple[int, ...]
    duplicate_dispatches: int
    correct_positions: int
    outcome_counts: dict[str, int]
    replay_result_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    local_adapter_calls: int
    external_provider_calls: int
    network_calls: int
    credential_resolutions: int
    training_calls: int
    final_manifest_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _provider_free_and_expected(self) -> LocalReadinessReport:
        if (
            self.correct_positions != 161
            or self.outcome_counts != {"success": 161, "unknown_dispatch": 1}
            or self.local_adapter_calls != 162
        ):
            raise ValueError("local readiness outcomes differ from the gold-backed schedule")
        if any(
            (
                self.external_provider_calls,
                self.network_calls,
                self.credential_resolutions,
                self.training_calls,
            )
        ):
            raise ValueError("local readiness contacted an external boundary")
        return self


def _active_schedule(repo: Path) -> tuple[ScientificProtocol, tuple[Any, ...]]:
    from lab.qualification.u8b_gate2_v2_production import _primary_episode_plans
    from lab.qualification.u8b_gate2_v2_selection import build_gate2_v2_selection
    from lab.qualification.u8b_gate2_v3_execution import build_exact_provider_policy

    selection = build_gate2_v2_selection(repo)
    plans = _primary_episode_plans(selection.primary_candidates)
    schedule = tuple(
        SchedulePosition(
            position=plan.schedule_position,
            candidate_id=plan.candidate_id,
            route=plan.family,
            model="claude-sonnet-4-6" if plan.family == "claude" else "Qwen/Qwen3.5-4B",
            adapter_id=None if plan.family == "claude" else "r4sft0-ep2",
            maximum_debit_usd=plan.maximum_debit_usd,
        )
        for plan in plans
    )
    tool_snapshot = repo / "lab/qualification/specs/u8b_gate2_tool_snapshot.zip"
    grader_paths = (
        "lab/graders.py",
        "lab/solvers.py",
        "lab/grounding.py",
        "lab/qualification/replay.py",
    )
    analysis_paths = (
        "lab/experiments/lift_analysis.py",
        "lab/qualification/reporting.py",
        "lab/qualification/claim_reporting.py",
    )
    protocol = ScientificProtocol.create(
        schedule=schedule,
        candidate_set_sha256=selection.primary_sha256,
        provider_policy_sha256=sha256_digest(build_exact_provider_policy()),
        tool_surface_sha256=sha256_bytes(tool_snapshot.read_bytes()),
        grader_sha256=sha256_digest(
            {
                "candidate_graders": tuple(
                    (candidate.template_id, candidate.grader)
                    for candidate in selection.primary_candidates
                ),
                "source_sha256": semantic_source_digest(repo, grader_paths),
            }
        ),
        analysis_sha256=sha256_digest(
            {
                "unit": "schedule_position",
                "denominator": 162,
                "missing": "incorrect_intention_to_treat",
                "claim": "complete_fixed_schedule_typed_outcomes",
                "source_sha256": semantic_source_digest(repo, analysis_paths),
            }
        ),
        exposure_sha256=selection.primary_sha256,
        required_transmission_categories=ACTIVE_TRANSMISSION_CATEGORIES,
    )
    return protocol, selection.primary_candidates


def _bounded_implementation_commit(repo: Path) -> str:
    return subprocess.check_output(
        [
            "git",
            "-C",
            str(repo),
            "log",
            "-1",
            "--format=%H",
            "--",
            *ACTIVE_RUNTIME_PATHS,
        ],
        text=True,
    ).strip()


def build_execution_identity(
    repo: Path,
    *,
    container_image_id: str | None = None,
    extra_runtime_paths: Sequence[str] = (),
) -> ExecutionIdentity:
    repo = repo.resolve()
    commit = subprocess.check_output(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], text=True
    ).strip()
    lockfile = repo / "uv.lock"
    return ExecutionIdentity(
        implementation_commit=commit,
        active_runtime_paths=(*ACTIVE_RUNTIME_PATHS, *extra_runtime_paths),
        python_version=platform.python_version(),
        required_packages={name: metadata.version(name) for name in REQUIRED_PACKAGES},
        lockfile_sha256=sha256_bytes(lockfile.read_bytes()) if lockfile.exists() else None,
        container_image_id=container_image_id,
    )


def build_local_readiness_schedule(
    run_root: Path,
    *,
    repo: Path | None = None,
) -> LocalReadinessReport:
    """Exercise all recovery boundaries using deterministic local adapters only."""

    repo = (repo or Path.cwd()).resolve()
    protocol, candidates = _active_schedule(repo)
    cap = sum((Decimal(item.maximum_debit_usd) for item in protocol.schedule), Decimal(0))
    authorization = ScopedAuthorization.create(
        run_id="u8b-gate2-local-readiness",
        protocol_sha256=protocol.record_sha256,
        provider_routes=("claude", "tinker"),
        model_routes=("claude-sonnet-4-6", "Qwen/Qwen3.5-4B"),
        transmission_categories=("local_fixtures_only",),
        spend_cap_usd=format(cap, "f"),
        cap_basis="incremental_new_run",
        expires_at="2099-01-01T00:00:00+00:00",
        execution_scope="local_simulation",
    )
    store = ActiveRunStore(run_root)
    dispatch_counts: Counter[int] = Counter()
    boundary_counters = ProviderBoundaryCounters()
    fail_intent_once = True
    fail_grade_once = True

    def fixture_transport(position: SchedulePosition, _call_id: str) -> Mapping[str, Any]:
        nonlocal fail_intent_once
        dispatch_counts[position.position] += 1
        if position.position == 80 and fail_intent_once:
            fail_intent_once = False
            raise DispatchUncertainError("injected post-intent interruption")
        answer = candidates[position.position].gold
        return {
            "answer": answer,
            "messages": ({"role": "assistant", "content": json.dumps(answer)},),
            "tool_calls": (),
            "tool_observations": (),
            "usage": {"input_tokens": 1, "output_tokens": 1, "cost_usd": "0"},
            "stop_reason": "local_fixture",
            "started_at": "2026-07-22T00:00:00+00:00",
            "completed_at": "2026-07-22T00:00:01+00:00",
            "headers": {"authorization": "excluded-by-allowlist"},
        }

    dispatch = ActiveProviderAdapter(
        {"claude": fixture_transport, "tinker": fixture_transport},
        transmission_categories=ACTIVE_TRANSMISSION_CATEGORIES,
        counters=boundary_counters,
        external=False,
    )

    class InjectedPostOutputError(RuntimeError):
        pass

    def grade(position: SchedulePosition, evidence: ProviderEvidence) -> GradeResult:
        nonlocal fail_grade_once
        if position.position == 120 and fail_grade_once:
            fail_grade_once = False
            raise InjectedPostOutputError("injected post-output interruption")
        from lab.graders import grade as frozen_grade

        candidate = candidates[position.position]
        answer = json.loads(evidence.messages[-1].content)
        verdict = frozen_grade(
            candidate.grader, candidate.gold, answer, is_refusal=candidate.is_refusal
        )
        return GradeResult(
            outcome=ActiveOutcome(
                kind=(
                    ActiveOutcomeKind.SUCCESS if verdict.passed else ActiveOutcomeKind.MODEL_FAILURE
                ),
                code="correct" if verdict.passed else "wrong_answer",
                owner="model",
            ),
            correct=verdict.passed,
        )

    runner = ActiveGate2Runner(protocol, authorization, store, dispatch, grade)
    for _ in range(2):
        try:
            runner.run(preflight=lambda: (_ for _ in ()).throw(RuntimeError("preflight")))
        except RuntimeError as exc:
            if str(exc) != "preflight":
                raise
    if store.position_states():
        raise RuntimeError("local preflight consumed execution state")
    try:
        runner.run()
    except DispatchUncertainError as exc:
        if str(exc) != "injected post-intent interruption":
            raise
    try:
        runner.run()
    except ApparatusPauseError as exc:
        if exc.position != 80 or exc.code != "dispatch_intent_without_durable_output":
            raise
    try:
        runner.run()
    except InjectedPostOutputError as exc:
        if str(exc) != "injected post-output interruption":
            raise
    closure_failed = False

    def fail_closure_once() -> None:
        nonlocal closure_failed
        if not closure_failed:
            closure_failed = True
            raise RuntimeError("injected closure interruption")

    try:
        runner.run(before_closure=fail_closure_once)
    except RuntimeError as exc:
        if str(exc) != "injected closure interruption":
            raise
    report = runner.run()
    duplicates = sum(max(0, count - 1) for count in dispatch_counts.values())
    route_counts = Counter(position.route for position in protocol.schedule)
    states = store.position_states()
    outcome_counts = Counter(
        state.outcome.kind.value for state in states if state.outcome is not None
    )
    replay_result_sha256 = sha256_digest(
        tuple(
            {
                "position": state.position,
                "raw_sha256": state.raw_sha256,
                "outcome": (
                    state.outcome.model_dump(mode="json") if state.outcome is not None else None
                ),
                "correct": state.correct,
            }
            for state in states
        )
    )
    return LocalReadinessReport(
        implementation_commit=_bounded_implementation_commit(repo),
        protocol_sha256=protocol.record_sha256,
        schedule_sha256=sha256_digest(protocol.schedule),
        route_counts=dict(route_counts),
        unknown_positions=report.unknown_positions,
        duplicate_dispatches=duplicates,
        correct_positions=report.correct_positions,
        outcome_counts=dict(outcome_counts),
        replay_result_sha256=replay_result_sha256,
        local_adapter_calls=boundary_counters.local_adapter_calls,
        external_provider_calls=boundary_counters.external_provider_calls,
        network_calls=boundary_counters.network_calls,
        credential_resolutions=boundary_counters.credential_resolutions,
        training_calls=boundary_counters.training_calls,
        final_manifest_sha256=report.final_manifest_sha256,
    )


def materialize_scientific_protocol(repo: Path, path: Path) -> ScientificProtocol:
    """Publish the semantic protocol once; this creates no execution authorization."""

    protocol, _ = _active_schedule(repo.resolve())
    payload = canonical_json_bytes(protocol)
    if path.exists():
        current = ScientificProtocol.model_validate_json(path.read_bytes())
        if current != protocol:
            raise RuntimeError("active scientific protocol already differs")
    else:
        atomic_write_new(path, payload)
    return protocol


def materialize_local_readiness_report(repo: Path, path: Path) -> LocalReadinessReport:
    """Run the provider-free simulation and publish its diagnostic report."""

    with tempfile.TemporaryDirectory(prefix="u8b-gate2-readiness-") as raw_root:
        report = build_local_readiness_schedule(Path(raw_root), repo=repo.resolve())
    payload = canonical_json_bytes(report)
    if path.exists() and path.read_bytes() != payload:
        raise RuntimeError("local readiness report already differs")
    if not path.exists():
        atomic_write_new(path, payload)
    return report


__all__ = [
    "ACTIVE_RUNTIME_PATHS",
    "ACTIVE_TRANSMISSION_CATEGORIES",
    "ActiveProviderAdapter",
    "ActiveGate2Runner",
    "ActiveOutcome",
    "ActiveOutcomeKind",
    "ApparatusPauseError",
    "ActiveRunStore",
    "AuthorizationRevocation",
    "DispatchUncertainError",
    "DispatchNotSentError",
    "ExecutionIdentity",
    "EvidenceMessage",
    "EvidenceToolCall",
    "EvidenceToolObservation",
    "GradeResult",
    "LocalReadinessReport",
    "ProviderBoundaryCounters",
    "ProviderEvidence",
    "ProviderNoSendProof",
    "RunLockedError",
    "RunReport",
    "SchedulePosition",
    "ScopedAuthorization",
    "ScientificProtocol",
    "build_execution_identity",
    "build_local_readiness_schedule",
    "extract_provider_evidence",
    "materialize_local_readiness_report",
    "materialize_scientific_protocol",
    "semantic_artifact_digest",
    "semantic_source_digest",
    "verify_execution_identity",
]
