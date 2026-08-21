"""Contracts and temporal evidence semantics for historical bill case briefs.

This module intentionally contains only provider-neutral, source-backed logic.  It
does not read the application database or expose current bill fields.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

EVIDENCE_SCHEMA_VERSION = "bill-case-brief-evidence/v1"
SOURCE_MANIFEST_SCHEMA_VERSION = "bill-case-brief-source-manifest/v1"
CONSTRUCTION_POOL_SCHEMA_VERSION = "bill-case-brief-construction-pool/v1"
STATUS_RULESET_VERSION = "bill-case-brief-status-rules/v1"
TEMPORAL_RULESET_VERSION = "inclusive-calendar-day-action-local-order/v1"
RECORD_ID_DOMAIN = "legislative-research-tool:bill-case-brief-record"


def canonical_json_bytes(value: object) -> bytes:
    """Encode a value using the repository's canonical JSON convention."""

    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def logical_members_sha256(members: Mapping[str, bytes]) -> str:
    """Hash ordered member names and uncompressed bytes, not ZIP metadata."""

    digest = hashlib.sha256()
    for member_path in sorted(members):
        encoded_path = member_path.encode("utf-8")
        payload = members[member_path]
        digest.update(len(encoded_path).to_bytes(8, "big"))
        digest.update(encoded_path)
        digest.update(len(payload).to_bytes(8, "big"))
        digest.update(payload)
    return digest.hexdigest()


class EvidenceType(StrEnum):
    ACTION = "action"
    PRIMARY_SPONSOR = "primary_sponsor"
    COSPONSOR_ADD = "cosponsor_add"
    COSPONSOR_WITHDRAW = "cosponsor_withdraw"
    COSPONSOR_RESPONSOR = "cosponsor_responsor"
    VOTE = "vote"


@dataclass(frozen=True, slots=True)
class SourceBinding:
    """Immutable locator into one digest-pinned authoritative input."""

    authority: str
    archive_sha256: str
    member_path: str
    member_sha256: str
    locator: str

    def __post_init__(self) -> None:
        if not all(
            value.strip()
            for value in (
                self.authority,
                self.archive_sha256,
                self.member_path,
                self.member_sha256,
                self.locator,
            )
        ):
            raise ValueError("source binding fields must be non-empty")
        for label, value in (
            ("archive_sha256", self.archive_sha256),
            ("member_sha256", self.member_sha256),
        ):
            if not re.fullmatch(r"[0-9a-f]{64}", value):
                raise ValueError(f"{label} must be a lowercase SHA-256 digest")

    def canonical_payload(self) -> dict[str, str]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class EvidenceRecord:
    """One dated fact that can be independently cutoff-filtered and cited."""

    record_id: str
    record_type: EvidenceType
    bill_id: str
    effective_date: date
    payload: Mapping[str, Any]
    source: SourceBinding
    action_order: int | None = None

    @classmethod
    def create(
        cls,
        *,
        record_type: EvidenceType,
        bill_id: str,
        effective_date: date,
        payload: Mapping[str, Any],
        source: SourceBinding,
        action_order: int | None = None,
    ) -> EvidenceRecord:
        if not bill_id.strip():
            raise ValueError("bill_id must be non-empty")
        if record_type is EvidenceType.ACTION and action_order is None:
            raise ValueError("action records require action-local ordering")
        if record_type is not EvidenceType.ACTION and action_order is not None:
            raise ValueError("action_order is valid only for action records")
        natural = {
            "domain": RECORD_ID_DOMAIN,
            "schema_version": EVIDENCE_SCHEMA_VERSION,
            "record_type": record_type.value,
            "bill_id": bill_id,
            "effective_date": effective_date.isoformat(),
            "action_order": action_order,
            "payload": dict(payload),
            "source": source.canonical_payload(),
        }
        record_id = f"bcb1_{sha256_bytes(canonical_json_bytes(natural))}"
        return cls(
            record_id=record_id,
            record_type=record_type,
            bill_id=bill_id,
            effective_date=effective_date,
            payload=dict(payload),
            source=source,
            action_order=action_order,
        )

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> EvidenceRecord:
        source_value = value["source"]
        if not isinstance(source_value, Mapping):
            raise ValueError("evidence source must be an object")
        record = cls.create(
            record_type=EvidenceType(str(value["record_type"])),
            bill_id=str(value["bill_id"]),
            effective_date=date.fromisoformat(str(value["effective_date"])),
            action_order=(
                int(value["action_order"]) if value.get("action_order") is not None else None
            ),
            payload=dict(value["payload"]),
            source=SourceBinding(
                authority=str(source_value["authority"]),
                archive_sha256=str(source_value["archive_sha256"]),
                member_path=str(source_value["member_path"]),
                member_sha256=str(source_value["member_sha256"]),
                locator=str(source_value["locator"]),
            ),
        )
        if record.record_id != value.get("record_id"):
            raise ValueError("evidence record ID does not match canonical content")
        return record

    def to_dict(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "record_type": self.record_type.value,
            "bill_id": self.bill_id,
            "effective_date": self.effective_date.isoformat(),
            "action_order": self.action_order,
            "payload": dict(self.payload),
            "source": self.source.canonical_payload(),
        }


def admit_records(records: Iterable[EvidenceRecord]) -> tuple[EvidenceRecord, ...]:
    """Collapse exact duplicates and reject conflicting content identities."""

    admitted: dict[str, EvidenceRecord] = {}
    canonical: dict[str, bytes] = {}
    for record in records:
        payload = canonical_json_bytes(record.to_dict())
        previous = canonical.get(record.record_id)
        if previous is not None and previous != payload:
            raise ValueError(f"conflicting payload for record ID {record.record_id}")
        canonical[record.record_id] = payload
        admitted[record.record_id] = record
    return tuple(
        sorted(
            admitted.values(),
            key=lambda row: (
                row.bill_id,
                row.effective_date,
                row.record_type.value,
                row.action_order if row.action_order is not None else -1,
                row.record_id,
            ),
        )
    )


def atomize_sponsorship_episode(
    *,
    bill_id: str,
    person_id: str,
    classification: str,
    episode: int,
    sponsorship_date: date,
    withdrawn_date: date | None,
    is_original_cosponsor: bool | None,
    source: SourceBinding,
) -> tuple[EvidenceRecord, ...]:
    """Split one normalized sponsorship episode into independently dated facts."""

    if episode < 0:
        raise ValueError("sponsorship episode must be non-negative")
    if withdrawn_date is not None and withdrawn_date < sponsorship_date:
        raise ValueError("withdrawal precedes sponsorship")
    common = {
        "person_id": person_id,
        "classification": classification,
        "episode": episode,
        "is_original_cosponsor": is_original_cosponsor,
    }
    if classification == "primary":
        if withdrawn_date is not None:
            raise ValueError("primary sponsor cannot have a withdrawal episode")
        return (
            EvidenceRecord.create(
                record_type=EvidenceType.PRIMARY_SPONSOR,
                bill_id=bill_id,
                effective_date=sponsorship_date,
                payload=common,
                source=source,
            ),
        )
    if classification not in {"cosponsor", "original-cosponsor"}:
        raise ValueError(f"unsupported sponsorship classification: {classification}")
    add_type = EvidenceType.COSPONSOR_ADD if episode == 0 else EvidenceType.COSPONSOR_RESPONSOR
    rows = [
        EvidenceRecord.create(
            record_type=add_type,
            bill_id=bill_id,
            effective_date=sponsorship_date,
            payload=common,
            source=source,
        )
    ]
    if withdrawn_date is not None:
        rows.append(
            EvidenceRecord.create(
                record_type=EvidenceType.COSPONSOR_WITHDRAW,
                bill_id=bill_id,
                effective_date=withdrawn_date,
                payload=common,
                source=source,
            )
        )
    return tuple(rows)


def records_at_cutoff(
    records: Iterable[EvidenceRecord],
    *,
    bill_id: str,
    cutoff: date,
) -> tuple[EvidenceRecord, ...]:
    """Apply inclusive end-of-calendar-day filtering to atomic records."""

    return tuple(
        row
        for row in admit_records(records)
        if row.bill_id == bill_id and row.effective_date <= cutoff
    )


def sponsorship_state_at_cutoff(
    records: Iterable[EvidenceRecord],
    *,
    bill_id: str,
    cutoff: date,
) -> dict[str, tuple[str, ...]]:
    """Reconstruct primary and active cosponsors without inventing intraday order."""

    scoped = records_at_cutoff(records, bill_id=bill_id, cutoff=cutoff)
    by_person_day: dict[tuple[str, date], set[EvidenceType]] = defaultdict(set)
    for row in scoped:
        if row.record_type in {
            EvidenceType.COSPONSOR_ADD,
            EvidenceType.COSPONSOR_RESPONSOR,
            EvidenceType.COSPONSOR_WITHDRAW,
        }:
            by_person_day[(str(row.payload["person_id"]), row.effective_date)].add(row.record_type)
    ambiguous = [
        f"{person_id}@{day.isoformat()}"
        for (person_id, day), kinds in by_person_day.items()
        if EvidenceType.COSPONSOR_WITHDRAW in kinds
        and kinds & {EvidenceType.COSPONSOR_ADD, EvidenceType.COSPONSOR_RESPONSOR}
    ]
    if ambiguous:
        raise ValueError(
            "same-day sponsorship state depends on unavailable ordering: "
            + ", ".join(sorted(ambiguous))
        )

    primary: set[str] = set()
    active: set[str] = set()
    ordered = sorted(
        scoped,
        key=lambda row: (
            row.effective_date,
            row.record_type.value,
            row.record_id,
        ),
    )
    for row in ordered:
        person_id = str(row.payload.get("person_id", ""))
        if row.record_type is EvidenceType.PRIMARY_SPONSOR:
            primary.add(person_id)
        elif row.record_type in {
            EvidenceType.COSPONSOR_ADD,
            EvidenceType.COSPONSOR_RESPONSOR,
        }:
            active.add(person_id)
        elif row.record_type is EvidenceType.COSPONSOR_WITHDRAW:
            active.discard(person_id)
    if len(primary) != 1:
        raise ValueError("historical primary sponsor is not uniquely supported")
    return {
        "primary_sponsors": tuple(sorted(primary)),
        "active_cosponsors": tuple(sorted(active)),
    }


class HistoricalStage(StrEnum):
    INTRODUCED = "introduced"
    IN_COMMITTEE = "in_committee"
    PASSED_ORIGIN = "passed_origin"
    PASSED_SECOND = "passed_second"
    RESOLVING_DIFFERENCES = "resolving_differences"
    ENROLLED = "enrolled"
    ENACTED = "enacted"
    VETOED = "vetoed"
    FAILED = "failed"
    WITHDRAWN = "withdrawn"


_STAGE_PARENTS: dict[HistoricalStage, frozenset[HistoricalStage]] = {
    HistoricalStage.INTRODUCED: frozenset(),
    HistoricalStage.IN_COMMITTEE: frozenset({HistoricalStage.INTRODUCED}),
    HistoricalStage.PASSED_ORIGIN: frozenset(
        {HistoricalStage.INTRODUCED, HistoricalStage.IN_COMMITTEE}
    ),
    HistoricalStage.PASSED_SECOND: frozenset({HistoricalStage.PASSED_ORIGIN}),
    HistoricalStage.RESOLVING_DIFFERENCES: frozenset(
        {HistoricalStage.PASSED_ORIGIN, HistoricalStage.PASSED_SECOND}
    ),
    HistoricalStage.ENROLLED: frozenset(
        {HistoricalStage.PASSED_SECOND, HistoricalStage.RESOLVING_DIFFERENCES}
    ),
    HistoricalStage.ENACTED: frozenset({HistoricalStage.ENROLLED}),
    HistoricalStage.VETOED: frozenset({HistoricalStage.ENROLLED}),
    HistoricalStage.FAILED: frozenset(
        {
            HistoricalStage.INTRODUCED,
            HistoricalStage.IN_COMMITTEE,
            HistoricalStage.PASSED_ORIGIN,
            HistoricalStage.PASSED_SECOND,
        }
    ),
    HistoricalStage.WITHDRAWN: frozenset(
        {HistoricalStage.INTRODUCED, HistoricalStage.IN_COMMITTEE}
    ),
}

_MATERIAL_ACTION_MARKERS = re.compile(
    r"\b(introduc\w*|refer\w*|committee|report\w*|pass\w*|agree\w*|enroll\w*|"
    r"presented to (?:the )?president|signed|became|public law|veto\w*|fail\w*|"
    r"withdraw\w*)\b",
    re.IGNORECASE,
)

# These authoritative action phrases contain material-looking verbs but record
# motions or housekeeping rather than a change in the bill's historical stage.
# Keep this allowlist anchored and narrow so genuinely new material language
# still fails closed below.
_NON_STAGE_ACTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^motion to reconsider laid on the table agreed to without objection\.?$", re.I),
    re.compile(r"^the title of the measure was amended\. agreed to without objection\.?$", re.I),
    re.compile(r"^.+? moved to suspend the rules and pass\b", re.I),
    re.compile(r"^at the conclusion of debate,.*point of no quorum.*withdrawn\.?$", re.I),
    re.compile(r"^(?:on )?motion to (?:discharge|proceed|recommit|refer|table)\b", re.I),
    re.compile(r"^cloture on .* not invoked\b", re.I),
    re.compile(r"^postponed proceedings\b", re.I),
    re.compile(r"^sponsor introductory remarks on measure\b", re.I),
    re.compile(r"^on ordering the previous question\b", re.I),
    re.compile(r"^on agreeing to .* amendment\b", re.I),
)

_RULE_SUBJECT = re.compile(
    r"^(?:rules committee resolution|rule)\s+([hs])\.?\s*res\.?\s*(\d+)\b",
    re.IGNORECASE,
)


def _origin_chamber(identifier: str) -> str:
    normalized = re.sub(r"[^A-Z]", "", identifier.upper())
    if normalized.startswith("S") and not normalized.startswith("SJ"):
        return "senate"
    if normalized.startswith("S"):
        return "senate"
    if normalized.startswith("H"):
        return "house"
    raise ValueError(f"cannot determine originating chamber: {identifier}")


def _passage_stage(identifier: str, chamber: str | None) -> HistoricalStage:
    normalized = (chamber or "").casefold()
    if normalized not in {"house", "senate"}:
        raise ValueError("passage action lacks an authoritative chamber")
    return (
        HistoricalStage.PASSED_ORIGIN
        if normalized == _origin_chamber(identifier)
        else HistoricalStage.PASSED_SECOND
    )


def _is_foreign_rule_action(description: str, identifier: str) -> bool:
    text = " ".join(description.casefold().split())
    rule_subject = _RULE_SUBJECT.search(text)
    if rule_subject is None:
        return False
    subject = f"{rule_subject.group(1)}res{rule_subject.group(2)}"
    current = re.sub(r"[^a-z0-9]", "", identifier.casefold())
    return subject != current


def classify_action_stage(
    description: str,
    *,
    identifier: str,
    chamber: str | None = None,
) -> HistoricalStage | None:
    """Classify an authoritative action using the frozen v1 decision table."""

    text = " ".join(description.casefold().split())
    if _is_known_non_stage_action(description):
        return None
    if _is_foreign_rule_action(description, identifier):
        return None
    if any(marker in text for marker in ("became public law", "became law", "signed by president")):
        return HistoricalStage.ENACTED
    if "veto" in text:
        return HistoricalStage.VETOED
    if (
        "enrolled" in text
        or "presented to president" in text
        or "presented to the president" in text
    ):
        return HistoricalStage.ENROLLED
    if "conference report" in text or "resolve differences" in text:
        return HistoricalStage.RESOLVING_DIFFERENCES
    if re.search(r"^(?:the )?(?:bill|measure|resolution)\b.*\bwithdrawn\b", text) or re.search(
        r"^withdrawn\b", text
    ):
        return HistoricalStage.WITHDRAWN
    if any(
        re.search(pattern, text)
        for pattern in (
            r"\bon passage\b.*\b(?:failed|rejected|not agreed to)\b",
            r"\bfailed (?:of )?passage\b",
            r"^(?:the )?(?:bill|measure|resolution|joint resolution)\b.*\b(?:failed|rejected)\b",
        )
    ):
        return HistoricalStage.FAILED
    if any(
        re.search(pattern, text)
        for pattern in (
            r"^on passage passed\b",
            r"^on motion to suspend the rules and pass the bill\b.*\bagreed to\b",
            r"^on motion to suspend the rules and agree to the resolution\b.*\bagreed to\b",
            r"^on agreeing to the resolution agreed to\b",
        )
    ):
        return _passage_stage(identifier, chamber)
    chamber_match = re.search(r"(?:passed|agreed to) (?:in |by )?(house|senate)", text)
    if chamber_match:
        return (
            HistoricalStage.PASSED_ORIGIN
            if chamber_match.group(1) == _origin_chamber(identifier)
            else HistoricalStage.PASSED_SECOND
        )
    if "introduced" in text:
        return HistoricalStage.INTRODUCED
    if any(
        marker in text
        for marker in (
            "referred to",
            "committee",
            "reported by",
            "ordered to be reported",
            "reported in house",
            "reported in senate",
        )
    ):
        return HistoricalStage.IN_COMMITTEE
    return None


def _is_known_non_stage_action(description: str) -> bool:
    text = " ".join(description.split())
    return any(pattern.search(text) for pattern in _NON_STAGE_ACTION_PATTERNS)


def _ancestors(stage: HistoricalStage) -> set[HistoricalStage]:
    result: set[HistoricalStage] = set()
    pending = list(_STAGE_PARENTS[stage])
    while pending:
        parent = pending.pop()
        if parent not in result:
            result.add(parent)
            pending.extend(_STAGE_PARENTS[parent])
    return result


def reduce_historical_status(
    action_records: Iterable[EvidenceRecord],
    *,
    identifier: str,
    cutoff: date,
) -> HistoricalStage:
    """Return the unique supported maximal stage under the frozen partial order."""

    materialized = tuple(action_records)
    stages: set[HistoricalStage] = set()
    for row in records_at_cutoff(
        materialized,
        bill_id=_one_bill_id(materialized),
        cutoff=cutoff,
    ):
        if row.record_type is not EvidenceType.ACTION:
            continue
        description = str(row.payload.get("description", ""))
        stage = classify_action_stage(
            description,
            identifier=identifier,
            chamber=(str(row.payload["chamber"]) if row.payload.get("chamber") else None),
        )
        if (
            stage is None
            and _MATERIAL_ACTION_MARKERS.search(description)
            and not _is_known_non_stage_action(description)
            and not _is_foreign_rule_action(description, identifier)
        ):
            raise ValueError(f"unmapped material action: {description}")
        if stage is not None:
            stages.add(stage)
    if not stages:
        raise ValueError("no supported historical status at cutoff")
    maximal = sorted(
        (stage for stage in stages if not any(stage in _ancestors(other) for other in stages)),
        key=lambda stage: stage.value,
    )
    if len(maximal) != 1:
        raise ValueError(
            "historical status has conflicting maximal stages: "
            + ", ".join(stage.value for stage in maximal)
        )
    return maximal[0]


def _one_bill_id(records: Iterable[EvidenceRecord]) -> str:
    bill_ids = {row.bill_id for row in records}
    if len(bill_ids) != 1:
        raise ValueError("status reduction requires exactly one bill")
    return next(iter(bill_ids))


class FindingState(StrEnum):
    SUPPORTED = "supported"
    UNAVAILABLE = "unavailable"
    CONTRADICTORY = "contradictory"


class ObservationCompleteness(StrEnum):
    COMPLETE = "complete"
    COMPLETE_EMPTY = "complete_empty"
    UNAVAILABLE = "unavailable"
    SCOPED_ERROR = "scoped_error"


class Citation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    observation_id: str = Field(min_length=1)
    record_ids: tuple[str, ...]

    @model_validator(mode="after")
    def _unique_records(self) -> Citation:
        if len(set(self.record_ids)) != len(self.record_ids):
            raise ValueError("citation record IDs must be unique")
        return self


class ScopeFinding(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    jurisdiction_id: str = Field(min_length=1)
    session_id: str = Field(min_length=1)
    bill_id: str = Field(min_length=1)
    identifier: str = Field(min_length=1)
    cutoff: date
    citations: tuple[Citation, ...]


class StatusFinding(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    state: FindingState
    stage: HistoricalStage | None
    citations: tuple[Citation, ...]

    @model_validator(mode="after")
    def _stage_matches_state(self) -> StatusFinding:
        if self.state is FindingState.SUPPORTED and self.stage is None:
            raise ValueError("supported status requires a stage")
        if self.state is not FindingState.SUPPORTED and self.stage is not None:
            raise ValueError("unavailable or contradictory status cannot assert a stage")
        return self


class TimelineFinding(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    record_id: str = Field(min_length=1)
    effective_date: date
    description: str = Field(min_length=1)
    citations: tuple[Citation, ...]


class SponsorshipFinding(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    state: FindingState
    primary_sponsor_id: str | None
    active_cosponsor_ids: tuple[str, ...]
    citations: tuple[Citation, ...]

    @model_validator(mode="after")
    def _sponsorship_matches_state(self) -> SponsorshipFinding:
        if self.state is FindingState.SUPPORTED and self.primary_sponsor_id is None:
            raise ValueError("supported sponsorship requires a primary sponsor")
        if len(set(self.active_cosponsor_ids)) != len(self.active_cosponsor_ids):
            raise ValueError("active cosponsor IDs must be unique")
        return self


class VoteFinding(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    record_id: str = Field(min_length=1)
    event_id: str = Field(min_length=1)
    vote_date: date
    chamber: str = Field(pattern=r"^(house|senate)$")
    motion: str | None
    result: str | None
    yes_count: int | None = Field(ge=0)
    no_count: int | None = Field(ge=0)
    other_count: int | None = Field(ge=0)
    citations: tuple[Citation, ...]


class EvidenceIssue(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    field: str = Field(min_length=1)
    state: FindingState
    description: str = Field(min_length=1)
    citations: tuple[Citation, ...]


class ProceduralAssessment(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    next_step: str = Field(min_length=1)
    confidence: str = Field(pattern=r"^(low|medium|high)$")
    basis_record_ids: tuple[str, ...]
    uncertainties: tuple[str, ...]


class LegislativeCaseBrief(BaseModel):
    """Strict task-level response parsed after a raw provider completion."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    scope: ScopeFinding
    status: StatusFinding
    timeline: tuple[TimelineFinding, ...]
    sponsorship: SponsorshipFinding
    roll_calls: tuple[VoteFinding, ...]
    evidence_issues: tuple[EvidenceIssue, ...]
    assessment: ProceduralAssessment


MODEL_VISIBLE_RESPONSE_SCHEMA_HEADER = (
    "\n\nExact LegislativeCaseBrief JSON Schema (return one conforming JSON object):\n"
)


def legislative_case_brief_schema_json() -> str:
    return canonical_json_bytes(LegislativeCaseBrief.model_json_schema()).decode("utf-8")


def bind_response_schema_to_system_prompt(base_prompt: str) -> str:
    if not base_prompt.strip():
        raise ValueError("system prompt must be non-empty")
    if MODEL_VISIBLE_RESPONSE_SCHEMA_HEADER in base_prompt:
        raise ValueError("base system prompt already contains the response schema block")
    return base_prompt + MODEL_VISIBLE_RESPONSE_SCHEMA_HEADER + legislative_case_brief_schema_json()


class ObservationEnvelope(BaseModel):
    """One deterministic tool result with explicit source completeness."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    observation_id: str = Field(min_length=1)
    tool_name: str = Field(min_length=1)
    case_id: str = Field(min_length=1)
    bill_id: str = Field(min_length=1)
    cutoff: date
    source_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    completeness: ObservationCompleteness
    records: tuple[dict[str, Any], ...]
    error_code: str | None = None

    @model_validator(mode="after")
    def _validate_records_and_completeness(self) -> ObservationEnvelope:
        parsed = tuple(EvidenceRecord.from_dict(record) for record in self.records)
        if any(record.bill_id != self.bill_id for record in parsed):
            raise ValueError("observation contains an out-of-scope bill record")
        if any(record.effective_date > self.cutoff for record in parsed):
            raise ValueError("observation contains a post-cutoff record")
        if self.completeness is ObservationCompleteness.COMPLETE_EMPTY and parsed:
            raise ValueError("complete-empty observations cannot contain records")
        if self.completeness is ObservationCompleteness.COMPLETE_EMPTY and self.error_code:
            raise ValueError("complete-empty observations cannot carry an error code")
        if self.completeness is ObservationCompleteness.UNAVAILABLE and (
            parsed or self.error_code is None
        ):
            raise ValueError("unavailable observations must be data-free and explain why")
        if self.completeness is ObservationCompleteness.SCOPED_ERROR and (
            parsed or self.error_code is None
        ):
            raise ValueError("scoped errors must be data-free and carry an error code")
        if self.completeness is ObservationCompleteness.COMPLETE and not parsed:
            raise ValueError("complete non-empty observations require records")
        return self


@dataclass(frozen=True, slots=True)
class ArchivePin:
    path: str
    bytes: int
    sha256: str


@dataclass(frozen=True, slots=True)
class SourceCustodyReceipt:
    foundation_revision: str
    migration_head: str
    extraction_mode: str
    archives: tuple[ArchivePin, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "foundation_revision": self.foundation_revision,
            "migration_head": self.migration_head,
            "extraction_mode": self.extraction_mode,
            "archives": [asdict(archive) for archive in self.archives],
        }


def verify_source_custody(
    *,
    archive_root: Path,
    archives: Sequence[ArchivePin],
    foundation_revision: str,
    expected_foundation_revision: str,
    foundation_clean: bool,
    migration_head: str,
    expected_migration_head: str,
    extraction_mode: str,
) -> SourceCustodyReceipt:
    """Validate every custody prerequisite without writing construction output."""

    if not foundation_clean:
        raise ValueError("sponsorship foundation has uncommitted changes")
    if foundation_revision != expected_foundation_revision:
        raise ValueError("sponsorship foundation revision mismatch")
    if migration_head != expected_migration_head:
        raise ValueError("database migration head mismatch")
    if extraction_mode not in {"archive-only", "repeatable-read", "quiesced-database"}:
        raise ValueError("source extraction lacks a stable snapshot mode")

    verified: list[ArchivePin] = []
    for pin in sorted(archives, key=lambda item: item.path):
        candidate = (archive_root / pin.path).resolve()
        if archive_root.resolve() not in candidate.parents:
            raise ValueError(f"archive path escapes source root: {pin.path}")
        if not candidate.is_file():
            raise ValueError(f"missing authoritative archive: {pin.path}")
        if candidate.stat().st_size != pin.bytes:
            raise ValueError(f"authoritative archive size mismatch: {pin.path}")
        if sha256_file(candidate) != pin.sha256:
            raise ValueError(f"authoritative archive digest mismatch: {pin.path}")
        verified.append(pin)
    if not verified:
        raise ValueError("source custody requires at least one authoritative archive")
    return SourceCustodyReceipt(
        foundation_revision=foundation_revision,
        migration_head=migration_head,
        extraction_mode=extraction_mode,
        archives=tuple(verified),
    )


def build_construction_pool(
    *,
    custody: SourceCustodyReceipt,
    records: Iterable[EvidenceRecord],
    bill_identities: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    """Build an operator-only pool from already verified atomic evidence."""

    admitted = admit_records(records)
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in admitted:
        if record.bill_id not in bill_identities:
            raise ValueError(f"record has no pinned bill identity: {record.bill_id}")
        grouped[record.bill_id].append(record.to_dict())
    candidates = []
    for bill_id in sorted(grouped):
        identity = dict(bill_identities[bill_id])
        allowed_identity_fields = {
            "bill_id",
            "jurisdiction_id",
            "session_id",
            "identifier",
            "introduced_date",
        }
        forbidden = sorted(set(identity) - allowed_identity_fields)
        if forbidden:
            raise ValueError(f"undated/current bill fields are forbidden: {forbidden}")
        if identity.get("bill_id") != bill_id:
            raise ValueError(f"bill identity mismatch: {bill_id}")
        candidates.append({"identity": identity, "records": grouped[bill_id]})
    body: dict[str, Any] = {
        "schema_version": CONSTRUCTION_POOL_SCHEMA_VERSION,
        "evidence_schema_version": EVIDENCE_SCHEMA_VERSION,
        "status_ruleset_version": STATUS_RULESET_VERSION,
        "temporal_ruleset_version": TEMPORAL_RULESET_VERSION,
        "source_custody": custody.to_dict(),
        "candidates": candidates,
    }
    body["construction_pool_sha256"] = sha256_bytes(canonical_json_bytes(body))
    return body
