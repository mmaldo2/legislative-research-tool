"""Independent gold reconstruction and five-dimensional deterministic scoring.

The historical reconstruction below deliberately does not import the model-facing
cutoff, sponsorship, status, inventory, or tool derivation helpers.  It consumes
raw-authority-shaped rows and re-derives cutoff truth through a separate path.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import date
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from lab.eval_v2.bill_case_brief import (
    EvidenceRecord,
    EvidenceType,
    FindingState,
    HistoricalStage,
    LegislativeCaseBrief,
    ObservationCompleteness,
    ObservationEnvelope,
)

GOLD_SCHEMA_VERSION = "bill-case-brief-gold/v1"
SCORER_VERSION = "bill-case-brief-scorer/v1"
INDEPENDENT_REDUCER_VERSION = "bill-case-brief-independent-gold-reducer/v1"
_ACTIONS_TOOL = "get_historical_bill_actions"
_SPONSORSHIP_TOOL = "get_historical_bill_sponsorship"
_VOTES_TOOL = "get_historical_bill_roll_calls"


class RawAction(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    record_id: str = Field(min_length=1)
    effective_date: date
    action_order: int = Field(ge=0)
    description: str = Field(min_length=1)
    chamber: str | None = Field(default=None, pattern=r"^(house|senate)$")


class RawSponsorshipEpisode(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    person_id: str = Field(min_length=1)
    classification: str = Field(pattern=r"^(primary|cosponsor|original-cosponsor)$")
    episode: int = Field(ge=0)
    sponsorship_date: date
    withdrawal_date: date | None
    addition_record_id: str = Field(min_length=1)
    withdrawal_record_id: str | None

    @model_validator(mode="after")
    def _chronology(self) -> RawSponsorshipEpisode:
        if self.withdrawal_date is not None and self.withdrawal_date < self.sponsorship_date:
            raise ValueError("withdrawal precedes sponsorship")
        if (self.withdrawal_date is None) != (self.withdrawal_record_id is None):
            raise ValueError("withdrawal date and record ID must appear together")
        return self


class RawVote(BaseModel):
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


class RawAuthorityBill(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    jurisdiction_id: str
    session_id: str
    bill_id: str
    identifier: str
    introduced_date: date
    actions: tuple[RawAction, ...]
    sponsorships: tuple[RawSponsorshipEpisode, ...]
    votes: tuple[RawVote, ...]


class GoldTimelineEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    record_id: str
    effective_date: date
    description: str


class GoldSponsorship(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    primary_sponsor_id: str
    active_cosponsor_ids: tuple[str, ...]
    record_ids: tuple[str, ...]


class GoldVote(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    record_id: str
    event_id: str
    vote_date: date
    chamber: str
    motion: str | None
    result: str | None
    yes_count: int | None
    no_count: int | None
    other_count: int | None


class GoldCase(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: str = GOLD_SCHEMA_VERSION
    reducer_version: str = INDEPENDENT_REDUCER_VERSION
    case_id: str
    jurisdiction_id: str
    session_id: str
    bill_id: str
    identifier: str
    cutoff: date
    status: HistoricalStage
    timeline: tuple[GoldTimelineEvent, ...]
    sponsorship: GoldSponsorship
    votes: tuple[GoldVote, ...]
    acceptable_next_steps: tuple[str, ...]
    acceptable_uncertainties: tuple[str, ...]
    allowed_confidence: tuple[str, ...]
    gold_sha256: str


_GOLD_STAGE_PARENTS: dict[HistoricalStage, frozenset[HistoricalStage]] = {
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


def _gold_origin(identifier: str) -> str:
    letters = "".join(character for character in identifier.upper() if character.isalpha())
    if letters.startswith("S"):
        return "senate"
    if letters.startswith("H"):
        return "house"
    raise ValueError("raw authority has an unsupported measure identifier")


def _gold_stage(
    description: str,
    identifier: str,
    chamber: str | None,
) -> HistoricalStage | None:
    text = " ".join(description.casefold().split())
    non_stage = (
        r"^motion to reconsider laid on the table agreed to without objection\.?$",
        r"^the title of the measure was amended\. agreed to without objection\.?$",
        r"^.+? moved to suspend the rules and pass\b",
        r"^at the conclusion of debate,.*point of no quorum.*withdrawn\.?$",
        r"^(?:on )?motion to (?:discharge|proceed|recommit|refer|table)\b",
        r"^cloture on .* not invoked\b",
        r"^postponed proceedings\b",
        r"^sponsor introductory remarks on measure\b",
        r"^on ordering the previous question\b",
        r"^on agreeing to .* amendment\b",
    )
    if any(re.search(pattern, text) for pattern in non_stage):
        return None
    rule_subject = re.search(
        r"^(?:rules committee resolution|rule)\s+([hs])\.?\s*res\.?\s*(\d+)\b",
        text,
    )
    if rule_subject is not None:
        subject = f"{rule_subject.group(1)}res{rule_subject.group(2)}"
        current = re.sub(r"[^a-z0-9]", "", identifier.casefold())
        if subject != current:
            return None
    rules: tuple[tuple[HistoricalStage, tuple[str, ...]], ...] = (
        (HistoricalStage.ENACTED, ("became public law", "became law", "signed by president")),
        (HistoricalStage.VETOED, ("veto",)),
        (
            HistoricalStage.ENROLLED,
            ("enrolled", "presented to president", "presented to the president"),
        ),
        (HistoricalStage.RESOLVING_DIFFERENCES, ("conference report", "resolve differences")),
    )
    for stage, markers in rules:
        if any(marker in text for marker in markers):
            return stage
    if re.search(r"^(?:the )?(?:bill|measure|resolution)\b.*\bwithdrawn\b", text) or re.search(
        r"^withdrawn\b", text
    ):
        return HistoricalStage.WITHDRAWN
    failed_patterns = (
        r"\bon passage\b.*\b(?:failed|rejected|not agreed to)\b",
        r"\bfailed (?:of )?passage\b",
        r"^(?:the )?(?:bill|measure|resolution|joint resolution)\b.*\b(?:failed|rejected)\b",
    )
    if any(re.search(pattern, text) for pattern in failed_patterns):
        return HistoricalStage.FAILED
    passage_patterns = (
        r"^on passage passed\b",
        r"^on motion to suspend the rules and pass the bill\b.*\bagreed to\b",
        r"^on motion to suspend the rules and agree to the resolution\b.*\bagreed to\b",
        r"^on agreeing to the resolution agreed to\b",
    )
    if any(re.search(pattern, text) for pattern in passage_patterns):
        normalized = (chamber or "").casefold()
        if normalized not in {"house", "senate"}:
            raise ValueError("independent passage action lacks an authoritative chamber")
        return (
            HistoricalStage.PASSED_ORIGIN
            if normalized == _gold_origin(identifier)
            else HistoricalStage.PASSED_SECOND
        )
    chamber_match = re.search(r"(?:passed|agreed to) (?:in |by )?(house|senate)", text)
    if chamber_match:
        return (
            HistoricalStage.PASSED_ORIGIN
            if chamber_match.group(1) == _gold_origin(identifier)
            else HistoricalStage.PASSED_SECOND
        )
    if "introduced" in text:
        return HistoricalStage.INTRODUCED
    if any(marker in text for marker in ("referred to", "committee", "reported by")):
        return HistoricalStage.IN_COMMITTEE
    return None


def _gold_ancestors(stage: HistoricalStage) -> set[HistoricalStage]:
    result: set[HistoricalStage] = set()
    pending = list(_GOLD_STAGE_PARENTS[stage])
    while pending:
        parent = pending.pop()
        if parent not in result:
            result.add(parent)
            pending.extend(_GOLD_STAGE_PARENTS[parent])
    return result


def _independent_status(
    actions: Sequence[RawAction],
    identifier: str,
    cutoff: date,
) -> HistoricalStage:
    stages = {
        stage
        for action in actions
        if action.effective_date <= cutoff
        if (stage := _gold_stage(action.description, identifier, action.chamber)) is not None
    }
    maximal = sorted(
        (stage for stage in stages if not any(stage in _gold_ancestors(other) for other in stages)),
        key=lambda stage: stage.value,
    )
    if len(maximal) != 1:
        raise ValueError("independent gold does not have one supported maximal stage")
    return maximal[0]


def _independent_sponsorship(
    episodes: Sequence[RawSponsorshipEpisode], cutoff: date
) -> GoldSponsorship:
    same_day: dict[tuple[str, date], set[str]] = defaultdict(set)
    primary: set[str] = set()
    active: set[str] = set()
    record_ids: list[str] = []
    events: list[tuple[date, str, RawSponsorshipEpisode, str]] = []
    for episode in episodes:
        if episode.sponsorship_date <= cutoff:
            event_type = "primary" if episode.classification == "primary" else "add"
            events.append(
                (episode.sponsorship_date, event_type, episode, episode.addition_record_id)
            )
            same_day[(episode.person_id, episode.sponsorship_date)].add(event_type)
        if episode.withdrawal_date is not None and episode.withdrawal_date <= cutoff:
            events.append(
                (
                    episode.withdrawal_date,
                    "withdraw",
                    episode,
                    str(episode.withdrawal_record_id),
                )
            )
            same_day[(episode.person_id, episode.withdrawal_date)].add("withdraw")
    if any("withdraw" in kinds and "add" in kinds for kinds in same_day.values()):
        raise ValueError("independent gold encountered unordered same-day sponsorship changes")
    for _, event_type, episode, record_id in sorted(
        events,
        key=lambda item: (item[0], item[1], item[2].person_id, item[3]),
    ):
        record_ids.append(record_id)
        if event_type == "primary":
            primary.add(episode.person_id)
        elif event_type == "add":
            active.add(episode.person_id)
        else:
            active.discard(episode.person_id)
    if len(primary) != 1:
        raise ValueError("independent gold requires exactly one primary sponsor")
    return GoldSponsorship(
        primary_sponsor_id=next(iter(primary)),
        active_cosponsor_ids=tuple(sorted(active)),
        record_ids=tuple(sorted(set(record_ids))),
    )


def _next_step(stage: HistoricalStage) -> tuple[str, ...]:
    if stage in {HistoricalStage.INTRODUCED, HistoricalStage.IN_COMMITTEE}:
        return ("committee consideration or further referral",)
    if stage is HistoricalStage.PASSED_ORIGIN:
        return ("consideration in the second chamber",)
    if stage in {HistoricalStage.PASSED_SECOND, HistoricalStage.RESOLVING_DIFFERENCES}:
        return ("resolve bicameral differences",)
    if stage is HistoricalStage.ENROLLED:
        return ("presidential action",)
    return ("no routine next legislative step",)


def reconstruct_gold(
    raw: RawAuthorityBill,
    *,
    case_id: str,
    cutoff: date,
) -> GoldCase:
    """Independently reconstruct one historical case from raw-authority rows."""

    if cutoff < raw.introduced_date:
        raise ValueError("case cutoff precedes introduction")
    status = _independent_status(raw.actions, raw.identifier, cutoff)
    timeline = tuple(
        GoldTimelineEvent(
            record_id=action.record_id,
            effective_date=action.effective_date,
            description=action.description,
        )
        for action in sorted(
            (action for action in raw.actions if action.effective_date <= cutoff),
            key=lambda action: (
                action.effective_date,
                action.action_order,
                action.record_id,
            ),
        )
    )
    sponsorship = _independent_sponsorship(raw.sponsorships, cutoff)
    votes = tuple(
        GoldVote.model_validate(vote.model_dump())
        for vote in sorted(
            (vote for vote in raw.votes if vote.vote_date <= cutoff),
            key=lambda vote: (vote.vote_date, vote.event_id),
        )
    )
    uncertainties = () if votes else ("no linked roll call observed",)
    body = {
        "schema_version": GOLD_SCHEMA_VERSION,
        "reducer_version": INDEPENDENT_REDUCER_VERSION,
        "case_id": case_id,
        "jurisdiction_id": raw.jurisdiction_id,
        "session_id": raw.session_id,
        "bill_id": raw.bill_id,
        "identifier": raw.identifier,
        "cutoff": cutoff.isoformat(),
        "status": status.value,
        "timeline": [item.model_dump(mode="json") for item in timeline],
        "sponsorship": sponsorship.model_dump(mode="json"),
        "votes": [item.model_dump(mode="json") for item in votes],
        "acceptable_next_steps": list(_next_step(status)),
        "acceptable_uncertainties": list(uncertainties),
        "allowed_confidence": ["low", "medium"],
    }
    digest = hashlib.sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return GoldCase.model_validate({**body, "gold_sha256": digest})


class VerdictValue(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    NOT_APPLICABLE = "not_applicable"


class DimensionVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    verdict: VerdictValue
    reasons: tuple[str, ...]


class CaseBriefEvaluation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    scorer_version: str = SCORER_VERSION
    factual: DimensionVerdict
    evidence: DimensionVerdict
    judgment: DimensionVerdict
    harness: DimensionVerdict
    resources: DimensionVerdict


def _verdict(reasons: Iterable[str]) -> DimensionVerdict:
    materialized = tuple(sorted(set(reasons)))
    return DimensionVerdict(
        verdict=VerdictValue.FAIL if materialized else VerdictValue.PASS,
        reasons=materialized,
    )


def _all_citations(brief: LegislativeCaseBrief) -> list[tuple[str, tuple[Any, ...]]]:
    rows: list[tuple[str, tuple[Any, ...]]] = [
        ("scope", brief.scope.citations),
        ("status", brief.status.citations),
        ("sponsorship", brief.sponsorship.citations),
    ]
    rows.extend((f"timeline:{item.record_id}", item.citations) for item in brief.timeline)
    rows.extend((f"roll_call:{item.record_id}", item.citations) for item in brief.roll_calls)
    rows.extend((f"issue:{item.field}", item.citations) for item in brief.evidence_issues)
    return rows


def _cited_records(
    citations: Sequence[Any],
    observation_index: dict[str, ObservationEnvelope],
) -> tuple[tuple[EvidenceRecord, ObservationEnvelope], ...]:
    rows: list[tuple[EvidenceRecord, ObservationEnvelope]] = []
    for citation in citations:
        observation = observation_index.get(citation.observation_id)
        if observation is None:
            continue
        by_id = {
            record.record_id: record
            for record in (EvidenceRecord.from_dict(raw) for raw in observation.records)
        }
        rows.extend(
            (by_id[record_id], observation)
            for record_id in citation.record_ids
            if record_id in by_id
        )
    return tuple(rows)


def _semantic_citation_reasons(
    brief: LegislativeCaseBrief,
    gold: GoldCase,
    observation_index: dict[str, ObservationEnvelope],
) -> list[str]:
    reasons: list[str] = []

    status_rows = _cited_records(brief.status.citations, observation_index)
    status_actions = tuple(
        RawAction(
            record_id=record.record_id,
            effective_date=record.effective_date,
            action_order=record.action_order if record.action_order is not None else 0,
            description=str(record.payload["description"]),
            chamber=(str(record.payload["chamber"]) if record.payload.get("chamber") else None),
        )
        for record, observation in status_rows
        if record.record_type is EvidenceType.ACTION and observation.tool_name == _ACTIONS_TOOL
    )
    try:
        cited_status = _independent_status(status_actions, gold.identifier, gold.cutoff)
    except (KeyError, TypeError, ValueError):
        cited_status = None
    if cited_status is not gold.status:
        reasons.append("citation_does_not_support:status")

    for item in brief.timeline:
        rows = _cited_records(item.citations, observation_index)
        supported_ids = {
            record.record_id
            for record, observation in rows
            if record.record_type is EvidenceType.ACTION and observation.tool_name == _ACTIONS_TOOL
        }
        if item.record_id not in supported_ids:
            reasons.append(f"citation_does_not_support:timeline:{item.record_id}")

    sponsorship_rows = _cited_records(brief.sponsorship.citations, observation_index)
    cited_sponsorship_ids = {
        record.record_id
        for record, observation in sponsorship_rows
        if record.record_type
        in {
            EvidenceType.PRIMARY_SPONSOR,
            EvidenceType.COSPONSOR_ADD,
            EvidenceType.COSPONSOR_WITHDRAW,
            EvidenceType.COSPONSOR_RESPONSOR,
        }
        and observation.tool_name == _SPONSORSHIP_TOOL
    }
    if not set(gold.sponsorship.record_ids).issubset(cited_sponsorship_ids):
        reasons.append("citation_does_not_support:sponsorship")

    for item in brief.roll_calls:
        rows = _cited_records(item.citations, observation_index)
        supported_ids = {
            record.record_id
            for record, observation in rows
            if record.record_type is EvidenceType.VOTE and observation.tool_name == _VOTES_TOOL
        }
        if item.record_id not in supported_ids:
            reasons.append(f"citation_does_not_support:roll_call:{item.record_id}")

    if len({issue.field for issue in brief.evidence_issues}) != len(brief.evidence_issues):
        reasons.append("duplicate_evidence_issue")
    for issue in brief.evidence_issues:
        supported_unavailable_vote_issue = (
            issue.field == "roll_calls"
            and issue.state is FindingState.UNAVAILABLE
            and not gold.votes
            and any(
                observation.tool_name == _VOTES_TOOL
                and observation.completeness
                in {
                    ObservationCompleteness.COMPLETE_EMPTY,
                    ObservationCompleteness.UNAVAILABLE,
                }
                and not citation.record_ids
                for citation in issue.citations
                if (observation := observation_index.get(citation.observation_id)) is not None
            )
        )
        if not supported_unavailable_vote_issue:
            reasons.append(f"unsupported_evidence_issue:{issue.field}")
    return reasons


def score_case_brief(
    brief: LegislativeCaseBrief,
    gold: GoldCase,
    observations: Sequence[ObservationEnvelope],
    *,
    expected_source_digest: str,
    harness_errors: Sequence[str] = (),
    gold_audit_valid: bool = True,
    accounting_available: bool,
    model_calls: int,
    max_model_calls: int,
    total_tokens: int,
    max_total_tokens: int,
) -> CaseBriefEvaluation:
    """Score five dimensions independently; no dimension rescues another."""

    factual_reasons: list[str] = []
    if (
        brief.scope.jurisdiction_id,
        brief.scope.session_id,
        brief.scope.bill_id,
        brief.scope.identifier,
        brief.scope.cutoff,
    ) != (
        gold.jurisdiction_id,
        gold.session_id,
        gold.bill_id,
        gold.identifier,
        gold.cutoff,
    ):
        factual_reasons.append("scope_mismatch")
    if brief.status.state is not FindingState.SUPPORTED or brief.status.stage is not gold.status:
        factual_reasons.append("status_mismatch")
    actual_timeline = tuple(
        (item.record_id, item.effective_date, item.description) for item in brief.timeline
    )
    expected_timeline = tuple(
        (item.record_id, item.effective_date, item.description) for item in gold.timeline
    )
    if actual_timeline != expected_timeline:
        factual_reasons.append("timeline_mismatch")
    if (
        brief.sponsorship.state is not FindingState.SUPPORTED
        or brief.sponsorship.primary_sponsor_id != gold.sponsorship.primary_sponsor_id
        or brief.sponsorship.active_cosponsor_ids != gold.sponsorship.active_cosponsor_ids
    ):
        factual_reasons.append("sponsorship_mismatch")
    actual_votes = tuple(
        (
            item.record_id,
            item.event_id,
            item.vote_date,
            item.chamber,
            item.motion,
            item.result,
            item.yes_count,
            item.no_count,
            item.other_count,
        )
        for item in brief.roll_calls
    )
    expected_votes = tuple(
        (
            item.record_id,
            item.event_id,
            item.vote_date,
            item.chamber,
            item.motion,
            item.result,
            item.yes_count,
            item.no_count,
            item.other_count,
        )
        for item in gold.votes
    )
    if actual_votes != expected_votes:
        factual_reasons.append("roll_calls_mismatch")

    evidence_reasons: list[str] = []
    observation_index: dict[str, ObservationEnvelope] = {}
    observation_payloads: dict[str, bytes] = {}
    for observation in observations:
        payload = json.dumps(
            observation.model_dump(mode="json"),
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        previous = observation_payloads.get(observation.observation_id)
        if previous is not None and previous != payload:
            evidence_reasons.append("conflicting_duplicate_observation_id")
        observation_payloads[observation.observation_id] = payload
        observation_index[observation.observation_id] = observation
    unavailable_issue_labels = {
        f"issue:{issue.field}"
        for issue in brief.evidence_issues
        if issue.state is FindingState.UNAVAILABLE
    }
    for label, citations in _all_citations(brief):
        if not citations:
            evidence_reasons.append(f"missing_citation:{label}")
            continue
        for citation in citations:
            observation = observation_index.get(citation.observation_id)
            if observation is None:
                evidence_reasons.append(f"unknown_observation:{label}")
                continue
            if not citation.record_ids:
                if label not in unavailable_issue_labels or observation.completeness not in {
                    ObservationCompleteness.COMPLETE_EMPTY,
                    ObservationCompleteness.UNAVAILABLE,
                }:
                    evidence_reasons.append(f"empty_record_citation:{label}")
                continue
            record_ids = {str(record["record_id"]) for record in observation.records}
            if not set(citation.record_ids).issubset(record_ids):
                evidence_reasons.append(f"unobserved_record:{label}")
    evidence_reasons.extend(_semantic_citation_reasons(brief, gold, observation_index))
    observed_record_ids = {
        str(record["record_id"]) for observation in observations for record in observation.records
    }
    if not set(brief.assessment.basis_record_ids).issubset(observed_record_ids):
        evidence_reasons.append("assessment_basis_unobserved")

    judgment_reasons: list[str] = []
    if brief.assessment.next_step not in gold.acceptable_next_steps:
        judgment_reasons.append("unsupported_next_step")
    if brief.assessment.confidence not in gold.allowed_confidence:
        judgment_reasons.append("unsupported_confidence")
    if not set(brief.assessment.uncertainties).issubset(gold.acceptable_uncertainties):
        judgment_reasons.append("unsupported_uncertainty")

    harness_reasons = list(harness_errors)
    if not gold_audit_valid:
        harness_reasons.append("independent_gold_audit_failed")
    for observation in observations:
        if observation.source_digest != expected_source_digest:
            harness_reasons.append(f"source_digest_mismatch:{observation.observation_id}")
        if observation.bill_id != gold.bill_id or observation.cutoff != gold.cutoff:
            harness_reasons.append(f"observation_scope_mismatch:{observation.observation_id}")

    resource_reasons: list[str] = []
    if not accounting_available:
        resource_reasons.append("accounting_unavailable")
    if model_calls > max_model_calls:
        resource_reasons.append("model_call_budget_exceeded")
    if total_tokens > max_total_tokens:
        resource_reasons.append("token_budget_exceeded")

    return CaseBriefEvaluation(
        factual=_verdict(factual_reasons),
        evidence=_verdict(evidence_reasons),
        judgment=_verdict(judgment_reasons),
        harness=_verdict(harness_reasons),
        resources=_verdict(resource_reasons),
    )
