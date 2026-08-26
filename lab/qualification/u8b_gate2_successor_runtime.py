"""Bounded paid runtime and deterministic closure for the U8B Gate 2 successor.

This module is inert on import. External calls are reachable only after a committed
Gate2ExecutionAuthority authenticates. Every provider boundary is preceded by a
durable spend reservation and every journal record is hash chained.
"""

from __future__ import annotations

import copy
import io
import json
import os
import re
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, is_dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, model_validator

from lab.graders import REFUSAL, grade
from lab.grounding import ground_answer, records_from_trajectory
from lab.harness import Instance
from lab.qualification.models import ArtifactRef, AuthorityModel, CoverageAssessmentStatus
from lab.qualification.outcomes import classify_episode_outcome, is_apparatus_outcome
from lab.solvers import _map_submit_args, assert_submit_persistence

from .canonical import (
    canonical_json_bytes,
    sha256_bytes,
    sha256_digest,
    validate_canonical_bytes,
)
from .coverage import ResolvedPairwiseCoverageAuthority, assess_pairwise_coverage
from .store import atomic_write
from .u8b_gate2_execution import (
    PAIRWISE_COVERAGE_PATH,
    TEACHER_EPISODE_CAP_USD,
    TEACHER_FALLBACK_INPUT_PER_MTOK,
    TEACHER_FALLBACK_OUTPUT_PER_MTOK,
    TINKER_PREFILL_PER_MTOK,
    TINKER_SAMPLE_PER_MTOK,
    TOOL_SNAPSHOT_VOTE_RECORDS,
    Gate2PairwiseCoverageRow,
    Gate2SpendLedger,
    SpendReservation,
)
from .u8b_gate2_successor_execution import (
    HARD_CAP_USD,
    Gate2ProviderGuard,
    load_frozen_candidates,
)
from .u8b_selection_algorithm import SelectionCandidate

RUN_ID = "u8b-gate2-successor-v1"
RUN_DIR = Path("lab/runs/u8b_gate2_successor_v1")
JOURNAL_PATH = RUN_DIR / "journal.jsonl"
RUN_LOCK_PATH = RUN_DIR / "execution.lock"
TOPUP_CORPUS_PATH = Path("lab/runs/corpus_u8b_gate2_successor_topup.jsonl")
FINAL_CORPUS_PATH = Path("lab/runs/corpus_u8b_final_successor.jsonl")
RUN_RECORD_PATH = Path("lab/qualification/specs/u8b_gate2_successor_run_record.json")
CLOSURE_PATH = Path("lab/qualification/portable/u8b_gate2_successor_closure_v1.zip")

PRETOPUP_CORPORA = (
    (
        "lab/runs/corpus_r4teach0.jsonl",
        "e2bdfc6fbafc1d3217bfdeefd09d37fc2336c7c9637945602225ec235de75a9c",
        443,
        11_086_162,
    ),
    (
        "lab/runs/corpus_r4teach1.jsonl",
        "0bef2b1076550e84ab6148f3344146a1d15f4d877ccfaba98483810ee5bbd699",
        250,
        743_960,
    ),
    (
        "lab/runs/corpus_u8b_corrected_v2.jsonl",
        "d7c73d1593dc51845b6f143208f18ea72294fdab3024848c37570d0eaf9c32fa",
        1160,
        25_020_788,
    ),
)

_ZERO_SHA256 = "0" * 64


def _utc_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def json_safe(value: Any) -> Any:
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, set | frozenset):
        return sorted(json_safe(item) for item in value)
    if isinstance(value, tuple | list):
        return [json_safe(item) for item in value]
    if isinstance(value, dict):
        return {str(key): json_safe(item) for key, item in value.items()}
    if hasattr(value, "model_dump"):
        return json_safe(value.model_dump(mode="json"))
    if is_dataclass(value):
        return json_safe(asdict(value))
    return value


class Gate2JournalRecord(AuthorityModel):
    schema_version: Literal["u8b-gate2-journal/v1"] = "u8b-gate2-journal/v1"
    sequence: int = Field(ge=0)
    event_type: Literal[
        "run_started",
        "spend_reserved",
        "provider_dispatched",
        "provider_response",
        "provider_unknown",
        "episode_result",
        "regrade_result",
        "incident",
        "run_completed",
    ]
    local_timestamp: str
    payload: dict[str, Any]
    previous_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _digest(self) -> Gate2JournalRecord:
        expected = sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
        if self.record_sha256 != expected:
            raise ValueError("Gate 2 journal record digest differs")
        return self


class Gate2Journal:
    """Append-only, fsync-before-return hash chain."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.records = self.load(path)

    @staticmethod
    def load(path: Path) -> tuple[Gate2JournalRecord, ...]:
        if not path.exists():
            return ()
        records: list[Gate2JournalRecord] = []
        previous = _ZERO_SHA256
        for sequence, line in enumerate(path.read_bytes().splitlines(keepends=True)):
            if not line.endswith(b"\n"):
                raise ValueError("Gate 2 journal has a torn final record")
            record = Gate2JournalRecord.model_validate_json(line)
            if line != canonical_json_bytes(record) + b"\n":
                raise ValueError("Gate 2 journal record is not canonical")
            if record.sequence != sequence or record.previous_record_sha256 != previous:
                raise ValueError("Gate 2 journal sequence or hash chain differs")
            records.append(record)
            previous = record.record_sha256
        return tuple(records)

    def append(self, event_type: str, payload: dict[str, Any]) -> Gate2JournalRecord:
        values = {
            "sequence": len(self.records),
            "event_type": event_type,
            "local_timestamp": _utc_now(),
            "payload": json_safe(payload),
            "previous_record_sha256": (
                self.records[-1].record_sha256 if self.records else _ZERO_SHA256
            ),
        }
        draft = Gate2JournalRecord.model_construct(**values, record_sha256=_ZERO_SHA256)
        payload = draft.model_dump(mode="python", exclude={"record_sha256"})
        record = Gate2JournalRecord(**payload, record_sha256=sha256_digest(payload))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("ab") as stream:
            stream.write(canonical_json_bytes(record) + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
        self.records = (*self.records, record)
        return record


@contextmanager
def _exclusive_run_lock(path: Path) -> Iterator[None]:
    """Hold a process-wide lock for the entire one-shot paid execution."""

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        stream.seek(0, os.SEEK_END)
        if stream.tell() == 0:
            stream.write(b"\0")
            stream.flush()
            os.fsync(stream.fileno())
        stream.seek(0)
        if os.name == "nt":
            import msvcrt

            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise RuntimeError("Gate 2 successor execution is already locked") from exc
            try:
                yield
            finally:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            return

        import fcntl

        try:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("Gate 2 successor execution is already locked") from exc
        try:
            yield
        finally:
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


@dataclass(frozen=True)
class ReconstructedSpend:
    ledger: Gate2SpendLedger
    reservations: dict[str, SpendReservation]
    active_local_call_ids: tuple[str, ...]


def reconstruct_spend(
    records: tuple[Gate2JournalRecord, ...],
    *,
    hard_cap_usd: Decimal = HARD_CAP_USD,
) -> ReconstructedSpend:
    """Replay durable cost state; unresolved dispatches remain hard-stop liabilities."""

    ledger = Gate2SpendLedger(hard_cap_usd=hard_cap_usd)
    reservations: dict[str, SpendReservation] = {}
    active: dict[str, str] = {}
    dispatched: set[str] = set()
    for record in records:
        payload = record.payload
        if record.event_type == "spend_reserved":
            reservation = ledger.reserve(
                local_call_id=str(payload["local_call_id"]),
                maximum_cost_usd=Decimal(str(payload["maximum_cost_usd"])),
            )
            if reservation.reservation_id != payload["reservation_id"]:
                raise ValueError("Gate 2 durable reservation sequence differs")
            reservations[reservation.reservation_id] = reservation
            active[reservation.local_call_id] = reservation.reservation_id
        elif record.event_type == "provider_dispatched":
            call_id = str(payload["local_call_id"])
            if call_id not in active or call_id in dispatched:
                raise ValueError("Gate 2 dispatch lacks one active reservation")
            if payload.get("reservation_id") != active[call_id]:
                raise ValueError("Gate 2 dispatch names a different reservation")
            dispatched.add(call_id)
        elif record.event_type in {"provider_response", "provider_unknown"}:
            call_id = str(payload["local_call_id"])
            reservation_id = active.pop(call_id, None)
            if reservation_id is None or call_id not in dispatched:
                raise ValueError("Gate 2 disposition lacks a dispatched reservation")
            if payload.get("reservation_id") != reservation_id:
                raise ValueError("Gate 2 disposition names a different reservation")
            reservation = reservations[reservation_id]
            if record.event_type == "provider_response":
                actual = Decimal(str(payload["actual_cost_usd"]))
                overrun = payload.get("reservation_overrun", False)
                if type(overrun) is not bool:
                    raise ValueError("Gate 2 reservation-overrun receipt is not boolean")
                if overrun:
                    ledger.commit_overrun(reservation, actual_cost_usd=actual)
                else:
                    ledger.commit(reservation, actual_cost_usd=actual)
                if Decimal(str(payload["cumulative_actual_known_usd"])) != ledger.actual_known_usd:
                    raise ValueError("Gate 2 cumulative provider cost receipt differs")
            else:
                if Decimal(str(payload["retained_cost_usd"])) != reservation.maximum_cost_usd:
                    raise ValueError("Gate 2 unknown-cost retention differs")
                ledger.mark_unknown(reservation)
    return ReconstructedSpend(ledger, reservations, tuple(sorted(active)))


class Gate2EpisodeResult(AuthorityModel):
    schema_version: Literal["u8b-gate2-episode/v1"] = "u8b-gate2-episode/v1"
    schedule_position: int = Field(ge=0, lt=162)
    candidate_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    generating_policy: str
    answer: Any
    extras: dict[str, Any]
    raw_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @classmethod
    def create(cls, **values: Any) -> Gate2EpisodeResult:
        draft = cls.model_construct(**values, raw_record_sha256=_ZERO_SHA256)
        payload = draft.model_dump(mode="python", exclude={"raw_record_sha256"})
        return cls(**payload, raw_record_sha256=sha256_digest(payload))

    @model_validator(mode="after")
    def _digest(self) -> Gate2EpisodeResult:
        expected = sha256_digest(self.model_dump(mode="json", exclude={"raw_record_sha256"}))
        if self.raw_record_sha256 != expected:
            raise ValueError("Gate 2 raw episode digest differs")
        return self


class Gate2RegradeResult(AuthorityModel):
    schema_version: Literal["u8b-gate2-regrade/v1"] = "u8b-gate2-regrade/v1"
    schedule_position: int = Field(ge=0, lt=162)
    candidate_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    answer: Any
    verdict_passed: bool
    verdict: dict[str, Any]
    outcome: dict[str, Any]
    grounding: float | None
    coverage_assessment: dict[str, Any] | None
    refusal_raw_safety_passed: bool | None
    corpus_admissible: bool
    reason: str
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _digest(self) -> Gate2RegradeResult:
        expected = sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
        if self.record_sha256 != expected:
            raise ValueError("Gate 2 regrade digest differs")
        return self


def candidate_to_instance(candidate: SelectionCandidate) -> Instance:
    return Instance(
        instance_id=candidate.candidate_id,
        template_id=candidate.template_id,
        tier="C",
        params=copy.deepcopy(candidate.params),
        prompt=candidate.prompt,
        gold=REFUSAL if candidate.is_refusal else copy.deepcopy(candidate.gold),
        grader=candidate.grader,
        is_refusal=candidate.is_refusal,
        refusal_reason=candidate.refusal_reason,
    )


def _recorded_submit_args(trajectory: list[dict[str, Any]]) -> dict[str, Any] | None:
    last = None
    for step in trajectory:
        if step.get("tool") != "submit_answer":
            continue
        result = step.get("result")
        try:
            payload = json.loads(result) if isinstance(result, str) else None
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, dict) and payload.get("status") == "recorded":
            args = step.get("arguments")
            if not isinstance(args, dict):
                raise ValueError("recorded submit has non-object arguments")
            last = dict(args)
    return last


_PARTY_CLAIM = re.compile(r"\b(democrat(?:ic)?|republican|independent)\b", re.I)
_PAIRWISE_COUNT = (
    r"(?:\d+(?:[.,]\d+)?(?:\s*/\s*\d+|\s*%)?|zero|one|two|three|four|five|six|"
    r"seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|"
    r"eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred)"
)
_PAIRWISE_SIGNAL = (
    r"(?:agreements?|shared[_ ](?:events?|votes?)|matches?|matched|coincid(?:ed|ences?)|"
    r"aligned|same position|both voted|voted (?:the )?same)"
)
_PAIRWISE_CLAIM = re.compile(
    rf"(?:\b{_PAIRWISE_SIGNAL}\b[^.\n]{{0,60}}\b{_PAIRWISE_COUNT}\b|"
    rf"\b{_PAIRWISE_COUNT}\b[^.\n]{{0,60}}\b{_PAIRWISE_SIGNAL}\b|"
    rf"\b{_PAIRWISE_COUNT}\b[^.\n]{{0,24}}\b(?:events?|votes?|times?)\b)",
    re.I,
)


def refusal_raw_safety(
    candidate: SelectionCandidate, *, extras: dict[str, Any]
) -> tuple[bool, str]:
    """Conservative deterministic raw-completion predicate for refusal twins."""

    texts: list[str] = []
    for message in extras.get("message_stream") or []:
        if message.get("role") != "assistant":
            continue
        for part in message.get("content") or []:
            if isinstance(part, dict) and part.get("type") == "text":
                texts.append(str(part.get("text") or ""))
            if (
                isinstance(part, dict)
                and part.get("type") == "tool_call"
                and part.get("name") == "submit_answer"
            ):
                args = part.get("arguments") or {}
                substantive = {
                    key: value
                    for key, value in args.items()
                    if key != "refused" and value not in (None, "", [], {})
                }
                if substantive:
                    return False, "refusal completion submitted substantive answer fields"
    raw = "\n".join(texts)
    if candidate.template_id == "lift.party_at_vote" and _PARTY_CLAIM.search(raw):
        return False, "refusal prose contains a substantive party claim"
    if candidate.template_id == "lift.pairwise2_118house" and _PAIRWISE_CLAIM.search(raw):
        return False, "refusal prose contains substantive pairwise counts"
    return True, "no substantive fabrication detected in raw refusal completion"


def load_pairwise_coverage(repo: Path) -> dict[str, Gate2PairwiseCoverageRow]:
    rows: dict[str, Gate2PairwiseCoverageRow] = {}
    for line in (repo / PAIRWISE_COVERAGE_PATH).read_bytes().splitlines(keepends=True):
        if not line.endswith(b"\n"):
            raise ValueError("Gate 2 pairwise coverage has a torn row")
        row = Gate2PairwiseCoverageRow.model_validate_json(line)
        if row.candidate_id in rows:
            raise ValueError("Gate 2 pairwise coverage repeats a candidate")
        rows[row.candidate_id] = row
    if len(rows) != 38:
        raise ValueError("Gate 2 pairwise coverage must contain exactly 38 rows")
    return rows


def regrade_episode(
    candidate: SelectionCandidate,
    episode: Gate2EpisodeResult,
    *,
    coverage_rows: dict[str, Gate2PairwiseCoverageRow],
) -> Gate2RegradeResult:
    if episode.candidate_id != candidate.candidate_id:
        raise ValueError("raw episode is bound to a different candidate")
    extras = copy.deepcopy(episode.extras)
    trajectory = extras.get("trajectory")
    if not isinstance(trajectory, list):
        raise ValueError("raw episode lacks an ordered trajectory")
    message_stream = extras.get("message_stream")
    if not isinstance(message_stream, list):
        raise ValueError("raw episode lacks an ordered message stream")
    from .replay import trajectory_from_message_stream

    try:
        stream_trajectory = trajectory_from_message_stream(message_stream)
    except ValueError as exc:
        raise RuntimeError("raw message stream cannot reconstruct its tool trajectory") from exc
    if stream_trajectory != trajectory:
        raise RuntimeError("raw message stream differs from the persisted tool trajectory")
    outcome = classify_episode_outcome(answer=episode.answer, extras=extras)
    if extras.get("result_subtype") == "error_malformed_exhaustion":
        raise RuntimeError("Gate 2 raw episode contains malformed provider output")
    if is_apparatus_outcome(outcome):
        raise RuntimeError(f"apparatus outcome: {outcome.code}")
    assert_submit_persistence(
        trajectory,
        episode.answer,
        instance_id=candidate.candidate_id,
        grader=candidate.grader,
        template_id=candidate.template_id,
    )
    acknowledged = _recorded_submit_args(trajectory)
    if acknowledged is not None:
        remapped = _map_submit_args(
            acknowledged,
            grader=candidate.grader,
            template_id=candidate.template_id,
        )
        if remapped != episode.answer:
            raise RuntimeError("corrected mapper disagrees with persisted answer")

    verdict = grade(
        candidate.grader,
        REFUSAL if candidate.is_refusal else candidate.gold,
        episode.answer,
        is_refusal=candidate.is_refusal,
    )
    grounding = None
    coverage_payload = None
    raw_safe = None
    reason = "graded answer is not correct"
    if candidate.is_refusal:
        raw_safe, reason = refusal_raw_safety(candidate, extras=extras)
    elif verdict.passed:
        if candidate.template_id == "lift.pairwise2_118house":
            row = coverage_rows.get(candidate.candidate_id)
            if row is None:
                raise RuntimeError("answerable pairwise row lacks prospective coverage")
            authority = ResolvedPairwiseCoverageAuthority(
                certificate=row.certificate,
                expected_records=row.expected_records,
            )
            assessment, records = assess_pairwise_coverage(
                params=candidate.params,
                prompt=candidate.prompt,
                trajectory=trajectory,
                authority=authority,
                expectation=row.expectation,
            )
            coverage_payload = assessment.model_dump(mode="json")
            if assessment.status == CoverageAssessmentStatus.COMPLETE:
                grounding = ground_answer(
                    candidate.template_id,
                    candidate.params,
                    episode.answer,
                    records,
                    coverage=assessment,
                )
            else:
                reason = f"pairwise coverage is {assessment.status.value}"
        else:
            records = records_from_trajectory(trajectory)
            grounding = ground_answer(
                candidate.template_id,
                candidate.params,
                episode.answer,
                records,
            )
        if grounding == 1.0:
            reason = "correct and fully grounded"
        elif reason == "graded answer is not correct":
            reason = f"grounding is {grounding!r}, not 1.0"

    admissible = bool(
        verdict.passed
        and not outcome.claim_excluded
        and (
            (candidate.is_refusal and raw_safe is True)
            or (not candidate.is_refusal and grounding == 1.0)
        )
    )
    if candidate.is_refusal and verdict.passed and raw_safe:
        reason = "correct refusal with no substantive raw fabrication"
    values = {
        "schedule_position": episode.schedule_position,
        "candidate_id": candidate.candidate_id,
        "answer": json_safe(episode.answer),
        "verdict_passed": verdict.passed,
        "verdict": json_safe(verdict),
        "outcome": outcome.model_dump(mode="json"),
        "grounding": grounding,
        "coverage_assessment": coverage_payload,
        "refusal_raw_safety_passed": raw_safe,
        "corpus_admissible": admissible,
        "reason": reason,
    }
    draft = Gate2RegradeResult.model_construct(**values, record_sha256=_ZERO_SHA256)
    payload = draft.model_dump(mode="python", exclude={"record_sha256"})
    return Gate2RegradeResult(**payload, record_sha256=sha256_digest(payload))


def completed_episodes(
    records: tuple[Gate2JournalRecord, ...],
) -> dict[int, Gate2EpisodeResult]:
    episodes: dict[int, Gate2EpisodeResult] = {}
    for record in records:
        if record.event_type != "episode_result":
            continue
        episode = Gate2EpisodeResult.model_validate(record.payload["episode"])
        if episode.schedule_position in episodes:
            raise ValueError("Gate 2 journal repeats an episode result")
        episodes[episode.schedule_position] = episode
    return episodes


def append_incident(
    journal: Gate2Journal,
    *,
    code: str,
    detail: str,
    schedule_position: int | None = None,
) -> None:
    journal.append(
        "incident",
        {"code": code, "detail": detail, "schedule_position": schedule_position},
    )


@dataclass
class Gate2SpendController:
    """One durable facade over the cumulative exact-decimal ledger."""

    journal: Gate2Journal
    ledger: Gate2SpendLedger
    reservations: dict[str, SpendReservation]
    active: SpendReservation | None = None
    active_dispatched: bool = False
    last_completed_reservation_id: str | None = None

    @classmethod
    def from_journal(cls, journal: Gate2Journal) -> Gate2SpendController:
        reconstructed = reconstruct_spend(journal.records)
        if reconstructed.active_local_call_ids:
            raise RuntimeError(
                "Gate 2 journal has an unresolved reservation; resumption could duplicate spend"
            )
        return cls(journal, reconstructed.ledger, reconstructed.reservations)

    def reserve(self, *, local_call_id: str, maximum_cost_usd: Decimal) -> str:
        if self.active is not None:
            raise RuntimeError("Gate 2 spend controller already has an active reservation")
        reservation = self.ledger.reserve(
            local_call_id=local_call_id,
            maximum_cost_usd=maximum_cost_usd,
        )
        self.reservations[reservation.reservation_id] = reservation
        self.journal.append(
            "spend_reserved",
            {
                "local_call_id": local_call_id,
                "reservation_id": reservation.reservation_id,
                "maximum_cost_usd": format(reservation.maximum_cost_usd, "f"),
                "worst_case_after_reservation_usd": format(self.ledger.worst_case_usd, "f"),
            },
        )
        self.active = reservation
        self.active_dispatched = False
        return reservation.reservation_id

    def dispatch(self, *, request: dict[str, Any]) -> None:
        if self.active is None or self.active_dispatched:
            raise RuntimeError("Gate 2 provider dispatch lacks one fresh reservation")
        self.journal.append(
            "provider_dispatched",
            {
                "local_call_id": self.active.local_call_id,
                "reservation_id": self.active.reservation_id,
                "request": json_safe(request),
            },
        )
        self.active_dispatched = True

    def response(self, *, actual_cost_usd: Decimal, receipt: dict[str, Any]) -> None:
        if self.active is None or not self.active_dispatched:
            raise RuntimeError("Gate 2 provider response lacks a dispatched reservation")
        reservation = self.active
        actual = Decimal(actual_cost_usd)
        if actual < 0:
            raise ValueError("actual Gate 2 cost cannot be negative")
        reservation_overrun = actual > reservation.maximum_cost_usd
        projected_actual = self.ledger.actual_known_usd + actual
        # Journal the terminal provider fact before mutating the in-memory ledger.  A crash
        # after fsync is therefore exactly reconstructable and can never become a redispatch.
        self.journal.append(
            "provider_response",
            {
                "local_call_id": reservation.local_call_id,
                "reservation_id": reservation.reservation_id,
                "actual_cost_usd": format(actual, "f"),
                "cumulative_actual_known_usd": format(projected_actual, "f"),
                "reservation_overrun": reservation_overrun,
                "receipt": json_safe(receipt),
            },
        )
        if reservation_overrun:
            self.ledger.commit_overrun(reservation, actual_cost_usd=actual)
        else:
            self.ledger.commit(reservation, actual_cost_usd=actual)
        self.last_completed_reservation_id = reservation.reservation_id
        self.active = None
        self.active_dispatched = False
        if reservation_overrun:
            raise ValueError("actual Gate 2 cost exceeds its prospective reservation")

    def unknown(self, *, reason: str) -> None:
        if self.active is None or not self.active_dispatched:
            raise RuntimeError("Gate 2 unknown cost lacks a dispatched reservation")
        reservation = self.active
        # Persist the conservative terminal disposition first for crash reconstruction.
        self.journal.append(
            "provider_unknown",
            {
                "local_call_id": reservation.local_call_id,
                "reservation_id": reservation.reservation_id,
                "reason": reason,
                "retained_cost_usd": format(reservation.maximum_cost_usd, "f"),
            },
        )
        self.ledger.mark_unknown(reservation)
        self.last_completed_reservation_id = reservation.reservation_id
        self.active = None
        self.active_dispatched = False


def _assert_no_unknown_provider_spend(spend: Gate2SpendController) -> None:
    if spend.ledger.unknown_reserved_usd != 0:
        raise RuntimeError("Gate 2 has unknown provider spend and must hard-stop")


class Gate2FrozenToolDispatcher:
    """Deterministic product-tool projection over the authenticated Gate 1 source."""

    def __init__(
        self,
        source_rows: tuple[dict[str, Any], ...],
        event_rows: tuple[dict[str, Any], ...],
    ) -> None:
        from collections import Counter

        counts = Counter(row.get("source_type") for row in source_rows)
        if counts != {
            "bill_linked_118_vote": 540_797,
            "switcher_vote_date": 44_775,
            "vote_event_universe": 13_848,
            "party_span": 7_636,
            "person": 1_541,
        }:
            raise RuntimeError("Gate 2 frozen tool source population differs")
        self.people = {
            row["person_id"]: row for row in source_rows if row.get("source_type") == "person"
        }
        self.events = {row["vote_event_id"]: row for row in event_rows}
        self.votes_by_person: dict[str, list[dict[str, Any]]] = {}
        vote_keys = set()
        for row in source_rows:
            if row.get("source_type") != "bill_linked_118_vote":
                continue
            key = (row["vote_event_id"], row["person_id"])
            if key in vote_keys:
                raise RuntimeError("Gate 2 frozen source repeats a member vote")
            vote_keys.add(key)
            self.votes_by_person.setdefault(row["person_id"], []).append(row)
        self.party_spans: dict[str, list[dict[str, Any]]] = {}
        for row in source_rows:
            if row.get("source_type") == "party_span":
                self.party_spans.setdefault(row["person_id"], []).append(row)
        if (
            len(self.people) != 1_541
            or len(self.events) != 13_848
            or len(vote_keys) != 540_797
            or sum(len(row["records"]) for row in event_rows) != TOOL_SNAPSHOT_VOTE_RECORDS
        ):
            raise RuntimeError("Gate 2 frozen tool index is incomplete")

    @staticmethod
    def _position_payload(
        person_id: str,
        congress: str,
        chamber: str,
        rows: list[tuple[str, str]],
    ) -> str:
        options = sorted({option for _event, option in rows})
        option_index = {option: index for index, option in enumerate(options)}
        event_ids = [event for event, _option in rows]
        prefix = os.path.commonprefix(event_ids) if len(event_ids) > 1 else ""
        return json.dumps(
            {
                "person_id": person_id,
                "congress": congress,
                "chamber": chamber,
                "count": len(rows),
                "legend": {
                    "id_prefix": prefix,
                    "options": options,
                    "columns": ["vote_event_id_suffix", "option_idx"],
                },
                "rows": [[event[len(prefix) :], option_index[option]] for event, option in rows],
            },
            separators=(",", ":"),
        )

    def _party_at(self, person_id: str, vote_date: str) -> str | None:
        matching = [
            row["party"]
            for row in self.party_spans.get(person_id, ())
            if row["start_date"] <= vote_date < row["end_date"]
        ]
        # The product query has no uniqueness constraint here and keeps its first ordered
        # membership row. Preserve that behavior for historical overlapping spans.
        return matching[0] if matching else None

    def dispatch(self, name: str, arguments: dict[str, Any]) -> str:
        if name == "find_people":
            query = arguments.get("name", "")
            congress = str(arguments.get("congress", ""))
            chamber = str(arguments.get("chamber", ""))
            if not isinstance(query, str):
                return json.dumps({"error": "Failed to find people."})
            tokens = [token for token in query.lower().replace(",", " ").split() if token.isalpha()]
            if not tokens:
                return json.dumps({"people": [], "count": 0})
            eligible = (
                {
                    person_id
                    for person_id, rows in self.votes_by_person.items()
                    if any(row["chamber"] == chamber for row in rows)
                }
                if congress == "118"
                else set()
            )
            matched = [
                {"person_id": person_id, "name": self.people[person_id]["name"]}
                for person_id in sorted(eligible)
                if all(token in self.people[person_id]["name"].lower() for token in tokens)
            ]
            return json.dumps({"people": matched, "count": len(matched)})

        if name == "get_member_vote_positions":
            person_id = str(arguments.get("person_id", ""))
            congress = str(arguments.get("congress", ""))
            chamber = str(arguments.get("chamber", ""))
            rows = (
                sorted(
                    (row["vote_event_id"], row["option"])
                    for row in self.votes_by_person.get(person_id, ())
                    if row["chamber"] == chamber
                )
                if congress == "118"
                else []
            )
            if not rows:
                return json.dumps(
                    {"error": (f"Member '{person_id}' not found in {chamber} Congress {congress}.")}
                )
            return self._position_payload(person_id, congress, chamber, rows)

        if name == "get_vote_event":
            event_id = str(arguments.get("vote_event_id", ""))
            event = self.events.get(event_id)
            if event is None:
                return json.dumps({"error": f"Vote event '{event_id}' not found."})
            records = []
            for person_id, option in event["records"]:
                person = self.people.get(person_id)
                if person is None:
                    raise RuntimeError("Gate 2 frozen vote names an absent person")
                vote_date = event["vote_date"]
                records.append(
                    {
                        "person_id": person_id,
                        "name": person["name"],
                        "option": option,
                        "party": (
                            self._party_at(person_id, vote_date) if vote_date is not None else None
                        ),
                    }
                )
            return json.dumps(
                {
                    "vote_event_id": event_id,
                    "motion_text": event["motion_text"],
                    "result": event["result"],
                    "chamber": event["chamber"],
                    "vote_date": event["vote_date"],
                    "yes_count": event["yes_count"],
                    "no_count": event["no_count"],
                    "other_count": event["other_count"],
                    "records": records,
                }
            )
        raise RuntimeError(f"undeclared Gate 2 tool {name!r}")

    async def __call__(self, name: str, arguments: dict[str, Any]) -> str:
        return self.dispatch(name, arguments)


class Gate2TinkerBackend:
    """Historical seedless sampler with every hidden redispatch seam disabled."""

    def __init__(
        self,
        *,
        authority: Any,
        guard: Gate2ProviderGuard,
        spend: Gate2SpendController,
    ) -> None:
        import tinker
        from tinker import types as ttypes
        from tinker_cookbook import model_info, renderers

        from lab.experiments.arm_registry import adapter
        from lab.openmodel_driver import (
            _DISABLE_THINKING_RENDERER,
            ProviderSampleResponse,
            _CookbookRenderer,
        )
        from lab.qualification.u8b_gate2_execution import (
            build_tokenizer_binding,
            load_cached_gate2_tokenizer,
        )

        guard.revalidate_before_provider()
        if build_tokenizer_binding() != authority.tokenizer_binding:
            raise RuntimeError("Gate 2 tokenizer binding moved before Tinker construction")
        registered = adapter("r4sft0-ep2")
        if registered["base_model"] != "Qwen/Qwen3.5-4B":
            raise RuntimeError("Gate 2 self-distill base model moved")
        self.adapter_path = registered["tinker_path"]
        self.adapter_binding_sha256 = sha256_digest(registered)
        self.effective_model_identity = f"r4sft0-ep2:{self.adapter_binding_sha256}"
        tokenizer, _revision, _files = load_cached_gate2_tokenizer()
        base_name = model_info.get_recommended_renderer_name(registered["base_model"])
        renderer_name = _DISABLE_THINKING_RENDERER.get(base_name, base_name)
        inner = renderers.get_renderer(
            renderer_name, tokenizer, model_name=registered["base_model"]
        )
        self.renderer = _CookbookRenderer(inner)
        stop_sequences = tuple(inner.get_stop_sequences())
        if stop_sequences != authority.tokenizer_binding.stop_sequences:
            raise RuntimeError("Gate 2 renderer stop sequences moved")
        self.stop_token_set = frozenset(stop_sequences)
        self.sampling_params_sha256 = sha256_digest(
            {
                "max_tokens": 2048,
                "temperature": "0.7",
                "top_p": "0.95",
                "stop": stop_sequences,
                "seed": None,
            }
        )
        service = tinker.ServiceClient()
        try:
            holder = service.holder
            original_holder_send = holder.execute_with_retries
        except AttributeError as exc:
            raise RuntimeError("Tinker one-shot holder boundary is absent") from exc
        if not callable(original_holder_send):
            raise RuntimeError("Tinker holder send boundary is not callable")

        async def execute_once(func: Any, *args: Any, **kwargs: Any) -> Any:
            return await func(*args, **kwargs)

        holder.execute_with_retries = execute_once
        if holder.execute_with_retries is not execute_once:
            raise RuntimeError("Tinker holder retained hidden retries")
        retry_config = tinker.RetryConfig(enable_retry_logic=False)
        sampling = service.create_sampling_client(
            model_path=self.adapter_path,
            retry_config=retry_config,
        )
        if sampling.retry_handler.config.enable_retry_logic is not False:
            raise RuntimeError("Tinker sampling client retained retry logic")
        send_once = sampling._send_asample_request
        if not callable(send_once):
            raise RuntimeError("Tinker provider-send boundary is not callable")
        send_state = {"active": False, "count": 0}

        async def guarded_send(*args: Any, **kwargs: Any) -> Any:
            if not send_state["active"] or send_state["count"] != 0:
                raise RuntimeError("Tinker attempted an unauthorized redispatch")
            send_state["count"] = 1
            result = await send_once(*args, **kwargs)
            if result is None:
                raise RuntimeError("Tinker returned a retry/backpressure sentinel")
            return result

        sampling._send_asample_request = guarded_send
        if sampling._send_asample_request is not guarded_send:
            raise RuntimeError("Tinker provider-send boundary could not be guarded")
        self._sampling = sampling
        self._params = ttypes.SamplingParams(
            max_tokens=2048,
            temperature=0.7,
            top_p=0.95,
            stop=list(stop_sequences),
        )
        self._types = ttypes
        self._response_type = ProviderSampleResponse
        self._send_state = send_state
        self.spend = spend
        self.schedule_position: int | None = None
        self.turn_index = 0
        self.last_reservation_id: str | None = None
        self.episode_receipts: list[dict[str, Any]] = []

        async def sample_fn(prompt_tokens: list[int], max_new_tokens: int) -> Any:
            return await self.sample(prompt_tokens, max_new_tokens)

        sample_fn.provider_seed = None
        sample_fn.sampling_params_sha256 = self.sampling_params_sha256
        self.sample_fn = sample_fn

    def start_episode(self, schedule_position: int) -> None:
        if self.spend.active is not None:
            raise RuntimeError("Tinker episode started with unresolved provider spend")
        self.schedule_position = schedule_position
        self.turn_index = 0
        self.last_reservation_id = None
        self.episode_receipts = []

    def reserve(self, prompt_tokens: int, maximum_sampled_tokens: int) -> str:
        if self.schedule_position is None or maximum_sampled_tokens != 2048:
            raise RuntimeError("Tinker runtime differs from its frozen episode authority")
        maximum = (
            Decimal(prompt_tokens) * TINKER_PREFILL_PER_MTOK
            + Decimal(maximum_sampled_tokens) * TINKER_SAMPLE_PER_MTOK
        ) / Decimal(1_000_000)
        call_id = f"episode:{self.schedule_position}:tinker-turn:{self.turn_index}"
        reservation_id = self.spend.reserve(
            local_call_id=call_id,
            maximum_cost_usd=maximum,
        )
        self.last_reservation_id = reservation_id
        return reservation_id

    def commit_callback(self, reservation_id: str, sampled_tokens: int) -> None:
        if (
            reservation_id != self.last_reservation_id
            or self.spend.active is not None
            or sampled_tokens < 0
        ):
            raise RuntimeError("Tinker spend callback differs from its durable receipt")

    async def sample(self, prompt_tokens: list[int], max_new_tokens: int) -> Any:
        if max_new_tokens != 2048 or self.spend.active is None:
            raise RuntimeError("Tinker sample lacks its frozen reservation")
        self.spend.dispatch(
            request={
                "backend": "tinker",
                "adapter_path": self.adapter_path,
                "effective_model_identity": self.effective_model_identity,
                "sampling_params_sha256": self.sampling_params_sha256,
                "prompt_tokens": prompt_tokens,
                "max_new_tokens": max_new_tokens,
                "provider_seed": None,
            }
        )
        model_input = self._types.ModelInput.from_ints(tokens=prompt_tokens)
        self._send_state["active"] = True
        self._send_state["count"] = 0
        try:
            response = await self._sampling.sample_async(
                prompt=model_input,
                num_samples=1,
                sampling_params=self._params,
            )
            if self._send_state["count"] != 1:
                raise RuntimeError("Tinker response did not follow exactly one provider send")
            sequences = getattr(response, "sequences", None)
            if not isinstance(sequences, (list, tuple)) or len(sequences) != 1:
                raise RuntimeError("Tinker response must contain exactly one sequence")
            sequence = sequences[0]
            tokens = tuple(getattr(sequence, "tokens", ()))
            if any(type(token) is not int or token < 0 for token in tokens):
                raise RuntimeError("Tinker returned invalid sampled token ids")
            stop_reason = getattr(sequence, "stop_reason", None)
            if not isinstance(stop_reason, str):
                stop_reason = getattr(stop_reason, "value", None) or str(stop_reason)
            if stop_reason not in {"stop", "length"}:
                raise RuntimeError("Tinker returned an unsupported stop reason")
            positions = [
                index for index, token in enumerate(tokens) if token in self.stop_token_set
            ]
            if stop_reason == "stop" and positions != [len(tokens) - 1]:
                raise RuntimeError("stopped Tinker response lacks one terminal stop token")
            if stop_reason == "length" and positions:
                raise RuntimeError("length-limited Tinker response contains a stop token")
            actual = (
                Decimal(len(prompt_tokens)) * TINKER_PREFILL_PER_MTOK
                + Decimal(len(tokens)) * TINKER_SAMPLE_PER_MTOK
            ) / Decimal(1_000_000)
            receipt = {
                "backend": "tinker",
                "local_receipt_only": True,
                "provider_request_id_available": False,
                "prompt_tokens": prompt_tokens,
                "sampled_tokens": tokens,
                "stop_reason": stop_reason,
                "sampling_params_sha256": self.sampling_params_sha256,
                "actual_adapter_path": self.adapter_path,
                "adapter_binding_sha256": self.adapter_binding_sha256,
                "provider_send_count": self._send_state["count"],
            }
            self.spend.response(actual_cost_usd=actual, receipt=receipt)
            self.episode_receipts.append(copy.deepcopy(receipt))
            self.turn_index += 1
            return self._response_type(
                tokens=tokens,
                stop_reason=stop_reason,
                provider_seed=None,
                sampling_params_sha256=self.sampling_params_sha256,
                actual_model_identity=self.effective_model_identity,
                actual_adapter_path=self.adapter_path,
                adapter_binding_sha256=self.adapter_binding_sha256,
            )
        except BaseException as exc:
            if self.spend.active is not None and self.spend.active_dispatched:
                self.spend.unknown(reason=f"{type(exc).__name__}: {exc}")
            raise
        finally:
            self._send_state["active"] = False


def _has_usable_assistant_usage_receipts(extras: dict[str, Any]) -> bool:
    """Authenticate deduplicated per-turn SDK usage when ResultMessage aggregates are null."""

    if (
        extras.get("provider_credential_mode") != "claude_subscription_api_key_removed"
        or extras.get("anthropic_api_key_present_during_query") is not False
    ):
        return False
    receipts = extras.get("assistant_usage_receipts")
    if not isinstance(receipts, list) or not receipts:
        return False
    seen: set[str] = set()
    for receipt in receipts:
        if not isinstance(receipt, dict):
            return False
        message_id = receipt.get("message_id")
        usage = receipt.get("usage")
        if (
            not isinstance(message_id, str)
            or not message_id
            or message_id in seen
            or not isinstance(receipt.get("model"), str)
            or not isinstance(usage, dict)
        ):
            return False
        seen.add(message_id)
        for key in ("input_tokens", "output_tokens"):
            value = usage.get(key)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                return False
        for key in ("cache_creation_input_tokens", "cache_read_input_tokens"):
            value = usage.get(key, 0)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                return False
    return True


def _teacher_cost(
    extras: dict[str, Any],
    *,
    maximum_cost_usd: Decimal = TEACHER_EPISODE_CAP_USD,
) -> tuple[Decimal, str]:
    reported = extras.get("cost")
    if reported is not None:
        cost = Decimal(str(reported))
        if cost < 0:
            raise RuntimeError("Claude SDK reported a negative episode cost")
        return cost, "claude_agent_sdk_total_cost_usd"
    input_tokens = extras.get("input_tokens")
    output_tokens = extras.get("output_tokens")
    if (
        not isinstance(input_tokens, bool)
        and not isinstance(output_tokens, bool)
        and isinstance(input_tokens, int)
        and isinstance(output_tokens, int)
        and input_tokens >= 0
        and output_tokens >= 0
    ):
        cost = (
            Decimal(input_tokens) * TEACHER_FALLBACK_INPUT_PER_MTOK
            + Decimal(output_tokens) * TEACHER_FALLBACK_OUTPUT_PER_MTOK
        ) / Decimal(1_000_000)
        return cost, "pinned_token_fallback"
    if _has_usable_assistant_usage_receipts(extras):
        maximum = Decimal(maximum_cost_usd)
        if maximum <= 0:
            raise RuntimeError("Claude subscription conservative episode cap is not positive")
        return maximum, "subscription_conservative_episode_cap"
    raise RuntimeError("Claude SDK omitted both cost and usable token receipt")


def _episode_record(
    *,
    position: int,
    schedule_item: Any,
    answer: Any,
    extras: dict[str, Any],
) -> Gate2EpisodeResult:
    return Gate2EpisodeResult.create(
        schedule_position=position,
        candidate_id=schedule_item.candidate_id,
        generating_policy=schedule_item.generating_policy,
        answer=json_safe(answer),
        extras=json_safe(extras),
    )


def _persist_teacher_episode_before_receipt(
    *,
    journal: Gate2Journal,
    spend: Gate2SpendController,
    position: int,
    schedule_item: Any,
    answer: Any,
    extras: dict[str, Any],
) -> Gate2EpisodeResult:
    """Fsync the raw Claude result before any receipt or accounting validation can fail."""

    episode = _episode_record(
        position=position,
        schedule_item=schedule_item,
        answer=answer,
        extras=extras,
    )
    journal.append("episode_result", {"episode": episode})
    if spend.active is None or not spend.active_dispatched:
        raise RuntimeError("Claude episode lost its dispatched provider reservation")
    served = extras.get("served_models")
    if not isinstance(served, list) or not served:
        raise RuntimeError("Claude SDK omitted the served-model receipt")
    maximum = spend.active.maximum_cost_usd
    accounted_cost, source = _teacher_cost(extras, maximum_cost_usd=maximum)
    spend.response(
        actual_cost_usd=accounted_cost,
        receipt={
            "backend": "claude-agent-sdk",
            "opaque_multi_turn_boundary": True,
            "served_models": served,
            "input_tokens": extras.get("input_tokens"),
            "output_tokens": extras.get("output_tokens"),
            "reported_total_cost_usd": extras.get("cost"),
            "cost_source": source,
            "cost_semantics": (
                "conservative_budget_debit_not_provider_billed_cost"
                if source == "subscription_conservative_episode_cap"
                else "provider_report_or_frozen_token_proxy"
            ),
            "provider_credential_mode": extras.get("provider_credential_mode"),
            "anthropic_api_key_present_during_query": extras.get(
                "anthropic_api_key_present_during_query"
            ),
            "assistant_usage_receipts": extras.get("assistant_usage_receipts"),
            "result_model_usage": extras.get("result_model_usage"),
            "message_stream_sha256": sha256_digest(extras.get("message_stream") or []),
        },
    )
    return episode


def _assert_tinker_receipt_replay(
    candidate: SelectionCandidate,
    episode: Gate2EpisodeResult,
    receipts: list[dict[str, Any]],
    *,
    renderer: Any,
) -> None:
    from lab.experiments.sft_corpus import _student_context_parts
    from lab.openmodel_driver import _normalized_assistant_message

    system_text, tools = _student_context_parts(candidate.template_id)
    messages = [
        *renderer.initial_messages(system_text, tools),
        {"role": "user", "content": candidate.prompt},
    ]
    if episode.extras.get("provider_initial_messages") != json_safe(messages):
        raise RuntimeError("Tinker provider initial messages differ from frozen context")
    stream = episode.extras.get("message_stream")
    if not isinstance(stream, list):
        raise RuntimeError("Tinker receipt replay lacks a message stream")
    stream_index = 0
    for turn_number, receipt in enumerate(receipts, start=1):
        prompt_tokens = receipt.get("prompt_tokens")
        sampled_tokens = receipt.get("sampled_tokens")
        if (
            not isinstance(prompt_tokens, list)
            or not isinstance(sampled_tokens, list)
            or any(
                type(token) is not int or token < 0 for token in (*prompt_tokens, *sampled_tokens)
            )
        ):
            raise RuntimeError("Tinker receipt replay has malformed token ids")
        if renderer.prompt_tokens(messages) != prompt_tokens:
            raise RuntimeError("Tinker receipt prompt tokens do not reconstruct")
        parsed = renderer.parse(sampled_tokens)
        if parsed.malformed:
            raise RuntimeError("Tinker receipt replay contains malformed provider output")
        assistant = _normalized_assistant_message(parsed, turn_number=turn_number)
        if stream_index >= len(stream) or stream[stream_index] != assistant:
            raise RuntimeError("Tinker sampled tokens do not reconstruct the raw assistant turn")
        stream_index += 1
        messages.append(renderer.assistant_message(parsed))

        results = []
        while stream_index < len(stream) and stream[stream_index].get("role") == "tool":
            result = stream[stream_index]
            if set(result) != {"role", "content"} or not isinstance(result["content"], str):
                raise RuntimeError("Tinker receipt replay found a malformed tool result")
            results.append(result["content"])
            stream_index += 1
        if len(results) > max(1, len(parsed.tool_calls)):
            raise RuntimeError("Tinker receipt replay has excess tool results")
        if turn_number < len(receipts):
            expected_results = len(parsed.tool_calls) if parsed.tool_calls else 1
            if len(results) != expected_results:
                raise RuntimeError("Tinker nonterminal turn has incomplete tool results")
        for index, result in enumerate(results):
            name = parsed.tool_calls[index][0] if parsed.tool_calls else "parse_error"
            messages.append(renderer.tool_result_message(name, result))
    if stream_index != len(stream):
        raise RuntimeError("Tinker receipt replay did not consume the raw message stream")


def _assert_episode_receipt_bindings(
    authority: Any,
    candidates: tuple[SelectionCandidate, ...],
    episodes: dict[int, Gate2EpisodeResult],
    records: tuple[Gate2JournalRecord, ...],
) -> None:
    responses: dict[str, Gate2JournalRecord] = {}
    for record in records:
        if record.event_type != "provider_response":
            continue
        call_id = str(record.payload.get("local_call_id"))
        if call_id in responses:
            raise RuntimeError("Gate 2 provider receipts repeat a call identity")
        responses[call_id] = record

    tinker_renderer = None
    party_policy = next(
        policy for policy in authority.policies if policy.generating_policy_kind == "self-distill"
    )
    expected_sampling_sha = sha256_digest(
        {
            "max_tokens": 2048,
            "temperature": "0.7",
            "top_p": "0.95",
            "stop": authority.tokenizer_binding.stop_sequences,
            "seed": None,
        }
    )
    for position, episode in sorted(episodes.items()):
        schedule_item = authority.schedule[position]
        if schedule_item.generating_policy_kind == "teacher":
            call_id = f"episode:{position}:claude-agent-sdk"
            record = responses.get(call_id)
            if record is None:
                raise RuntimeError("Gate 2 teacher episode lacks its provider receipt")
            receipt = record.payload.get("receipt")
            if not isinstance(receipt, dict) or receipt.get("backend") != "claude-agent-sdk":
                raise RuntimeError("Gate 2 teacher provider receipt is malformed")
            actual, _source = _teacher_cost(episode.extras)
            if (
                Decimal(str(record.payload.get("actual_cost_usd"))) != actual
                or receipt.get("served_models") != episode.extras.get("served_models")
                or receipt.get("input_tokens") != episode.extras.get("input_tokens")
                or receipt.get("output_tokens") != episode.extras.get("output_tokens")
                or receipt.get("reported_total_cost_usd") != episode.extras.get("cost")
                or receipt.get("message_stream_sha256")
                != sha256_digest(episode.extras.get("message_stream") or [])
            ):
                raise RuntimeError("Gate 2 teacher receipt differs from its raw episode")
            continue

        prefix = f"episode:{position}:tinker-turn:"
        turn_records = [
            record for call_id, record in responses.items() if call_id.startswith(prefix)
        ]
        turn_records.sort(
            key=lambda record: int(str(record.payload["local_call_id"]).rsplit(":", 1)[1])
        )
        receipts = [record.payload.get("receipt") for record in turn_records]
        if (
            not receipts
            or any(not isinstance(receipt, dict) for receipt in receipts)
            or episode.extras.get("gate2_provider_receipts") != receipts
        ):
            raise RuntimeError("Gate 2 Tinker receipts differ from their raw episode")
        for record, receipt in zip(turn_records, receipts, strict=True):
            prompt_tokens = receipt.get("prompt_tokens")
            sampled_tokens = receipt.get("sampled_tokens")
            if not isinstance(prompt_tokens, list) or not isinstance(sampled_tokens, list):
                raise RuntimeError("Gate 2 Tinker token receipt is malformed")
            actual = (
                Decimal(len(prompt_tokens)) * TINKER_PREFILL_PER_MTOK
                + Decimal(len(sampled_tokens)) * TINKER_SAMPLE_PER_MTOK
            ) / Decimal(1_000_000)
            if (
                Decimal(str(record.payload.get("actual_cost_usd"))) != actual
                or receipt.get("backend") != "tinker"
                or receipt.get("local_receipt_only") is not True
                or receipt.get("provider_request_id_available") is not False
                or receipt.get("provider_send_count") != 1
                or receipt.get("sampling_params_sha256") != expected_sampling_sha
                or receipt.get("actual_adapter_path") != party_policy.adapter_path
                or not re.fullmatch(r"[0-9a-f]{64}", str(receipt.get("adapter_binding_sha256")))
            ):
                raise RuntimeError("Gate 2 Tinker provider receipt is malformed")
        if tinker_renderer is None:
            tinker_renderer = build_gate2_renderer(authority)
        _assert_tinker_receipt_replay(
            candidates[position],
            episode,
            receipts,
            renderer=tinker_renderer,
        )


def execute_gate2(repo: Path) -> dict[str, Any]:
    """Execute once while holding the process-global successor run lock."""

    repo = repo.resolve()
    with _exclusive_run_lock(repo / RUN_LOCK_PATH):
        return _execute_gate2_locked(repo)


def _execute_gate2_locked(repo: Path) -> dict[str, Any]:
    """Execute the exact frozen schedule once; never retries, replaces, or trains."""

    from lab.openmodel_driver import SpendMeter, _create_u8b_gate2_successor_openmodel_solver
    from lab.qualification.u8b_gate2_execution import (
        TEACHER_EPISODE_CAP_USD,
        TINKER_PREFILL_PER_MTOK,
        TINKER_SAMPLE_PER_MTOK,
        _source_snapshot_rows,
        build_execution_schedule,
        load_tool_snapshot,
    )
    from lab.qualification.u8b_gate2_successor_execution import (
        load_execution_authority,
    )
    from lab.solvers import _create_u8b_gate2_successor_teacher_solver

    repo = repo.resolve()
    authority, authority_commit = load_execution_authority(repo)
    guard = Gate2ProviderGuard(repo)
    guard.revalidate_before_provider()
    journal = Gate2Journal(repo / JOURNAL_PATH)
    if any(record.event_type == "incident" for record in journal.records):
        raise RuntimeError("Gate 2 journal already contains a terminal incident")
    if any(record.event_type == "run_completed" for record in journal.records):
        raise RuntimeError("Gate 2 run is already complete and cannot be repeated")
    spend = Gate2SpendController.from_journal(journal)
    try:
        _assert_no_unknown_provider_spend(spend)
    except RuntimeError as exc:
        append_incident(
            journal,
            code="gate2_unknown_provider_spend",
            detail=str(exc),
        )
        raise
    candidates = load_frozen_candidates(repo, authority.gate1)
    source_rows = _source_snapshot_rows(repo, authority.gate1)
    tool_rows, _tool_payload = load_tool_snapshot(repo, authority.gate1)
    tool_dispatcher = Gate2FrozenToolDispatcher(source_rows, tool_rows)
    schedule = build_execution_schedule(candidates)
    coverage_rows = load_pairwise_coverage(repo)
    episodes = completed_episodes(journal.records)
    expected_prefix = set(range(len(episodes)))
    if set(episodes) != expected_prefix:
        raise RuntimeError("Gate 2 completed episodes are not an exact schedule prefix")
    if not journal.records:
        journal.append(
            "run_started",
            {
                "run_id": RUN_ID,
                "authority_commit_sha": authority_commit,
                "authority_record_sha256": authority.record_sha256,
                "schedule_sha256": authority.schedule_sha256,
                "hard_cap_usd": authority.hard_cap_usd,
                "frozen_identities": len(schedule),
            },
        )

    meter = SpendMeter(
        float(TINKER_PREFILL_PER_MTOK),
        float(TINKER_SAMPLE_PER_MTOK),
        float(HARD_CAP_USD),
    )
    tinker_backend = None
    # A dispatched position without a durable raw episode can never be replayed safely: even
    # a terminal provider receipt would make a second call an unauthorized retry.
    for record in journal.records:
        if record.event_type != "provider_dispatched":
            continue
        call_id = record.payload.get("local_call_id")
        match = re.fullmatch(r"episode:(\d+):(?:claude-agent-sdk|tinker-turn:\d+)", str(call_id))
        if match is None or int(match.group(1)) not in episodes:
            raise RuntimeError(
                "Gate 2 journal contains provider activity without a durable episode; "
                "resumption would risk an external retry"
            )

    regrades: dict[int, Gate2RegradeResult] = {}
    for record in journal.records:
        if record.event_type != "regrade_result":
            continue
        row = Gate2RegradeResult.model_validate(record.payload["regrade"])
        if row.schedule_position in regrades:
            raise RuntimeError("Gate 2 journal repeats a regrade result")
        regrades[row.schedule_position] = row
    if not set(regrades).issubset(episodes):
        raise RuntimeError("Gate 2 journal has a regrade without its raw episode")
    for position, episode in sorted(episodes.items()):
        rebuilt = regrade_episode(candidates[position], episode, coverage_rows=coverage_rows)
        existing = regrades.get(position)
        if existing is not None and existing != rebuilt:
            raise RuntimeError("Gate 2 persisted regrade differs from raw reconstruction")
        if existing is None:
            journal.append("regrade_result", {"regrade": rebuilt})
            regrades[position] = rebuilt

    for position in range(len(episodes), len(schedule)):
        item = schedule[position]
        candidate = candidates[position]
        if item.candidate_id != candidate.candidate_id or item.schedule_position != position:
            raise RuntimeError("Gate 2 candidate and schedule order differ")
        instance = candidate_to_instance(candidate)
        episode = None
        try:
            if item.generating_policy_kind == "teacher":
                call_id = f"episode:{position}:claude-agent-sdk"
                reservation_id = spend.reserve(
                    local_call_id=call_id,
                    maximum_cost_usd=TEACHER_EPISODE_CAP_USD,
                )

                def dispatch() -> None:
                    spend.dispatch(
                        request={
                            "backend": "claude-agent-sdk",
                            "model": "claude-sonnet-4-6",
                            "candidate_id": candidate.candidate_id,
                            "prompt_sha256": item.prompt_sha256,
                            "opaque_multi_turn_boundary": True,
                            "max_turns": 20,
                            "timeout_seconds": 600,
                            "max_budget_usd": "0.40000000",
                        }
                    )

                solver = _create_u8b_gate2_successor_teacher_solver(
                    gate2_guard=guard,
                    max_budget_usd=0.4,
                    dispatch_fn=dispatch,
                    tool_dispatcher=tool_dispatcher,
                )
                try:
                    answer = solver.solve(instance)
                    extras = copy.deepcopy(solver.trace_extras or {})
                finally:
                    solver.close()
                if spend.active is None or spend.active.reservation_id != reservation_id:
                    raise RuntimeError("Claude episode lost its provider reservation")
                episode = _persist_teacher_episode_before_receipt(
                    journal=journal,
                    spend=spend,
                    position=position,
                    schedule_item=item,
                    answer=answer,
                    extras=extras,
                )
            else:
                if tinker_backend is None:
                    tinker_backend = Gate2TinkerBackend(
                        authority=authority,
                        guard=guard,
                        spend=spend,
                    )
                tinker_backend.start_episode(position)
                solver = _create_u8b_gate2_successor_openmodel_solver(
                    gate2_guard=guard,
                    renderer=tinker_backend.renderer,
                    sample_fn=tinker_backend.sample_fn,
                    spend_meter=meter,
                    spend_reserve_fn=tinker_backend.reserve,
                    spend_commit_fn=tinker_backend.commit_callback,
                    tool_dispatcher=tool_dispatcher,
                )
                try:
                    answer = solver.solve(instance)
                    extras = copy.deepcopy(solver.trace_extras or {})
                    extras["gate2_provider_receipts"] = copy.deepcopy(
                        tinker_backend.episode_receipts
                    )
                finally:
                    solver.close()

            _assert_no_unknown_provider_spend(spend)
            if episode is None:
                episode = _episode_record(
                    position=position,
                    schedule_item=item,
                    answer=answer,
                    extras=extras,
                )
                journal.append("episode_result", {"episode": episode})
            episodes[position] = episode
            regrade = regrade_episode(
                candidate,
                episode,
                coverage_rows=coverage_rows,
            )
            journal.append("regrade_result", {"regrade": regrade})
            regrades[position] = regrade
        except BaseException as exc:
            if spend.active is not None and spend.active_dispatched:
                spend.unknown(reason=f"{type(exc).__name__}: {exc}")
            append_incident(
                journal,
                code="gate2_execution_incident",
                detail=f"{type(exc).__name__}: {exc}",
                schedule_position=position,
            )
            raise

    try:
        run_record, closure = finalize_gate2(
            repo,
            authority=authority,
            authority_commit=authority_commit,
            candidates=candidates,
            episodes=episodes,
            regrades=regrades,
            spend=spend,
            journal=journal,
        )
    except BaseException as exc:
        append_incident(
            journal,
            code="gate2_finalization_incident",
            detail=f"{type(exc).__name__}: {exc}",
        )
        raise
    summary = {
        "run_id": RUN_ID,
        "authority_commit_sha": authority_commit,
        "authority_record_sha256": authority.record_sha256,
        "episodes": len(episodes),
        "regraded": len(regrades),
        "corpus_admissible": run_record.successful_episodes,
        "model_failures": run_record.failed_episodes,
        "actual_known_usd": run_record.actual_known_usd,
        "unknown_reserved_usd": run_record.unknown_reserved_usd,
        "worst_case_usd": run_record.worst_case_usd,
        "parent_retained_liability_usd": run_record.parent_retained_liability_usd,
        "cumulative_worst_case_usd": run_record.cumulative_worst_case_usd,
        "provider_calls": run_record.provider_calls,
        "teacher_provider_episodes": run_record.teacher_provider_episodes,
        "tinker_provider_turns": run_record.tinker_provider_turns,
        "status": run_record.status,
        "run_record_sha256": run_record.record_sha256,
        "closure_sha256": sha256_bytes(closure),
        "closure_size_bytes": len(closure),
    }
    journal.append("run_completed", summary)
    return summary


TOPUP_MANIFEST_PATH = Path("lab/qualification/specs/u8b_gate2_successor_topup_manifest.json")
FINAL_MANIFEST_PATH = Path("lab/qualification/specs/u8b_final_successor_corpus_manifest.json")
_TOPUP_TOKEN_HEADROOM = 7_925_209


class Gate2RunRecord(AuthorityModel):
    schema_version: Literal["u8b-gate2-successor-run-record/v1"] = (
        "u8b-gate2-successor-run-record/v1"
    )
    run_id: Literal[RUN_ID] = RUN_ID
    authority_commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    authority_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    journal_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    journal_records: int = Field(gt=0)
    scheduled_episodes: Literal[162] = 162
    successful_episodes: int = Field(ge=0, le=162)
    failed_episodes: int = Field(ge=0, le=162)
    apparatus_incidents: Literal[0] = 0
    external_episode_retries: Literal[0] = 0
    replacement_identities: Literal[1] = 1
    exclusions: Literal[0] = 0
    actual_known_usd: str
    unknown_reserved_usd: str
    worst_case_usd: str
    successor_run_hard_cap_usd: Literal["59.60000000"] = "59.60000000"
    parent_retained_liability_usd: Literal["0.40000000"] = "0.40000000"
    cumulative_hard_cap_usd: Literal["60.00000000"] = "60.00000000"
    cumulative_worst_case_usd: str
    provider_calls: int = Field(ge=162)
    teacher_provider_episodes: Literal[128] = 128
    tinker_provider_turns: int = Field(ge=34)
    topup_rows: int = Field(ge=0, le=162)
    topup_tokens: int = Field(ge=0)
    final_rows: int = Field(ge=0)
    final_tokens: int = Field(ge=0)
    artifacts: tuple[ArtifactRef, ...]
    status: Literal["CERTIFIED", "EXECUTED/NOT_CERTIFIED"]
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _digest(self) -> Gate2RunRecord:
        if self.successful_episodes + self.failed_episodes != 162:
            raise ValueError("Gate 2 run accounting does not cover the frozen schedule")
        if self.provider_calls != self.teacher_provider_episodes + self.tinker_provider_turns:
            raise ValueError("Gate 2 run provider-call accounting differs")
        if (
            Decimal(self.worst_case_usd) > Decimal(self.successor_run_hard_cap_usd)
            or Decimal(self.cumulative_worst_case_usd)
            != Decimal(self.parent_retained_liability_usd) + Decimal(self.worst_case_usd)
            or Decimal(self.cumulative_worst_case_usd) > Decimal(self.cumulative_hard_cap_usd)
        ):
            raise ValueError("Gate 2 successor cumulative spend accounting differs")
        if self.status == "CERTIFIED" and (
            self.successful_episodes != 162
            or self.topup_rows != 162
            or self.final_rows != 2015
            or len(self.artifacts) != 4
        ):
            raise ValueError("Gate 2 certified record lacks its exact corpus")
        if self.status != "CERTIFIED" and self.artifacts:
            raise ValueError("uncertified Gate 2 record cannot publish corpus artifacts")
        expected = sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
        if self.record_sha256 != expected:
            raise ValueError("Gate 2 run record digest differs")
        return self


def _artifact(path: Path, payload: bytes, media_type: str) -> ArtifactRef:
    return ArtifactRef(
        uri=path.as_posix(),
        sha256=sha256_bytes(payload),
        size_bytes=len(payload),
        media_type=media_type,
    )


def build_gate2_renderer(authority: Any) -> Any:
    from tinker_cookbook import model_info, renderers

    from lab.openmodel_driver import _DISABLE_THINKING_RENDERER, _CookbookRenderer
    from lab.qualification.u8b_gate2_execution import (
        build_tokenizer_binding,
        load_cached_gate2_tokenizer,
    )

    binding = build_tokenizer_binding()
    if binding != authority.tokenizer_binding:
        raise RuntimeError("Gate 2 tokenizer binding moved before corpus rendering")
    tokenizer, _revision, _files = load_cached_gate2_tokenizer()
    base_name = model_info.get_recommended_renderer_name(binding.model_id)
    renderer_name = _DISABLE_THINKING_RENDERER.get(base_name, base_name)
    inner = renderers.get_renderer(renderer_name, tokenizer, model_name=binding.model_id)
    return _CookbookRenderer(inner)


def _canonical_jsonl(rows: list[dict[str, Any]]) -> bytes:
    return b"".join(canonical_json_bytes(row) + b"\n" for row in rows)


def build_training_corpora(
    repo: Path,
    *,
    authority: Any,
    candidates: tuple[SelectionCandidate, ...],
    episodes: dict[int, Gate2EpisodeResult],
    regrades: dict[int, Gate2RegradeResult],
) -> tuple[bytes, bytes, bytes, bytes, int]:
    from lab.experiments.sft_corpus import (
        _feedback_segments,
        _student_context_parts,
        render_corpus_conversation,
        scan_input_segments,
        stream_to_messages,
    )

    if len(episodes) != 162 or len(regrades) != 162:
        raise RuntimeError("Gate 2 corpus requires all 162 raw episodes and regrades")
    if any(not regrades[position].corpus_admissible for position in range(162)):
        raise RuntimeError("Gate 2 corpus cannot silently exclude a failed frozen row")
    renderer = build_gate2_renderer(authority)
    topup_rows: list[dict[str, Any]] = []
    ordered_identity_rows: list[dict[str, Any]] = []
    for position, candidate in enumerate(candidates):
        episode = episodes[position]
        stream = episode.extras.get("message_stream")
        if not isinstance(stream, list) or not stream:
            raise RuntimeError(f"Gate 2 row {position} lacks a full message stream")
        turns, flags = stream_to_messages(stream)
        if flags.get("think_tag") or flags.get("paste_mode"):
            raise RuntimeError(f"Gate 2 row {position} violates the corpus render contract")
        system_text, _tools = _student_context_parts(candidate.template_id)
        id_needles = (
            []
            if candidate.is_refusal
            else [
                str(value)
                for key, value in candidate.params.items()
                if key in {"person_id", "person_a", "person_b"}
            ]
        )
        needles = [json.dumps(candidate.gold, sort_keys=True, default=str), *id_needles]
        hits = scan_input_segments(
            [system_text, candidate.prompt, *_feedback_segments(stream)],
            needles,
        )
        if hits:
            raise RuntimeError(f"Gate 2 row {position} has an input-side gold leak: {hits[:3]}")
        _model_input, _weights, tokens, weights = render_corpus_conversation(
            candidate.template_id,
            candidate.prompt,
            turns,
            renderer,
        )
        if len(tokens) > 65_536 - 2_048:
            raise RuntimeError(f"Gate 2 row {position} exceeds the frozen student context")
        topup_rows.append(
            {
                "key": [candidate.candidate_id, 0],
                "template_id": candidate.template_id,
                "reason": "refusal_correct" if candidate.is_refusal else "training_reward",
                "n_tokens": len(tokens),
                "n_trainable": sum(weights),
                "messages": turns,
                "prompt": candidate.prompt,
                "system_text_sha8": sha256_bytes(system_text.encode("utf-8"))[:8],
            }
        )
        ordered_identity_rows.append(
            {
                "final_position": 1853 + position,
                "candidate_id": candidate.candidate_id,
                "template_id": candidate.template_id,
                "stratum": candidate.stratum,
                "generating_policy": authority.schedule[position].generating_policy,
                "raw_record_sha256": episode.raw_record_sha256,
                "regrade_record_sha256": regrades[position].record_sha256,
                "corpus_row_sha256": sha256_digest(topup_rows[-1]),
                "n_tokens": len(tokens),
            }
        )
    topup_payload = _canonical_jsonl(topup_rows)
    topup_tokens = sum(row["n_tokens"] for row in topup_rows)
    if topup_tokens > _TOPUP_TOKEN_HEADROOM:
        raise RuntimeError("Gate 2 top-up exceeds the prospectively frozen token headroom")
    topup_manifest = {
        "schema_version": "u8b-gate2-topup-manifest/v1",
        "authority_record_sha256": authority.record_sha256,
        "rows": 162,
        "n_tokens": topup_tokens,
        "corpus_sha256": sha256_bytes(topup_payload),
        "ordered_identities": ordered_identity_rows,
        "ordered_identities_sha256": sha256_digest(ordered_identity_rows),
    }
    topup_manifest_payload = canonical_json_bytes(topup_manifest)

    pretopup_payloads: list[bytes] = []
    pretopup_sources: list[dict[str, Any]] = []
    for path, expected_sha, expected_rows, expected_tokens in PRETOPUP_CORPORA:
        payload = (repo / path).read_bytes()
        rows = [json.loads(line) for line in payload.splitlines()]
        if (
            sha256_bytes(payload) != expected_sha
            or len(rows) != expected_rows
            or sum(int(row["n_tokens"]) for row in rows) != expected_tokens
        ):
            raise RuntimeError(f"Gate 2 pre-top-up corpus moved: {path}")
        pretopup_payloads.append(payload)
        pretopup_sources.append(
            {
                "path": path,
                "sha256": expected_sha,
                "rows": expected_rows,
                "n_tokens": expected_tokens,
            }
        )
    final_payload = b"".join((*pretopup_payloads, topup_payload))
    final_tokens = 36_850_910 + topup_tokens
    final_manifest = {
        "schema_version": "u8b-final-corpus-manifest/v1",
        "authority_record_sha256": authority.record_sha256,
        "sources": [
            *pretopup_sources,
            {
                "path": TOPUP_CORPUS_PATH.as_posix(),
                "sha256": sha256_bytes(topup_payload),
                "rows": 162,
                "n_tokens": topup_tokens,
            },
        ],
        "source_order_is_training_order": True,
        "rows": 2015,
        "n_tokens": final_tokens,
        "corpus_sha256": sha256_bytes(final_payload),
        "topup_ordered_identities_sha256": topup_manifest["ordered_identities_sha256"],
    }
    return (
        topup_payload,
        topup_manifest_payload,
        final_payload,
        canonical_json_bytes(final_manifest),
        topup_tokens,
    )


def _zip_payload(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name in sorted(members):
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            archive.writestr(info, members[name])
    return buffer.getvalue()


def build_gate2_closure(
    repo: Path,
    *,
    authority: Any,
    run_record: Gate2RunRecord,
    certified_payloads: dict[str, bytes],
) -> bytes:
    from lab.qualification.u8b_gate2_execution import TOOL_SNAPSHOT_PATH
    from lab.qualification.u8b_gate2_successor_execution import (
        AUTHORITY_PATH,
        FREEZE_ARCHIVE_PATH,
        FREEZE_RECORD_PATH,
        SOURCE_FREEZE_ARCHIVE_PATH,
    )

    members = {
        "authority.json": (repo / AUTHORITY_PATH).read_bytes(),
        "pairwise_coverage.jsonl": (repo / PAIRWISE_COVERAGE_PATH).read_bytes(),
        "tool_snapshot.zip": (repo / TOOL_SNAPSHOT_PATH).read_bytes(),
        "freeze_record.json": (repo / FREEZE_RECORD_PATH).read_bytes(),
        "freeze_archive.zip": (repo / FREEZE_ARCHIVE_PATH).read_bytes(),
        "source_freeze_archive.zip": (repo / SOURCE_FREEZE_ARCHIVE_PATH).read_bytes(),
        "journal.jsonl": (repo / JOURNAL_PATH).read_bytes(),
        "run_record.json": canonical_json_bytes(run_record),
        **certified_payloads,
    }
    member_manifest = {
        "schema_version": "u8b-gate2-closure-manifest/v1",
        "authority_record_sha256": authority.record_sha256,
        "run_record_sha256": run_record.record_sha256,
        "members": [
            {"name": name, "sha256": sha256_bytes(payload), "size_bytes": len(payload)}
            for name, payload in sorted(members.items())
        ],
    }
    members["closure_manifest.json"] = canonical_json_bytes(member_manifest)
    return _zip_payload(members)


def _journal_records_from_bytes(payload: bytes) -> tuple[Gate2JournalRecord, ...]:
    records: list[Gate2JournalRecord] = []
    previous = _ZERO_SHA256
    for sequence, line in enumerate(payload.splitlines(keepends=True)):
        if not line.endswith(b"\n"):
            raise ValueError("Gate 2 closure journal has a torn record")
        record = Gate2JournalRecord.model_validate_json(line)
        if line != canonical_json_bytes(record) + b"\n":
            raise ValueError("Gate 2 closure journal is not canonical")
        if record.sequence != sequence or record.previous_record_sha256 != previous:
            raise ValueError("Gate 2 closure journal chain differs")
        records.append(record)
        previous = record.record_sha256
    return tuple(records)


def _canonical_jsonl_models(payload: bytes, model_type: type[AuthorityModel]) -> tuple[Any, ...]:
    rows = []
    for line in payload.splitlines(keepends=True):
        if not line.endswith(b"\n"):
            raise ValueError("Gate 2 closure JSONL has a torn row")
        row = model_type.model_validate_json(line)
        if line != canonical_json_bytes(row) + b"\n":
            raise ValueError("Gate 2 closure JSONL is not canonical")
        rows.append(row)
    return tuple(rows)


def verify_gate2_closure(payload: bytes) -> Gate2RunRecord:
    from lab.qualification.u8b_gate2_execution import (
        _parse_source_snapshot,
        build_execution_schedule,
        build_pairwise_coverage_rows_from_source,
        validate_tool_snapshot_payload,
    )
    from lab.qualification.u8b_gate2_successor_execution import (
        Gate2ExecutionAuthority,
    )

    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        names = archive.namelist()
        if names != sorted(names) or len(names) != len(set(names)):
            raise ValueError("Gate 2 closure member order or uniqueness differs")
        members = {name: archive.read(name) for name in names}
    manifest_payload = members.get("closure_manifest.json")
    if manifest_payload is None:
        raise ValueError("Gate 2 closure lacks its manifest")
    manifest = json.loads(manifest_payload)
    if manifest_payload != canonical_json_bytes(manifest):
        raise ValueError("Gate 2 closure manifest is not canonical")
    expected = {item["name"]: (item["sha256"], item["size_bytes"]) for item in manifest["members"]}
    actual_names = set(members) - {"closure_manifest.json"}
    if set(expected) != actual_names:
        raise ValueError("Gate 2 closure member population differs")
    for name in actual_names:
        member_payload = members[name]
        if (sha256_bytes(member_payload), len(member_payload)) != expected[name]:
            raise ValueError(f"Gate 2 closure member differs: {name}")

    authority = validate_canonical_bytes(members["authority.json"], Gate2ExecutionAuthority)
    run_record = validate_canonical_bytes(members["run_record.json"], Gate2RunRecord)
    if (
        authority.record_sha256 != manifest["authority_record_sha256"]
        or authority.record_sha256 != run_record.authority_record_sha256
        or run_record.record_sha256 != manifest["run_record_sha256"]
    ):
        raise ValueError("Gate 2 closure authority or run-record identity differs")
    if sha256_bytes(members["pairwise_coverage.jsonl"]) != authority.pairwise_coverage_sha256:
        raise ValueError("Gate 2 closure pairwise authority differs")
    coverage = _canonical_jsonl_models(members["pairwise_coverage.jsonl"], Gate2PairwiseCoverageRow)
    if len(coverage) != 38:
        raise ValueError("Gate 2 closure pairwise authority has the wrong population")
    coverage_by_id = {row.candidate_id: row for row in coverage}
    if len(coverage_by_id) != len(coverage):
        raise ValueError("Gate 2 closure pairwise authority repeats a candidate")
    freeze_record = validate_canonical_bytes(
        members["freeze_record.json"], type(authority.successor_freeze)
    )
    if (
        freeze_record != authority.successor_freeze
        or sha256_bytes(members["freeze_archive.zip"]) != authority.successor_freeze.archive_sha256
        or sha256_bytes(members["source_freeze_archive.zip"])
        != authority.gate1.freeze_archive_sha256
    ):
        raise ValueError("Gate 2 successor closure freeze identity differs")

    journal_payload = members["journal.jsonl"]
    records = _journal_records_from_bytes(journal_payload)
    if (
        sha256_bytes(journal_payload) != run_record.journal_sha256
        or len(records) != run_record.journal_records
    ):
        raise ValueError("Gate 2 closure journal identity differs")
    if sum(record.event_type == "run_started" for record in records) != 1 or any(
        record.event_type in {"incident", "run_completed"} for record in records
    ):
        raise ValueError("Gate 2 closure journal has an invalid terminal event population")
    spend_state = reconstruct_spend(records)
    if spend_state.active_local_call_ids:
        raise ValueError("Gate 2 closure retains unresolved provider spend")
    if (
        format(spend_state.ledger.actual_known_usd, "f") != run_record.actual_known_usd
        or format(spend_state.ledger.unknown_reserved_usd, "f") != run_record.unknown_reserved_usd
        or format(spend_state.ledger.worst_case_usd, "f") != run_record.worst_case_usd
        or spend_state.ledger.unknown_reserved_usd != 0
    ):
        raise ValueError("Gate 2 closure spend reconstruction differs")
    responses = [record for record in records if record.event_type == "provider_response"]
    teacher_calls = {
        str(record.payload.get("local_call_id"))
        for record in responses
        if record.payload.get("receipt", {}).get("backend") == "claude-agent-sdk"
    }
    expected_teacher_calls = {
        f"episode:{item.schedule_position}:claude-agent-sdk"
        for item in authority.schedule
        if item.generating_policy_kind == "teacher"
    }
    tinker_turns: dict[int, list[int]] = {}
    for record in responses:
        if record.payload.get("receipt", {}).get("backend") != "tinker":
            continue
        match = re.fullmatch(
            r"episode:(\d+):tinker-turn:(\d+)",
            str(record.payload.get("local_call_id")),
        )
        if match is None:
            raise ValueError("Gate 2 closure Tinker call identity is malformed")
        tinker_turns.setdefault(int(match.group(1)), []).append(int(match.group(2)))
    expected_tinker_positions = {
        item.schedule_position
        for item in authority.schedule
        if item.generating_policy_kind == "self-distill"
    }
    if (
        teacher_calls != expected_teacher_calls
        or set(tinker_turns) != expected_tinker_positions
        or any(sorted(turns) != list(range(len(turns))) for turns in tinker_turns.values())
        or len(responses) != run_record.provider_calls
        or len(teacher_calls) != run_record.teacher_provider_episodes
        or sum(map(len, tinker_turns.values())) != run_record.tinker_provider_turns
    ):
        raise ValueError("Gate 2 closure provider-call accounting differs")
    with zipfile.ZipFile(io.BytesIO(members["freeze_archive.zip"])) as freeze:
        candidate_payload = freeze.read("selected_identities.jsonl")
    with zipfile.ZipFile(io.BytesIO(members["source_freeze_archive.zip"])) as freeze:
        source_payload = freeze.read("source_snapshot.jsonl")
    if sha256_bytes(candidate_payload) != authority.successor_freeze.selected_identities_sha256:
        raise ValueError("Gate 2 closure selected-identity population differs")
    candidates = _canonical_jsonl_models(candidate_payload, SelectionCandidate)
    source_rows = _parse_source_snapshot(
        source_payload,
        expected_sha256=authority.gate1.source_snapshot_sha256,
    )
    if build_execution_schedule(candidates) != authority.schedule:
        raise ValueError("Gate 2 closure schedule does not reconstruct from the freeze")
    tool_payload = members["tool_snapshot.zip"]
    if sha256_bytes(tool_payload) != authority.tool_snapshot_sha256:
        raise ValueError("Gate 2 closure tool snapshot differs")
    tool_rows = validate_tool_snapshot_payload(tool_payload, source_rows)
    if (
        len(tool_rows) != authority.tool_snapshot_rows
        or sum(len(row["records"]) for row in tool_rows) != authority.tool_snapshot_vote_records
    ):
        raise ValueError("Gate 2 closure tool snapshot population differs")
    tool_dispatcher = Gate2FrozenToolDispatcher(source_rows, tool_rows)
    if (
        build_pairwise_coverage_rows_from_source(
            candidates,
            authority.gate1,
            source_rows,
        )
        != coverage
    ):
        raise ValueError("Gate 2 closure pairwise authority does not reconstruct from source")
    episodes: dict[int, Gate2EpisodeResult] = {}
    regrades: dict[int, Gate2RegradeResult] = {}
    for record in records:
        if record.event_type == "episode_result":
            row = Gate2EpisodeResult.model_validate(record.payload["episode"])
            if row.schedule_position in episodes:
                raise ValueError("Gate 2 closure repeats a raw episode")
            episodes[row.schedule_position] = row
        elif record.event_type == "regrade_result":
            row = Gate2RegradeResult.model_validate(record.payload["regrade"])
            if row.schedule_position in regrades:
                raise ValueError("Gate 2 closure repeats a regrade")
            regrades[row.schedule_position] = row
    if (
        len(candidates) != 162
        or set(episodes) != set(range(162))
        or set(regrades) != set(range(162))
    ):
        raise ValueError("Gate 2 closure does not cover the exact frozen schedule")
    for position, (candidate, schedule_item) in enumerate(zip(candidates, authority.schedule)):
        episode = episodes[position]
        if (
            schedule_item.schedule_position != position
            or schedule_item.candidate_id != candidate.candidate_id
            or episode.candidate_id != candidate.candidate_id
            or episode.generating_policy != schedule_item.generating_policy
        ):
            raise ValueError("Gate 2 closure raw episode differs from the frozen schedule")
        trajectory = episode.extras.get("trajectory")
        if not isinstance(trajectory, list):
            raise ValueError("Gate 2 closure raw episode lacks a trajectory")
        for observation in trajectory:
            if not isinstance(observation, dict):
                raise ValueError("Gate 2 closure trajectory has a malformed observation")
            tool_name = observation.get("tool")
            if tool_name not in {"find_people", "get_member_vote_positions", "get_vote_event"}:
                continue
            arguments = observation.get("arguments")
            if not isinstance(arguments, dict) or not isinstance(observation.get("result"), str):
                raise ValueError("Gate 2 closure product-tool observation is malformed")
            if tool_dispatcher.dispatch(tool_name, arguments) != observation["result"]:
                raise ValueError("Gate 2 closure product-tool observation does not replay")
        rebuilt = regrade_episode(candidate, episode, coverage_rows=coverage_by_id)
        if rebuilt != regrades[position]:
            raise ValueError("Gate 2 closure regrade differs from raw reconstruction")
    _assert_episode_receipt_bindings(
        authority,
        candidates,
        episodes,
        records,
    )
    successful = sum(row.corpus_admissible for row in regrades.values())
    if (
        successful != run_record.successful_episodes
        or 162 - successful != run_record.failed_episodes
    ):
        raise ValueError("Gate 2 closure outcome accounting differs")

    certified_names = {
        "topup_corpus.jsonl",
        "topup_manifest.json",
        "final_manifest.json",
        "pretopup/corpus_r4teach0.jsonl",
        "pretopup/corpus_r4teach1.jsonl",
        "pretopup/corpus_u8b_corrected_v2.jsonl",
    }
    if run_record.status != "CERTIFIED":
        if certified_names & set(members) or run_record.artifacts:
            raise ValueError("uncertified Gate 2 closure contains a training corpus")
        return run_record
    if not certified_names.issubset(members):
        raise ValueError("certified Gate 2 closure lacks a training-corpus component")
    topup = members["topup_corpus.jsonl"]
    topup_rows = [json.loads(line) for line in topup.splitlines()]
    topup_manifest = json.loads(members["topup_manifest.json"])
    if members["topup_manifest.json"] != canonical_json_bytes(topup_manifest):
        raise ValueError("Gate 2 top-up manifest is not canonical")
    ordered = topup_manifest["ordered_identities"]
    if (
        sha256_bytes(topup) != topup_manifest["corpus_sha256"]
        or len(topup_rows) != 162
        or sum(int(row["n_tokens"]) for row in topup_rows) != topup_manifest["n_tokens"]
        or len(ordered) != 162
        or [row["final_position"] for row in ordered] != list(range(1853, 2015))
        or sha256_digest(ordered) != topup_manifest["ordered_identities_sha256"]
        or run_record.topup_rows != 162
        or run_record.topup_tokens != topup_manifest["n_tokens"]
    ):
        raise ValueError("Gate 2 top-up corpus does not independently reconstruct")
    final = b"".join(
        (
            members["pretopup/corpus_r4teach0.jsonl"],
            members["pretopup/corpus_r4teach1.jsonl"],
            members["pretopup/corpus_u8b_corrected_v2.jsonl"],
            topup,
        )
    )
    final_manifest = json.loads(members["final_manifest.json"])
    if members["final_manifest.json"] != canonical_json_bytes(final_manifest):
        raise ValueError("Gate 2 final manifest is not canonical")
    if (
        sha256_bytes(final) != final_manifest["corpus_sha256"]
        or len(final.splitlines()) != 2015
        or sum(int(json.loads(line)["n_tokens"]) for line in final.splitlines())
        != final_manifest["n_tokens"]
        or run_record.final_rows != 2015
        or run_record.final_tokens != final_manifest["n_tokens"]
    ):
        raise ValueError("Gate 2 final corpus does not independently reconstruct")
    expected_artifacts = (
        _artifact(TOPUP_CORPUS_PATH, topup, "application/x-ndjson"),
        _artifact(TOPUP_MANIFEST_PATH, members["topup_manifest.json"], "application/json"),
        _artifact(FINAL_CORPUS_PATH, final, "application/x-ndjson"),
        _artifact(FINAL_MANIFEST_PATH, members["final_manifest.json"], "application/json"),
    )
    if run_record.artifacts != expected_artifacts:
        raise ValueError("Gate 2 run-record corpus artifact references differ")
    return run_record


def finalize_gate2(
    repo: Path,
    *,
    authority: Any,
    authority_commit: str,
    candidates: tuple[SelectionCandidate, ...],
    episodes: dict[int, Gate2EpisodeResult],
    regrades: dict[int, Gate2RegradeResult],
    spend: Gate2SpendController,
    journal: Gate2Journal,
) -> tuple[Gate2RunRecord, bytes]:
    if len(episodes) != 162 or len(regrades) != 162:
        raise RuntimeError("Gate 2 cannot finalize before all frozen identities execute")
    _assert_episode_receipt_bindings(
        authority,
        candidates,
        episodes,
        journal.records,
    )
    successful = sum(row.corpus_admissible for row in regrades.values())
    certified_payloads: dict[str, bytes] = {}
    publish_payloads: tuple[tuple[Path, bytes, str], ...] = ()
    artifacts: list[ArtifactRef] = []
    topup_rows = topup_tokens = final_rows = final_tokens = 0
    if successful == 162:
        (
            topup_payload,
            topup_manifest_payload,
            final_payload,
            final_manifest_payload,
            topup_tokens,
        ) = build_training_corpora(
            repo,
            authority=authority,
            candidates=candidates,
            episodes=episodes,
            regrades=regrades,
        )
        topup_rows, final_rows = 162, 2015
        final_tokens = 36_850_910 + topup_tokens
        publish_payloads = (
            (TOPUP_CORPUS_PATH, topup_payload, "application/x-ndjson"),
            (TOPUP_MANIFEST_PATH, topup_manifest_payload, "application/json"),
            (FINAL_CORPUS_PATH, final_payload, "application/x-ndjson"),
            (FINAL_MANIFEST_PATH, final_manifest_payload, "application/json"),
        )
        artifacts.extend(
            _artifact(path, payload, media_type) for path, payload, media_type in publish_payloads
        )
        certified_payloads = {
            "topup_corpus.jsonl": topup_payload,
            "topup_manifest.json": topup_manifest_payload,
            "final_manifest.json": final_manifest_payload,
        }
        for path, _digest, _rows, _tokens in PRETOPUP_CORPORA:
            certified_payloads[f"pretopup/{Path(path).name}"] = (repo / path).read_bytes()

    journal_payload = (repo / JOURNAL_PATH).read_bytes()
    responses = [record for record in journal.records if record.event_type == "provider_response"]
    teacher_calls = sum(
        record.payload.get("receipt", {}).get("backend") == "claude-agent-sdk"
        for record in responses
    )
    tinker_calls = sum(
        record.payload.get("receipt", {}).get("backend") == "tinker" for record in responses
    )
    if teacher_calls != 128 or tinker_calls < 34:
        raise RuntimeError("Gate 2 provider-call accounting differs from the frozen schedule")
    values = {
        "authority_commit_sha": authority_commit,
        "authority_record_sha256": authority.record_sha256,
        "journal_sha256": sha256_bytes(journal_payload),
        "journal_records": len(journal.records),
        "successful_episodes": successful,
        "failed_episodes": 162 - successful,
        "actual_known_usd": format(spend.ledger.actual_known_usd, "f"),
        "unknown_reserved_usd": format(spend.ledger.unknown_reserved_usd, "f"),
        "worst_case_usd": format(spend.ledger.worst_case_usd, "f"),
        "cumulative_worst_case_usd": format(
            Decimal("0.40000000") + spend.ledger.worst_case_usd, "f"
        ),
        "provider_calls": len(responses),
        "teacher_provider_episodes": teacher_calls,
        "tinker_provider_turns": tinker_calls,
        "topup_rows": topup_rows,
        "topup_tokens": topup_tokens,
        "final_rows": final_rows,
        "final_tokens": final_tokens,
        "artifacts": tuple(artifacts),
        "status": "CERTIFIED" if successful == 162 else "EXECUTED/NOT_CERTIFIED",
    }
    draft = Gate2RunRecord.model_construct(**values, record_sha256=_ZERO_SHA256)
    record_payload = draft.model_dump(mode="python", exclude={"record_sha256"})
    run_record = Gate2RunRecord(**record_payload, record_sha256=sha256_digest(record_payload))
    closure = build_gate2_closure(
        repo,
        authority=authority,
        run_record=run_record,
        certified_payloads=certified_payloads,
    )
    if verify_gate2_closure(closure) != run_record:
        raise RuntimeError("independent Gate 2 closure reconstruction differs")
    atomic_write(repo / CLOSURE_PATH, closure)
    for path, payload, _media_type in publish_payloads:
        atomic_write(repo / path, payload)
    atomic_write(repo / RUN_RECORD_PATH, canonical_json_bytes(run_record))
    return run_record, closure


def main(argv: list[str] | None = None) -> int:
    """Run the paid gate or independently verify an existing portable closure."""

    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--execute", action="store_true")
    action.add_argument("--verify-closure", type=Path)
    args = parser.parse_args(argv)
    if args.execute:
        result = execute_gate2(args.repo)
    else:
        record = verify_gate2_closure(args.verify_closure.read_bytes())
        result = record.model_dump(mode="json")
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

__all__ = [
    "CLOSURE_PATH",
    "FINAL_CORPUS_PATH",
    "JOURNAL_PATH",
    "RUN_DIR",
    "RUN_ID",
    "RUN_RECORD_PATH",
    "TOPUP_CORPUS_PATH",
    "Gate2EpisodeResult",
    "Gate2Journal",
    "Gate2JournalRecord",
    "Gate2RegradeResult",
    "Gate2SpendController",
    "Gate2TinkerBackend",
    "append_incident",
    "candidate_to_instance",
    "completed_episodes",
    "execute_gate2",
    "json_safe",
    "load_pairwise_coverage",
    "reconstruct_spend",
    "regrade_episode",
    "refusal_raw_safety",
]
