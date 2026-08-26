"""Independent Gate 2 V2 result closure and corpus admission."""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator

from lab.qualification.canonical import (
    canonical_json_bytes,
    sha256_bytes,
    sha256_digest,
    validate_canonical_bytes,
)
from lab.qualification.models import AuthorityModel, EpisodeOutcome, OutcomeKind
from lab.qualification.u8b_gate2_v2_runtime import Gate2V2JournalRecord

PRIMARY_POSITIONS = 162
TARGET_ADMITTED_ROWS = 162
MAX_TRAINING_ROW_TOKENS = 63_488
AdmissionCode = Literal[
    "admitted",
    "wrong_answer",
    "not_grounded",
    "model_failure",
    "message_invalid",
    "token_headroom",
    "gold_leak",
]
_ZERO_SHA256 = "0" * 64
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_PERSISTED_SECRET_RE = re.compile(
    rb"(?:\bBearer\s+\S+|\bsk-(?:ant-)?[A-Za-z0-9_-]{8,})", re.IGNORECASE
)


def _artifact_digest(values: Mapping[str, Any]) -> str:
    return sha256_digest(values)


def _record_digest(model: AuthorityModel) -> str:
    return sha256_digest(model.model_dump(mode="json", exclude={"record_sha256"}))


def _validate_sha256(value: str) -> str:
    if not _SHA256_RE.fullmatch(value):
        raise ValueError("identity must be a full lowercase SHA-256")
    return value


class EpisodeArtifact(AuthorityModel):
    schema_version: Literal["u8b-gate2-v2-episode-artifact/v2"] = "u8b-gate2-v2-episode-artifact/v2"
    source: Literal["primary", "reserve"]
    schedule_position: int = Field(ge=0)
    candidate_id: str
    outcome: EpisodeOutcome
    graded_correct: bool
    grounded: bool
    admission_code: AdmissionCode
    corpus_admissible: bool
    messages: tuple[dict[str, str], ...]
    input_segments: tuple[str, ...]
    n_tokens: int = Field(ge=0)
    gold_needles: tuple[str, ...] = ()
    artifact_sha256: str

    @field_validator("candidate_id", "artifact_sha256")
    @classmethod
    def _hash(cls, value: str) -> str:
        return _validate_sha256(value)

    @model_validator(mode="after")
    def _consistent(self) -> EpisodeArtifact:
        expected = _artifact_digest(self.model_dump(mode="json", exclude={"artifact_sha256"}))
        if self.artifact_sha256 != expected:
            raise ValueError("episode artifact digest differs")
        for message in self.messages:
            if set(message) != {"role", "content"} or not message["role"]:
                raise ValueError("episode messages must contain only role and content")
        expected_code = _derive_admission_code(
            outcome=self.outcome,
            graded_correct=self.graded_correct,
            grounded=self.grounded,
            messages=self.messages,
            input_segments=self.input_segments,
            n_tokens=self.n_tokens,
            gold_needles=self.gold_needles,
        )
        if self.admission_code != expected_code:
            raise ValueError("episode admission code differs from the derived predicate")
        if self.corpus_admissible != (expected_code == "admitted"):
            raise ValueError("corpus admission differs from the derived predicate")
        return self


def _derive_admission_code(
    *,
    outcome: EpisodeOutcome,
    graded_correct: bool,
    grounded: bool,
    messages: Sequence[dict[str, str]],
    input_segments: Sequence[str],
    n_tokens: int,
    gold_needles: Sequence[str],
) -> AdmissionCode:
    if outcome.kind != OutcomeKind.SUCCESS or outcome.claim_excluded:
        return "model_failure"
    if not graded_correct:
        return "wrong_answer"
    if not grounded:
        return "not_grounded"
    if not messages:
        return "message_invalid"
    if n_tokens <= 0 or n_tokens > MAX_TRAINING_ROW_TOKENS:
        return "token_headroom"
    rendered = canonical_json_bytes(list(input_segments))
    if any(len(needle) >= 16 and needle.encode() in rendered for needle in gold_needles):
        return "gold_leak"
    return "admitted"


def build_episode_artifact(
    *,
    source: Literal["primary", "reserve"],
    schedule_position: int,
    candidate_id: str,
    outcome: EpisodeOutcome,
    messages: Sequence[dict[str, str]],
    input_segments: Sequence[str] | None = None,
    n_tokens: int,
    gold_needles: Sequence[str] = (),
    graded_correct: bool,
    grounded: bool = True,
) -> EpisodeArtifact:
    resolved_inputs = (
        tuple(message["content"] for message in messages)
        if input_segments is None
        else tuple(input_segments)
    )
    admission_code = _derive_admission_code(
        outcome=outcome,
        graded_correct=graded_correct,
        grounded=grounded,
        messages=messages,
        input_segments=resolved_inputs,
        n_tokens=n_tokens,
        gold_needles=gold_needles,
    )
    values = {
        "source": source,
        "schedule_position": schedule_position,
        "candidate_id": candidate_id,
        "outcome": outcome,
        "graded_correct": graded_correct,
        "grounded": grounded,
        "admission_code": admission_code,
        "corpus_admissible": admission_code == "admitted",
        "messages": tuple(messages),
        "input_segments": resolved_inputs,
        "n_tokens": n_tokens,
        "gold_needles": tuple(gold_needles),
    }
    draft = EpisodeArtifact.model_construct(**values, artifact_sha256=_ZERO_SHA256)
    return EpisodeArtifact(
        **values,
        artifact_sha256=_artifact_digest(
            draft.model_dump(mode="json", exclude={"artifact_sha256"})
        ),
    )


class PrimaryClosure(AuthorityModel):
    schema_version: str = "u8b-gate2-v2-primary-closure/v1"
    claim: Literal["complete_fixed_schedule_typed_outcomes"] = (
        "complete_fixed_schedule_typed_outcomes"
    )
    schedule_sha256: str
    schedule_candidate_ids: tuple[str, ...]
    journal_sha256: str
    journal_records: tuple[Gate2V2JournalRecord, ...]
    positions: Literal[162] = PRIMARY_POSITIONS
    episodes: tuple[EpisodeArtifact, ...]
    outcome_counts: dict[str, int]
    admission_counts: dict[str, int]
    admitted_rows: int = Field(ge=0, le=PRIMARY_POSITIONS)
    rejected_rows: int = Field(ge=0, le=PRIMARY_POSITIONS)
    shortfall_rows: int = Field(ge=0, le=TARGET_ADMITTED_ROWS)
    record_sha256: str

    @field_validator("schedule_sha256", "journal_sha256", "record_sha256")
    @classmethod
    def _hash(cls, value: str) -> str:
        return _validate_sha256(value)

    @model_validator(mode="after")
    def _consistent(self) -> PrimaryClosure:
        if len(self.episodes) != PRIMARY_POSITIONS:
            raise ValueError("primary closure requires 162 episodes")
        if tuple(row.schedule_position for row in self.episodes) != tuple(range(PRIMARY_POSITIONS)):
            raise ValueError("primary closure positions differ from the fixed schedule")
        if any(row.source != "primary" for row in self.episodes):
            raise ValueError("reserve row entered the primary claim")
        if self.schedule_candidate_ids != tuple(row.candidate_id for row in self.episodes):
            raise ValueError("primary closure differs from its schedule identities")
        if len({row.candidate_id for row in self.episodes}) != PRIMARY_POSITIONS:
            raise ValueError("primary closure repeats a candidate")
        counts = dict(sorted(Counter(row.outcome.code for row in self.episodes).items()))
        admission_counts = dict(
            sorted(Counter(row.admission_code for row in self.episodes).items())
        )
        admitted = sum(row.corpus_admissible for row in self.episodes)
        if (
            self.outcome_counts != counts
            or self.admission_counts != admission_counts
            or self.admitted_rows != admitted
            or self.rejected_rows != PRIMARY_POSITIONS - admitted
            or self.shortfall_rows != TARGET_ADMITTED_ROWS - admitted
        ):
            raise ValueError("primary closure outcome or admission accounting differs")
        _assert_complete_records(self.journal_records, self.episodes, mode="primary")
        if self.journal_sha256 != sha256_bytes(_journal_payload(self.journal_records)):
            raise ValueError("primary closure journal identity differs")
        if self.record_sha256 != _record_digest(self):
            raise ValueError("primary closure digest differs")
        return self


class ReserveClosure(AuthorityModel):
    schema_version: str = "u8b-gate2-v2-reserve-closure/v1"
    claim: Literal["corpus_only_reserve_production"] = "corpus_only_reserve_production"
    reserve_order_sha256: str
    primary_closure_sha256: str
    journal_sha256: str
    journal_records: tuple[Gate2V2JournalRecord, ...]
    reserve_candidate_ids: tuple[str, ...]
    episodes: tuple[EpisodeArtifact, ...]
    admitted_rows: int = Field(ge=0)
    record_sha256: str

    @field_validator(
        "reserve_order_sha256",
        "primary_closure_sha256",
        "journal_sha256",
        "record_sha256",
    )
    @classmethod
    def _hash(cls, value: str) -> str:
        return _validate_sha256(value)

    @model_validator(mode="after")
    def _consistent(self) -> ReserveClosure:
        if any(row.source != "reserve" for row in self.episodes):
            raise ValueError("primary row entered the reserve claim")
        if self.reserve_candidate_ids != tuple(row.candidate_id for row in self.episodes):
            raise ValueError("reserve closure differs from its frozen-order identities")
        positions = tuple(row.schedule_position for row in self.episodes)
        if positions != tuple(range(len(self.episodes))):
            raise ValueError("reserve closure must be an exact order prefix")
        if len({row.candidate_id for row in self.episodes}) != len(self.episodes):
            raise ValueError("reserve closure repeats a candidate")
        if self.admitted_rows != sum(row.corpus_admissible for row in self.episodes):
            raise ValueError("reserve admission accounting differs")
        _assert_complete_records(self.journal_records, self.episodes, mode="reserve")
        if self.journal_sha256 != sha256_bytes(_journal_payload(self.journal_records)):
            raise ValueError("reserve closure journal identity differs")
        if self.record_sha256 != _record_digest(self):
            raise ValueError("reserve closure digest differs")
        return self


class CorpusClosureRecord(AuthorityModel):
    schema_version: str = "u8b-gate2-v2-corpus-closure/v1"
    claim: Literal["authenticated_admission_provenance_and_row_count"] = (
        "authenticated_admission_provenance_and_row_count"
    )
    primary_closure_sha256: str
    reserve_closure_sha256: str | None
    admitted_artifact_sha256: tuple[str, ...]
    rejected_artifact_sha256: tuple[str, ...]
    admitted_rows: int = Field(ge=0, le=TARGET_ADMITTED_ROWS)
    shortfall_rows: int = Field(ge=0, le=TARGET_ADMITTED_ROWS)
    training_eligible: bool
    corpus_sha256: str | None
    record_sha256: str

    @field_validator("primary_closure_sha256", "record_sha256")
    @classmethod
    def _required_hash(cls, value: str) -> str:
        return _validate_sha256(value)

    @field_validator("reserve_closure_sha256", "corpus_sha256")
    @classmethod
    def _optional_hash(cls, value: str | None) -> str | None:
        return None if value is None else _validate_sha256(value)

    @model_validator(mode="after")
    def _consistent(self) -> CorpusClosureRecord:
        if (
            len(self.admitted_artifact_sha256) != self.admitted_rows
            or self.shortfall_rows != TARGET_ADMITTED_ROWS - self.admitted_rows
            or self.training_eligible != (self.admitted_rows == TARGET_ADMITTED_ROWS)
            or self.training_eligible != (self.corpus_sha256 is not None)
        ):
            raise ValueError("corpus closure eligibility accounting differs")
        if len(set(self.admitted_artifact_sha256)) != len(self.admitted_artifact_sha256):
            raise ValueError("corpus closure repeats an admitted artifact")
        if set(self.admitted_artifact_sha256) & set(self.rejected_artifact_sha256):
            raise ValueError("corpus closure admits and rejects the same artifact")
        if self.record_sha256 != _record_digest(self):
            raise ValueError("corpus closure digest differs")
        return self


@dataclass(frozen=True)
class CorpusClosure:
    record: CorpusClosureRecord
    manifest_payload: bytes
    corpus_payload: bytes | None


def _journal_records(payload: bytes) -> tuple[Gate2V2JournalRecord, ...]:
    if payload and not payload.endswith(b"\n"):
        raise ValueError("closure journal has a torn record")
    records: list[Gate2V2JournalRecord] = []
    previous = _ZERO_SHA256
    for sequence, line in enumerate(payload.splitlines()):
        record = Gate2V2JournalRecord.model_validate_json(line)
        canonical = json.dumps(
            record.model_dump(mode="json"),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        if line != canonical:
            raise ValueError("closure journal is not canonical")
        if record.sequence != sequence or record.previous_record_sha256 != previous:
            raise ValueError("closure journal chain differs")
        records.append(record)
        previous = record.record_sha256
    return tuple(records)


def _journal_payload(records: Sequence[Gate2V2JournalRecord]) -> bytes:
    return b"".join(
        json.dumps(
            record.model_dump(mode="json"),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        + b"\n"
        for record in records
    )


def _assert_complete_records(
    records: Sequence[Gate2V2JournalRecord],
    episodes: Sequence[EpisodeArtifact],
    *,
    mode: Literal["primary", "reserve"],
) -> None:
    previous = _ZERO_SHA256
    for sequence, record in enumerate(records):
        if record.sequence != sequence or record.previous_record_sha256 != previous:
            raise ValueError(f"closure {mode} journal chain differs")
        previous = record.record_sha256

    starts = [record for record in records if record.event_type == "run_started"]
    completions = [record for record in records if record.event_type == "run_completed"]
    if (
        len(starts) != 1
        or starts[0].payload.get("mode") != mode
        or len(completions) != 1
        or any(record.event_type == "incident" for record in records)
    ):
        raise ValueError(f"closure requires a complete {mode} journal")
    expected_statuses = (
        {"COMPLETE/PRIMARY"}
        if mode == "primary"
        else {"COMPLETE/CORPUS", "COMPLETE/CORPUS_SHORTFALL"}
    )
    if completions[0].payload.get("status") not in expected_statuses:
        raise ValueError(f"closure requires a complete {mode} journal")

    results = [record.payload for record in records if record.event_type == "episode_result"]
    if len(results) != len(episodes):
        raise ValueError(f"closure {mode} episode population differs from the journal")
    for artifact, result in zip(episodes, results, strict=True):
        if (
            result.get("schedule_position") != artifact.schedule_position
            or result.get("raw_episode_sha256") != artifact.artifact_sha256
            or result.get("outcome") != artifact.outcome.model_dump(mode="json")
            or result.get("corpus_admissible") != artifact.corpus_admissible
        ):
            raise ValueError(f"closure {mode} episode differs from the journal")


def _assert_no_persisted_secret(payload: bytes) -> None:
    if _PERSISTED_SECRET_RE.search(payload):
        raise ValueError("closure contains credential material")


def build_primary_closure(
    *,
    journal_payload: bytes,
    schedule_sha256: str,
    schedule_candidate_ids: Sequence[str],
    episodes: Sequence[EpisodeArtifact],
) -> bytes:
    _validate_sha256(schedule_sha256)
    if len(episodes) != PRIMARY_POSITIONS or tuple(
        row.schedule_position for row in episodes
    ) != tuple(range(PRIMARY_POSITIONS)):
        raise ValueError("complete primary closure requires all 162 fixed positions")
    candidate_ids = tuple(schedule_candidate_ids)
    if candidate_ids != tuple(row.candidate_id for row in episodes):
        raise ValueError("complete primary closure differs from its schedule identities")
    journal_records = _journal_records(journal_payload)
    _assert_complete_records(journal_records, episodes, mode="primary")
    counts = dict(sorted(Counter(row.outcome.code for row in episodes).items()))
    admission_counts = dict(sorted(Counter(row.admission_code for row in episodes).items()))
    admitted = sum(row.corpus_admissible for row in episodes)
    values = {
        "schedule_sha256": schedule_sha256,
        "schedule_candidate_ids": candidate_ids,
        "journal_sha256": sha256_bytes(journal_payload),
        "journal_records": journal_records,
        "episodes": tuple(episodes),
        "outcome_counts": counts,
        "admission_counts": admission_counts,
        "admitted_rows": admitted,
        "rejected_rows": PRIMARY_POSITIONS - admitted,
        "shortfall_rows": TARGET_ADMITTED_ROWS - admitted,
    }
    draft = PrimaryClosure.model_construct(**values, record_sha256=_ZERO_SHA256)
    closure = PrimaryClosure(**values, record_sha256=_record_digest(draft))
    payload = canonical_json_bytes(closure)
    _assert_no_persisted_secret(payload)
    return payload


def verify_primary_closure(
    payload: bytes,
    *,
    expected_schedule_sha256: str,
    expected_schedule_candidate_ids: Sequence[str],
) -> PrimaryClosure:
    _assert_no_persisted_secret(payload)
    closure = validate_canonical_bytes(payload, PrimaryClosure)
    if closure.schedule_sha256 != expected_schedule_sha256:
        raise ValueError("primary closure binds a different frozen schedule")
    if closure.schedule_candidate_ids != tuple(expected_schedule_candidate_ids):
        raise ValueError("primary closure binds different schedule identities")
    return closure  # type: ignore[return-value]


def build_reserve_closure(
    *,
    journal_payload: bytes,
    reserve_order_sha256: str,
    primary_closure_sha256: str,
    episodes: Sequence[EpisodeArtifact],
) -> bytes:
    _validate_sha256(reserve_order_sha256)
    _validate_sha256(primary_closure_sha256)
    journal_records = _journal_records(journal_payload)
    _assert_complete_records(journal_records, episodes, mode="reserve")
    values = {
        "reserve_order_sha256": reserve_order_sha256,
        "primary_closure_sha256": primary_closure_sha256,
        "journal_sha256": sha256_bytes(journal_payload),
        "journal_records": journal_records,
        "reserve_candidate_ids": tuple(row.candidate_id for row in episodes),
        "episodes": tuple(episodes),
        "admitted_rows": sum(row.corpus_admissible for row in episodes),
    }
    draft = ReserveClosure.model_construct(**values, record_sha256=_ZERO_SHA256)
    closure = ReserveClosure(**values, record_sha256=_record_digest(draft))
    payload = canonical_json_bytes(closure)
    _assert_no_persisted_secret(payload)
    return payload


def _verify_reserve_closure(
    payload: bytes,
    *,
    expected_reserve_order_sha256: str,
    expected_reserve_candidate_ids: Sequence[str],
) -> ReserveClosure:
    _assert_no_persisted_secret(payload)
    closure = validate_canonical_bytes(payload, ReserveClosure)
    if closure.reserve_order_sha256 != expected_reserve_order_sha256:
        raise ValueError("reserve closure binds a different frozen reserve order")
    expected_prefix = tuple(expected_reserve_candidate_ids[: len(closure.episodes)])
    if closure.reserve_candidate_ids != expected_prefix:
        raise ValueError("reserve closure binds different frozen-order identities")
    return closure  # type: ignore[return-value]


def _training_row(row: EpisodeArtifact) -> dict[str, Any]:
    return {
        "artifact_sha256": row.artifact_sha256,
        "candidate_id": row.candidate_id,
        "messages": list(row.messages),
        "n_tokens": row.n_tokens,
        "schedule_position": row.schedule_position,
        "source": row.source,
    }


def _validate_training_row(row: EpisodeArtifact) -> None:
    if not row.messages:
        raise ValueError("corpus row has a malformed message stream")
    if row.n_tokens <= 0 or row.n_tokens > MAX_TRAINING_ROW_TOKENS:
        raise ValueError("corpus row exceeds token headroom")
    if row.admission_code != "admitted":
        raise ValueError("corpus row does not satisfy the derived admission predicate")


def build_corpus_closure(
    *,
    primary_payload: bytes,
    expected_primary_schedule_sha256: str,
    expected_primary_candidate_ids: Sequence[str],
    reserve_payload: bytes | None = None,
    expected_reserve_order_sha256: str | None = None,
    expected_reserve_candidate_ids: Sequence[str] | None = None,
) -> CorpusClosure:
    primary = verify_primary_closure(
        primary_payload,
        expected_schedule_sha256=expected_primary_schedule_sha256,
        expected_schedule_candidate_ids=expected_primary_candidate_ids,
    )
    if reserve_payload is not None and (
        expected_reserve_order_sha256 is None or expected_reserve_candidate_ids is None
    ):
        raise ValueError("reserve verification requires the frozen order and identities")
    reserve = (
        _verify_reserve_closure(
            reserve_payload,
            expected_reserve_order_sha256=expected_reserve_order_sha256,
            expected_reserve_candidate_ids=expected_reserve_candidate_ids,
        )
        if reserve_payload is not None
        and expected_reserve_order_sha256 is not None
        and expected_reserve_candidate_ids is not None
        else None
    )
    if reserve is not None and reserve.primary_closure_sha256 != sha256_bytes(primary_payload):
        raise ValueError("reserve closure binds a different primary closure")
    if reserve is not None and primary.admitted_rows == TARGET_ADMITTED_ROWS:
        raise ValueError("primary corpus is already complete; reserve production is forbidden")

    all_rows = [*primary.episodes, *(reserve.episodes if reserve else ())]
    if len({row.candidate_id for row in all_rows}) != len(all_rows):
        raise ValueError("duplicate candidate across primary and reserve admission")
    admitted = [row for row in all_rows if row.corpus_admissible]
    if len(admitted) > TARGET_ADMITTED_ROWS:
        raise ValueError("reserve closure continued past the corpus target")
    for row in admitted:
        _validate_training_row(row)
    rejected = [row for row in all_rows if not row.corpus_admissible]

    corpus_payload = None
    if len(admitted) == TARGET_ADMITTED_ROWS:
        corpus_payload = b"".join(
            canonical_json_bytes(_training_row(row)) + b"\n" for row in admitted
        )
        _assert_no_persisted_secret(corpus_payload)
    values = {
        "primary_closure_sha256": sha256_bytes(primary_payload),
        "reserve_closure_sha256": (
            sha256_bytes(reserve_payload) if reserve_payload is not None else None
        ),
        "admitted_artifact_sha256": tuple(row.artifact_sha256 for row in admitted),
        "rejected_artifact_sha256": tuple(row.artifact_sha256 for row in rejected),
        "admitted_rows": len(admitted),
        "shortfall_rows": TARGET_ADMITTED_ROWS - len(admitted),
        "training_eligible": len(admitted) == TARGET_ADMITTED_ROWS,
        "corpus_sha256": sha256_bytes(corpus_payload) if corpus_payload is not None else None,
    }
    draft = CorpusClosureRecord.model_construct(**values, record_sha256=_ZERO_SHA256)
    record = CorpusClosureRecord(**values, record_sha256=_record_digest(draft))
    manifest = canonical_json_bytes(record)
    _assert_no_persisted_secret(manifest)
    return CorpusClosure(record=record, manifest_payload=manifest, corpus_payload=corpus_payload)


def open_training_corpus(closure: CorpusClosure) -> bytes:
    if not closure.record.training_eligible or closure.corpus_payload is None:
        raise ValueError("partial corpus is training-ineligible")
    if (
        canonical_json_bytes(closure.record) != closure.manifest_payload
        or sha256_bytes(closure.corpus_payload) != closure.record.corpus_sha256
        or len(closure.corpus_payload.splitlines()) != TARGET_ADMITTED_ROWS
    ):
        raise ValueError("training corpus differs from its verified closure")
    _assert_no_persisted_secret(closure.corpus_payload)
    return closure.corpus_payload
