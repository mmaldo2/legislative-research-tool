"""Local-only runtime and replay authority for the Gate 2 V2 protocol.

This module deliberately knows nothing about provider clients or credentials. A caller
must inject an episode driver, after all preflight guards have succeeded.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator

from lab.qualification.models import AuthorityModel, EpisodeOutcome, OutcomeKind

_ZERO_SHA256 = "0" * 64
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SECRET_KEY_RE = re.compile(
    r"(?:authorization|api[_-]?key|credential|secret|access[_-]?token|refresh[_-]?token)",
    re.IGNORECASE,
)
_SECRET_VALUE_RE = re.compile(
    r"(?:\bBearer\s+\S+|\bsk-(?:ant-)?[A-Za-z0-9_-]{8,}|"
    r"\b(?:api[_-]?key|access[_-]?token|refresh[_-]?token|secret)\s*[=:]\s*\S+)",
    re.IGNORECASE,
)
_APPARATUS_OUTCOMES = {
    OutcomeKind.TOOL_FAILURE,
    OutcomeKind.EVALUATOR_VALIDATOR_FAILURE,
    OutcomeKind.APPARATUS_FAILURE,
}


def _canonical_bytes(value: object) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _decimal(value: str | Decimal, *, label: str) -> Decimal:
    try:
        parsed = Decimal(value)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{label} must be a decimal amount") from exc
    if not parsed.is_finite() or parsed < 0:
        raise ValueError(f"{label} must be finite and non-negative")
    return parsed


def _same_exact_value(value: object, expected: object) -> bool:
    return type(value) is type(expected) and value == expected


def _contains_secret_with_exact_exceptions(
    value: object,
    *,
    exact_exceptions: Mapping[tuple[str, ...], object],
    path: tuple[str, ...] = (),
) -> bool:
    """Scan recursively while permitting only explicitly located, exact audit values."""

    if isinstance(value, Mapping):
        for item_key, item in value.items():
            item_path = (*path, str(item_key))
            if _SECRET_KEY_RE.search(str(item_key)):
                if item_path not in exact_exceptions or not _same_exact_value(
                    item, exact_exceptions[item_path]
                ):
                    return True
                continue
            if _contains_secret_with_exact_exceptions(
                item,
                exact_exceptions=exact_exceptions,
                path=item_path,
            ):
                return True
        return False
    if isinstance(value, (list, tuple)):
        return any(
            _contains_secret_with_exact_exceptions(
                item,
                exact_exceptions=exact_exceptions,
                path=(*path, str(index)),
            )
            for index, item in enumerate(value)
        )
    return isinstance(value, str) and bool(_SECRET_VALUE_RE.search(value))


def _contains_secret(value: object, *, key: str | None = None) -> bool:
    """Strict generic scanner used by the journal and every untyped payload."""

    if key is not None:
        return bool(_SECRET_KEY_RE.search(key)) or _contains_secret_with_exact_exceptions(
            value,
            exact_exceptions={},
            path=(key,),
        )
    return _contains_secret_with_exact_exceptions(value, exact_exceptions={})


def _safe_exception(exc: Exception, limit: int = 300) -> str:
    message = _SECRET_VALUE_RE.sub("<redacted>", str(exc))
    if len(message) > limit:
        message = message[:limit] + "…(truncated)"
    return f"<agent error: {type(exc).__name__}: {message}>"


class Gate2V2JournalRecord(AuthorityModel):
    schema_version: str = "u8b-gate2-v2-journal-record/v1"
    sequence: int = Field(ge=0)
    event_type: str = Field(min_length=1)
    local_timestamp: str = Field(min_length=1)
    payload: dict[str, Any]
    previous_record_sha256: str
    record_sha256: str

    @field_validator("previous_record_sha256", "record_sha256")
    @classmethod
    def _valid_hash(cls, value: str) -> str:
        if not _SHA256_RE.fullmatch(value):
            raise ValueError("journal hashes must be full lowercase SHA-256")
        return value

    @model_validator(mode="after")
    def _valid_digest(self) -> Gate2V2JournalRecord:
        unsigned = self.model_dump(mode="json", exclude={"record_sha256"})
        expected = hashlib.sha256(_canonical_bytes(unsigned)).hexdigest()
        if self.record_sha256 != expected:
            raise ValueError("journal record digest mismatch")
        return self


class EpisodePlan(AuthorityModel):
    schema_version: str = "u8b-gate2-v2-episode-plan/v1"
    schedule_position: int = Field(ge=0)
    candidate_id: str
    family: str = Field(min_length=1)
    maximum_debit_usd: str

    @field_validator("candidate_id")
    @classmethod
    def _candidate_hash(cls, value: str) -> str:
        if not _SHA256_RE.fullmatch(value):
            raise ValueError("candidate_id must be a full lowercase SHA-256")
        return value

    @field_validator("maximum_debit_usd")
    @classmethod
    def _maximum_is_valid(cls, value: str) -> str:
        _decimal(value, label="maximum_debit_usd")
        if Decimal(value) == 0:
            raise ValueError("maximum_debit_usd must be positive")
        return value


class EpisodeExecution(AuthorityModel):
    schema_version: str = "u8b-gate2-v2-episode-execution/v1"
    outcome: EpisodeOutcome
    raw_episode_sha256: str
    provider_billed_cash_usd: str | None
    diagnostic_usage_usd: str | None
    conservative_debit_usd: str
    corpus_admissible: bool
    receipt: dict[str, Any]

    @field_validator("raw_episode_sha256")
    @classmethod
    def _raw_hash(cls, value: str) -> str:
        if not _SHA256_RE.fullmatch(value):
            raise ValueError("raw_episode_sha256 must be a full lowercase SHA-256")
        return value

    @field_validator("provider_billed_cash_usd", "diagnostic_usage_usd", "conservative_debit_usd")
    @classmethod
    def _money_is_valid(cls, value: str | None, info: Any) -> str | None:
        if value is not None:
            _decimal(value, label=info.field_name)
        return value

    @model_validator(mode="after")
    def _apparatus_rows_are_not_admissible(self) -> EpisodeExecution:
        if self.outcome.kind in _APPARATUS_OUTCOMES and self.corpus_admissible:
            raise ValueError("apparatus outcomes cannot be corpus-admissible")
        return self


class RunSummary(AuthorityModel):
    schema_version: str = "u8b-gate2-v2-run-summary/v1"
    status: Literal[
        "COMPLETE/PRIMARY",
        "COMPLETE/SMOKE",
        "COMPLETE/CORPUS",
        "COMPLETE/CORPUS_SHORTFALL",
        "TERMINAL/APPARATUS_FAILURE",
    ]
    outcome_counts: dict[str, int]
    attempted_positions: tuple[int, ...]
    unused_positions: tuple[int, ...]
    admitted_rows: int = Field(ge=0)


@dataclass(frozen=True)
class RuntimeReplay:
    provider_billed_cash_usd: Decimal
    billed_cash_unavailable_episodes: int
    conservative_experiment_debit_usd: Decimal
    diagnostic_token_priced_usage_usd: Decimal
    unknown_usage_episodes: int


@dataclass(frozen=True)
class PersistedProviderEvidence:
    """Known accounting whose sanitized raw capture is already durable."""

    provider_billed_cash_usd: str | None
    diagnostic_usage_usd: str | None
    conservative_debit_usd: str
    receipt: dict[str, Any]


class PostProviderApparatusError(RuntimeError):
    """A downstream failure after provider output and accounting were persisted."""

    def __init__(self, evidence: PersistedProviderEvidence, cause: Exception) -> None:
        super().__init__(str(cause))
        self.evidence = evidence
        self.cause = cause


class Gate2V2Journal:
    """Canonical, hash-chained, append-only JSONL journal."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.records = self._load()

    def _load(self) -> list[Gate2V2JournalRecord]:
        if not self.path.exists():
            return []
        raw = self.path.read_bytes()
        if not raw:
            return []
        if not raw.endswith(b"\n"):
            raise ValueError("torn journal: final record lacks newline")

        records: list[Gate2V2JournalRecord] = []
        previous = _ZERO_SHA256
        for sequence, line in enumerate(raw.splitlines()):
            try:
                decoded = json.loads(line)
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError("invalid journal JSON") from exc
            record = Gate2V2JournalRecord.model_validate(decoded)
            if record.sequence != sequence:
                raise ValueError("journal sequence mismatch")
            if record.previous_record_sha256 != previous:
                raise ValueError("journal chain mismatch")
            if _canonical_bytes(record.model_dump(mode="json")) != line:
                raise ValueError("journal record is not canonical JSON")
            records.append(record)
            previous = record.record_sha256
        return records

    def append(self, event_type: str, payload: Mapping[str, Any]) -> Gate2V2JournalRecord:
        payload_dict = dict(payload)
        if _contains_secret(payload_dict):
            raise ValueError("journal payload contains a secret-bearing field or value")

        unsigned = {
            "schema_version": "u8b-gate2-v2-journal-record/v1",
            "sequence": len(self.records),
            "event_type": event_type,
            "local_timestamp": _utc_now(),
            "payload": payload_dict,
            "previous_record_sha256": (
                self.records[-1].record_sha256 if self.records else _ZERO_SHA256
            ),
        }
        record = Gate2V2JournalRecord.model_validate(
            {
                **unsigned,
                "record_sha256": hashlib.sha256(_canonical_bytes(unsigned)).hexdigest(),
            }
        )
        encoded = _canonical_bytes(record.model_dump(mode="json")) + b"\n"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("ab") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        self.records.append(record)
        return record


EpisodeDriver = Callable[[EpisodePlan], EpisodeExecution]


class Gate2V2Runner:
    """One-shot deterministic dispatcher with fail-closed accounting."""

    def __init__(
        self,
        *,
        journal: Gate2V2Journal,
        hard_cap_usd: Decimal,
        retained_liability_usd: Decimal = Decimal("0"),
    ) -> None:
        self.journal = journal
        self.hard_cap_usd = _decimal(hard_cap_usd, label="hard_cap_usd")
        self.retained_liability_usd = _decimal(
            retained_liability_usd, label="retained_liability_usd"
        )

    def run_primary(self, plans: Sequence[EpisodePlan], driver: EpisodeDriver) -> RunSummary:
        return self._run(plans, driver, mode="primary", initial_admitted=0, target_admitted=0)

    def run_smoke(self, plans: Sequence[EpisodePlan], driver: EpisodeDriver) -> RunSummary:
        return self._run(plans, driver, mode="smoke", initial_admitted=0, target_admitted=0)

    def run_reserve(
        self,
        plans: Sequence[EpisodePlan],
        driver: EpisodeDriver,
        *,
        initial_admitted_rows: int,
        target_admitted_rows: int,
    ) -> RunSummary:
        if initial_admitted_rows < 0 or target_admitted_rows < 0:
            raise ValueError("admission counts must be non-negative")
        return self._run(
            plans,
            driver,
            mode="reserve",
            initial_admitted=initial_admitted_rows,
            target_admitted=target_admitted_rows,
        )

    def _run(
        self,
        plans: Sequence[EpisodePlan],
        driver: EpisodeDriver,
        *,
        mode: Literal["primary", "reserve", "smoke"],
        initial_admitted: int,
        target_admitted: int,
    ) -> RunSummary:
        if self.journal.records:
            raise RuntimeError("Gate 2 V2 journals are one-shot and cannot resume")
        self._validate_plan_set(plans)

        self.journal.append(
            "run_started",
            {
                "mode": mode,
                "hard_cap_usd": str(self.hard_cap_usd),
                "retained_liability_usd": str(self.retained_liability_usd),
                "planned_positions": [plan.schedule_position for plan in plans],
                "initial_admitted_rows": initial_admitted,
                "target_admitted_rows": target_admitted,
            },
        )
        outcomes: Counter[str] = Counter()
        attempted: list[int] = []
        admitted = initial_admitted

        for index, plan in enumerate(plans):
            if mode == "reserve" and admitted >= target_admitted:
                return self._finish(
                    status="COMPLETE/CORPUS",
                    outcomes=outcomes,
                    attempted=attempted,
                    unused=plans[index:],
                    admitted=admitted,
                )

            attempted.append(plan.schedule_position)
            call_id = f"gate2-v2-{mode}-{plan.schedule_position:04d}"
            self.journal.append(
                "spend_reserved",
                {
                    "call_id": call_id,
                    "schedule_position": plan.schedule_position,
                    "maximum_debit_usd": plan.maximum_debit_usd,
                },
            )
            self.journal.append(
                "provider_dispatched",
                {
                    "call_id": call_id,
                    "schedule_position": plan.schedule_position,
                    "candidate_id": plan.candidate_id,
                    "family": plan.family,
                },
            )

            receipt_persisted = False
            try:
                execution = driver(plan)
                if not isinstance(execution, EpisodeExecution):
                    raise TypeError("episode driver returned an invalid execution record")
                self._record_receipt(plan, call_id, execution)
                receipt_persisted = True
                self.journal.append(
                    "episode_result",
                    {
                        "call_id": call_id,
                        "schedule_position": plan.schedule_position,
                        "outcome": execution.outcome.model_dump(mode="json"),
                        "raw_episode_sha256": execution.raw_episode_sha256,
                        "corpus_admissible": execution.corpus_admissible,
                    },
                )
            except PostProviderApparatusError as exc:
                reason = _safe_exception(exc.cause)
                try:
                    self._record_receipt(plan, call_id, exc.evidence)
                except Exception as receipt_exc:
                    self._record_unknown(plan, call_id, _safe_exception(receipt_exc))
                else:
                    self.journal.append(
                        "incident",
                        {
                            "call_id": call_id,
                            "schedule_position": plan.schedule_position,
                            "reason": reason,
                        },
                    )
                return self._terminal(outcomes, attempted, plans[index + 1 :], admitted)
            except Exception as exc:  # every post-dispatch failure is terminal and accounted
                reason = _safe_exception(exc)
                if receipt_persisted:
                    self.journal.append(
                        "incident",
                        {
                            "call_id": call_id,
                            "schedule_position": plan.schedule_position,
                            "reason": reason,
                        },
                    )
                else:
                    self._record_unknown(plan, call_id, reason)
                return self._terminal(outcomes, attempted, plans[index + 1 :], admitted)

            outcomes[execution.outcome.code] += 1
            admitted += int(execution.corpus_admissible)

            if execution.outcome.kind in _APPARATUS_OUTCOMES:
                self.journal.append(
                    "incident",
                    {
                        "call_id": call_id,
                        "schedule_position": plan.schedule_position,
                        "reason": f"apparatus outcome: {execution.outcome.kind.value}",
                    },
                )
                return self._summary(
                    "TERMINAL/APPARATUS_FAILURE",
                    outcomes,
                    attempted,
                    plans[index + 1 :],
                    admitted,
                )

        status = (
            "COMPLETE/PRIMARY"
            if mode == "primary"
            else "COMPLETE/SMOKE"
            if mode == "smoke"
            else ("COMPLETE/CORPUS" if admitted >= target_admitted else "COMPLETE/CORPUS_SHORTFALL")
        )
        return self._finish(
            status=status,
            outcomes=outcomes,
            attempted=attempted,
            unused=(),
            admitted=admitted,
        )

    def _validate_plan_set(self, plans: Sequence[EpisodePlan]) -> None:
        positions = [plan.schedule_position for plan in plans]
        if len(positions) != len(set(positions)):
            raise ValueError("schedule positions must be unique")
        prospective = self.retained_liability_usd + sum(
            (Decimal(plan.maximum_debit_usd) for plan in plans), start=Decimal("0")
        )
        if prospective > self.hard_cap_usd:
            raise ValueError("planned maximum debit exceeds the hard cap")

    def _record_receipt(
        self,
        plan: EpisodePlan,
        call_id: str,
        evidence: EpisodeExecution | PersistedProviderEvidence,
    ) -> None:
        maximum = Decimal(plan.maximum_debit_usd)
        debit = Decimal(evidence.conservative_debit_usd)
        if debit > maximum:
            raise ValueError("reported debit exceeded reservation")
        if evidence.diagnostic_usage_usd is None:
            raise ValueError("unknown usage after provider dispatch")
        if evidence.provider_billed_cash_usd is None and debit != maximum:
            raise ValueError("cash-unavailable receipt did not retain maximum")
        self.journal.append(
            "provider_receipt",
            {
                "call_id": call_id,
                "schedule_position": plan.schedule_position,
                "provider_billed_cash_usd": evidence.provider_billed_cash_usd,
                "diagnostic_usage_usd": evidence.diagnostic_usage_usd,
                "conservative_debit_usd": evidence.conservative_debit_usd,
                "receipt": evidence.receipt,
            },
        )

    def _record_unknown(self, plan: EpisodePlan, call_id: str, reason: str) -> None:
        self.journal.append(
            "provider_unknown",
            {
                "call_id": call_id,
                "schedule_position": plan.schedule_position,
                "conservative_debit_usd": plan.maximum_debit_usd,
                "reason": reason,
            },
        )
        self.journal.append(
            "incident",
            {
                "call_id": call_id,
                "schedule_position": plan.schedule_position,
                "reason": reason,
            },
        )

    def _terminal(
        self,
        outcomes: Counter[str],
        attempted: list[int],
        unused: Sequence[EpisodePlan],
        admitted: int,
    ) -> RunSummary:
        return self._summary("TERMINAL/APPARATUS_FAILURE", outcomes, attempted, unused, admitted)

    def _finish(
        self,
        *,
        status: Literal[
            "COMPLETE/PRIMARY",
            "COMPLETE/SMOKE",
            "COMPLETE/CORPUS",
            "COMPLETE/CORPUS_SHORTFALL",
        ],
        outcomes: Counter[str],
        attempted: list[int],
        unused: Sequence[EpisodePlan],
        admitted: int,
    ) -> RunSummary:
        self.journal.append(
            "run_completed",
            {
                "status": status,
                "attempted_positions": attempted,
                "unused_positions": [plan.schedule_position for plan in unused],
                "admitted_rows": admitted,
            },
        )
        return self._summary(status, outcomes, attempted, unused, admitted)

    @staticmethod
    def _summary(
        status: Literal[
            "COMPLETE/PRIMARY",
            "COMPLETE/SMOKE",
            "COMPLETE/CORPUS",
            "COMPLETE/CORPUS_SHORTFALL",
            "TERMINAL/APPARATUS_FAILURE",
        ],
        outcomes: Counter[str],
        attempted: Iterable[int],
        unused: Sequence[EpisodePlan],
        admitted: int,
    ) -> RunSummary:
        return RunSummary(
            status=status,
            outcome_counts=dict(outcomes),
            attempted_positions=tuple(attempted),
            unused_positions=tuple(plan.schedule_position for plan in unused),
            admitted_rows=admitted,
        )


def replay_runtime(path: str | Path, *, hard_cap_usd: Decimal) -> RuntimeReplay:
    """Recompute all three ledgers from a verified journal."""

    cap = _decimal(hard_cap_usd, label="hard_cap_usd")
    journal = Gate2V2Journal(path)
    cash = Decimal("0")
    cash_unavailable = 0
    conservative = Decimal("0")
    diagnostic = Decimal("0")
    unknown = 0

    if journal.records and journal.records[0].event_type == "run_started":
        conservative += _decimal(
            journal.records[0].payload.get("retained_liability_usd", "0"),
            label="retained_liability_usd",
        )

    for record in journal.records:
        if record.event_type == "provider_receipt":
            billed = record.payload["provider_billed_cash_usd"]
            if billed is None:
                cash_unavailable += 1
            else:
                cash += _decimal(billed, label="provider_billed_cash_usd")
            conservative += _decimal(
                record.payload["conservative_debit_usd"],
                label="conservative_debit_usd",
            )
            diagnostic += _decimal(
                record.payload["diagnostic_usage_usd"], label="diagnostic_usage_usd"
            )
        elif record.event_type == "provider_unknown":
            conservative += _decimal(
                record.payload["conservative_debit_usd"],
                label="conservative_debit_usd",
            )
            unknown += 1

        if conservative > cap:
            raise ValueError("journal exceeds the conservative hard cap")

    return RuntimeReplay(
        provider_billed_cash_usd=cash,
        billed_cash_unavailable_episodes=cash_unavailable,
        conservative_experiment_debit_usd=conservative,
        diagnostic_token_priced_usage_usd=diagnostic,
        unknown_usage_episodes=unknown,
    )
