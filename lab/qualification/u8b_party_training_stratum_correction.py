"""Retrospective Round-5 party training-stratum correction and successor builder."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import zipfile
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal

import psycopg2
from pydantic import Field, model_validator

from lab.experiments.forensic_regrade import final_submit
from lab.harness import get_db_url
from lab.solvers import _map_submit_args

from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from .models import AuthorityModel
from .store import atomic_write
from .u8b_corrected_corpus_regrade import (
    U8BCorrectedCorpusRegrade,
    messages_to_trajectory,
)
from .u8b_corpus_authentication import U8BCorpusAuthentication

PREDECESSOR_RECORD_PATH = "lab/qualification/specs/u8b_corrected_corpus_regrade.json"
PREDECESSOR_CORPUS_PATH = "lab/runs/corpus_u8b_corrected.jsonl"
AUTHENTICATION_PATH = "lab/qualification/specs/u8b_corpus_authentication.json"
DOC_PATH = "docs/plans/2026-07-18-u8b-party-training-stratum-retrospective-correction.md"
MODULE_PATH = "lab/qualification/u8b_party_training_stratum_correction.py"
AUTHORITY_PATH = "lab/qualification/specs/u8b_party_training_stratum_correction_authority.json"
SUCCESSOR_RECORD_PATH = "lab/qualification/specs/u8b_party_training_stratum_successor.json"
SUCCESSOR_CORPUS_PATH = "lab/runs/corpus_u8b_corrected_v2.jsonl"
PORTABLE_PATH = "lab/qualification/portable/u8b_party_training_stratum_correction_v1.zip"

TARGETS = (
    ("party_at_vote_control", 200),
    ("party_at_vote_switcher", 200),
    ("party_at_vote_refusal", 100),
)
PARTY_TEMPLATE = "lift.party_at_vote"
FROZEN_SOURCE_SNAPSHOT_SHA256 = (
    "0006985c03080a9743961a01c67665096537cd1275198b7203e2f8f350570316"
)
FROZEN_SOURCE_COUNTS = (
    ("person", 7),
    ("person_vote", 26974),
    ("represented_party_span", 67),
)

ARCHIVE_MEMBERS = (
    "source_snapshot.jsonl",
    "decisions.jsonl",
    "corrected_corpus_v2.jsonl",
    "manifest.json",
)


def _jsonable(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value


def _jsonl(rows: list[dict[str, Any]]) -> bytes:
    return b"".join(canonical_json_bytes(_jsonable(row)) + b"\n" for row in rows)


def _parse_party_identity(row: dict[str, Any]) -> tuple[str, str, str]:
    instance_id = str(row["key"][0])
    parts = instance_id.split(":")
    if len(parts) < 3:
        raise ValueError("party row instance ID is malformed")
    kind, event_id, person_id = parts[-3:]
    if kind not in {"control", "switcher"}:
        raise ValueError(f"party answerable has unknown declared kind: {kind}")
    return kind, event_id, person_id


def _party_rows(corpus_bytes: bytes) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in corpus_bytes.splitlines()
        if line.strip() and json.loads(line).get("template_id") == PARTY_TEMPLATE
    ]


def _target_people(corpus_bytes: bytes) -> tuple[str, ...]:
    people: set[str] = set()
    for row in _party_rows(corpus_bytes):
        if row.get("reason") != "refusal_correct":
            people.add(_parse_party_identity(row)[2])
    return tuple(sorted(people))


def query_source_snapshot(cur: Any, people: tuple[str, ...]) -> list[dict[str, Any]]:
    """Read every source relation that can affect the canonical classification."""

    if not people:
        raise ValueError("party correction has no answerable people")
    cur.execute(
        "SELECT id, name, party FROM people WHERE id=ANY(%s) ORDER BY id",
        (list(people),),
    )
    people_rows = [
        {
            "source_type": "person",
            "person_id": person_id,
            "name": name,
            "stale_people_party": party,
        }
        for person_id, name, party in cur.fetchall()
    ]
    cur.execute(
        "SELECT person_id, start_date, end_date, party FROM person_party_spans "
        "WHERE person_id=ANY(%s) "
        "ORDER BY person_id, end_date, start_date, party",
        (list(people),),
    )
    span_rows = [
        {
            "source_type": "represented_party_span",
            "person_id": person_id,
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "party": party,
        }
        for person_id, start_date, end_date, party in cur.fetchall()
    ]
    cur.execute(
        "SELECT vr.person_id, vr.vote_event_id, ve.vote_date, ve.chamber "
        "FROM vote_records vr JOIN vote_events ve ON ve.id=vr.vote_event_id "
        "WHERE vr.person_id=ANY(%s) AND ve.vote_date IS NOT NULL "
        "ORDER BY vr.person_id, ve.vote_date, vr.vote_event_id",
        (list(people),),
    )
    vote_rows = [
        {
            "source_type": "person_vote",
            "person_id": person_id,
            "vote_event_id": event_id,
            "vote_date": vote_date.isoformat(),
            "vote_year": vote_date.year,
            "chamber": chamber,
        }
        for person_id, event_id, vote_date, chamber in cur.fetchall()
    ]
    rows = people_rows + span_rows + vote_rows
    observed = {row["person_id"] for row in people_rows}
    if observed != set(people):
        raise ValueError("party correction people universe is incomplete")
    return rows


def source_counts(rows: list[dict[str, Any]]) -> tuple[tuple[str, int], ...]:
    counts: dict[str, int] = defaultdict(int)
    for row in rows:
        counts[str(row["source_type"])] += 1
    return tuple(sorted(counts.items()))


class ClassificationEvidence(AuthorityModel):
    person_id: str
    vote_event_id: str
    vote_date: str | None
    vote_year: int | None
    stale_people_party: str | None
    asof_parties: tuple[str, ...]
    terminal_parties: tuple[str, ...]
    terminal_end_date: str | None
    uniquely_resolved_year_parties: tuple[str, ...]
    switch_year: bool
    canonical_kind: Literal["control", "switcher"] | None
    exclusion_reason: str | None


def classify_party_fact(
    *,
    person_id: str,
    vote_event_id: str,
    source_rows: list[dict[str, Any]],
) -> ClassificationEvidence:
    people = {
        row["person_id"]: row
        for row in source_rows
        if row.get("source_type") == "person"
    }
    spans = [
        row
        for row in source_rows
        if row.get("source_type") == "represented_party_span"
        and row.get("person_id") == person_id
    ]
    votes = [
        row
        for row in source_rows
        if row.get("source_type") == "person_vote" and row.get("person_id") == person_id
    ]
    target = [row for row in votes if row.get("vote_event_id") == vote_event_id]
    if len(target) != 1:
        return ClassificationEvidence(
            person_id=person_id,
            vote_event_id=vote_event_id,
            vote_date=None,
            vote_year=None,
            stale_people_party=people.get(person_id, {}).get("stale_people_party"),
            asof_parties=(), terminal_parties=(), terminal_end_date=None,
            uniquely_resolved_year_parties=(), switch_year=False,
            canonical_kind=None, exclusion_reason="target_vote_missing_or_ambiguous",
        )
    vote_date = target[0]["vote_date"]
    vote_year = int(target[0]["vote_year"])
    asof = tuple(sorted({
        row["party"]
        for row in spans
        if row["start_date"] <= vote_date < row["end_date"]
    }))
    terminal_end = max((row["end_date"] for row in spans), default=None)
    terminal = tuple(sorted({
        row["party"] for row in spans if row["end_date"] == terminal_end
    })) if terminal_end else ()
    year_parties: set[str] = set()
    for vote in votes:
        if int(vote["vote_year"]) != vote_year:
            continue
        resolved = {
            row["party"]
            for row in spans
            if row["start_date"] <= vote["vote_date"] < row["end_date"]
        }
        if len(resolved) == 1:
            year_parties.update(resolved)
    switch_year = len(year_parties) > 1
    reason = None
    kind: Literal["control", "switcher"] | None = None
    if len(asof) != 1:
        reason = "missing_asof_span" if not asof else "ambiguous_asof_span"
    elif len(terminal) != 1:
        reason = "missing_terminal_party" if not terminal else "ambiguous_terminal_party"
    elif asof[0] == terminal[0]:
        kind = "control"
    elif switch_year:
        kind = "switcher"
    else:
        reason = "asof_differs_from_terminal_outside_switch_year"
    return ClassificationEvidence(
        person_id=person_id,
        vote_event_id=vote_event_id,
        vote_date=vote_date,
        vote_year=vote_year,
        stale_people_party=people.get(person_id, {}).get("stale_people_party"),
        asof_parties=asof,
        terminal_parties=terminal,
        terminal_end_date=terminal_end,
        uniquely_resolved_year_parties=tuple(sorted(year_parties)),
        switch_year=switch_year,
        canonical_kind=kind,
        exclusion_reason=reason,
    )


class PartyTrainingCorrectionAuthority(AuthorityModel):
    schema_version: Literal["u8b-party-training-correction-authority/v1"] = (
        "u8b-party-training-correction-authority/v1"
    )
    predecessor_record_path: Literal[PREDECESSOR_RECORD_PATH] = PREDECESSOR_RECORD_PATH
    predecessor_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    predecessor_record_identity: str = Field(pattern=r"^[0-9a-f]{64}$")
    predecessor_corpus_path: Literal[PREDECESSOR_CORPUS_PATH] = PREDECESSOR_CORPUS_PATH
    predecessor_corpus_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    authentication_path: Literal[AUTHENTICATION_PATH] = AUTHENTICATION_PATH
    authentication_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    authenticated_party_source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    doc_path: Literal[DOC_PATH] = DOC_PATH
    doc_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    module_path: Literal[MODULE_PATH] = MODULE_PATH
    module_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    frozen_source_snapshot_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    frozen_source_counts: tuple[tuple[str, int], ...]
    classification_status: Literal["RETROSPECTIVE/OBSERVED_BEFORE_COMMIT"] = (
        "RETROSPECTIVE/OBSERVED_BEFORE_COMMIT"
    )
    output_counts_preregistered: Literal[False] = False
    rule_frozen_before_new_training_or_candidate_outcome: Literal[True] = True
    asof_rule: Literal["unique_party_span_covering_vote_date"] = (
        "unique_party_span_covering_vote_date"
    )
    terminal_rule: Literal["unique_party_among_spans_with_maximal_end_date"] = (
        "unique_party_among_spans_with_maximal_end_date"
    )
    switch_year_rule: Literal[
        "more_than_one_distinct_uniquely_resolved_asof_party_for_person_year"
    ] = "more_than_one_distinct_uniquely_resolved_asof_party_for_person_year"
    targets: tuple[tuple[str, int], ...] = TARGETS
    non_party_rows_preserved_exactly: Literal[True] = True
    refusal_rows_preserved_exactly: Literal[True] = True
    old_corpus_remains_conservative_exposure_superset: Literal[True] = True
    future_topups_require_prospective_selection_veto_and_reaudit: Literal[True] = True
    successor_generated: Literal[False] = False
    model_outcomes_observed: Literal[False] = False
    provider_calls: Literal[0] = 0
    model_calls: Literal[0] = 0
    training_calls: Literal[0] = 0
    actual_cost_usd: Literal["0.00"] = "0.00"
    status: Literal["AUTHORITY_FROZEN/NO_SUCCESSOR"] = "AUTHORITY_FROZEN/NO_SUCCESSOR"
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> "PartyTrainingCorrectionAuthority":
        expected = sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
        if self.record_sha256 != expected:
            raise ValueError("party training correction authority digest differs")
        return self


def build_authority(repo: Path) -> PartyTrainingCorrectionAuthority:
    repo = repo.resolve()
    predecessor_bytes = (repo / PREDECESSOR_RECORD_PATH).read_bytes()
    predecessor = U8BCorrectedCorpusRegrade.model_validate_json(predecessor_bytes)
    corpus_bytes = (repo / PREDECESSOR_CORPUS_PATH).read_bytes()
    authentication_bytes = (repo / AUTHENTICATION_PATH).read_bytes()
    authentication = U8BCorpusAuthentication.model_validate_json(authentication_bytes)
    party_source = next(
        item for item in authentication.corpora if item.source_id == "r5dist0-party-at-vote"
    )
    values = {
        "predecessor_record_sha256": sha256_bytes(predecessor_bytes),
        "predecessor_record_identity": predecessor.record_sha256,
        "predecessor_corpus_sha256": sha256_bytes(corpus_bytes),
        "authentication_sha256": sha256_bytes(authentication_bytes),
        "authenticated_party_source_sha256": party_source.identities.file_sha256,
        "doc_sha256": sha256_bytes((repo / DOC_PATH).read_bytes()),
        "module_sha256": sha256_bytes((repo / MODULE_PATH).read_bytes()),
        "frozen_source_snapshot_sha256": FROZEN_SOURCE_SNAPSHOT_SHA256,
        "frozen_source_counts": FROZEN_SOURCE_COUNTS,
    }
    draft = PartyTrainingCorrectionAuthority.model_construct(**values, record_sha256="0" * 64)
    payload = draft.model_dump(mode="python", exclude={"record_sha256"})
    return PartyTrainingCorrectionAuthority(**payload, record_sha256=sha256_digest(payload))


class PartyDecision(AuthorityModel):
    predecessor_row_index: int = Field(ge=0)
    predecessor_instance_id: str
    predecessor_row_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    declared_kind: str
    evidence: ClassificationEvidence | None
    submitted_party: str | None
    action: Literal["preserve_refusal", "retain", "reclassify", "exclude"]
    successor_kind: Literal["control", "switcher", "refusal"] | None
    reason: str
    successor_instance_id: str | None
    successor_row_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class StratumResult(AuthorityModel):
    stratum: str
    target_rows: int
    retained_rows: int
    shortfall_rows: int


class PartyTrainingSuccessorManifest(AuthorityModel):
    schema_version: Literal["u8b-party-training-successor-portable/v1"] = (
        "u8b-party-training-successor-portable/v1"
    )
    authority_commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    authority_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    predecessor_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    predecessor_corpus_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_snapshot_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    decisions_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    corrected_corpus_v2_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    predecessor_rows: int
    successor_rows: int
    successor_n_tokens: int = Field(ge=0)
    non_party_rows: int
    refusal_rows: int
    excluded_party_rows: int
    reclassified_control_to_switcher: int
    reclassified_switcher_to_control: int
    strata: tuple[StratumResult, ...]
    total_future_topup_rows: int
    provider_calls: Literal[0] = 0
    model_calls: Literal[0] = 0
    training_calls: Literal[0] = 0
    actual_cost_usd: Literal["0.00"] = "0.00"


class PartyTrainingSuccessor(AuthorityModel):
    schema_version: Literal["u8b-party-training-successor/v1"] = (
        "u8b-party-training-successor/v1"
    )
    authority_path: Literal[AUTHORITY_PATH] = AUTHORITY_PATH
    authority_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    authority_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    authority_commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    predecessor_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    predecessor_corpus_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    portable_path: Literal[PORTABLE_PATH] = PORTABLE_PATH
    portable_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    corrected_corpus_v2_path: Literal[SUCCESSOR_CORPUS_PATH] = SUCCESSOR_CORPUS_PATH
    corrected_corpus_v2_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_snapshot_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    decisions_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    predecessor_rows: int
    successor_rows: int
    successor_n_tokens: int = Field(ge=0)
    non_party_rows_preserved: int
    refusal_rows_preserved: int
    excluded_party_rows: int
    reclassified_control_to_switcher: int
    reclassified_switcher_to_control: int
    strata: tuple[StratumResult, ...]
    total_future_topup_rows: int
    old_corpus_remains_conservative_exposure_superset: Literal[True] = True
    model_outcomes_observed: Literal[False] = False
    provider_calls: Literal[0] = 0
    model_calls: Literal[0] = 0
    training_calls: Literal[0] = 0
    actual_cost_usd: Literal["0.00"] = "0.00"
    status: Literal["COMPLETE/RETROSPECTIVE_PARTY_CORRECTION/LOCAL_ONLY"] = (
        "COMPLETE/RETROSPECTIVE_PARTY_CORRECTION/LOCAL_ONLY"
    )
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> "PartyTrainingSuccessor":
        if self.successor_rows != self.non_party_rows_preserved + sum(
            item.retained_rows for item in self.strata
        ):
            raise ValueError("successor corpus accounting differs")
        expected = sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
        if self.record_sha256 != expected:
            raise ValueError("party training successor digest differs")
        return self


def _authority_commit(repo: Path) -> str:
    commit = subprocess.run(
        ["git", "log", "-1", "--format=%H", "--", AUTHORITY_PATH],
        cwd=repo, check=True, capture_output=True, text=True,
    ).stdout.strip()
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("party training correction authority is not committed")
    for relative in (AUTHORITY_PATH, DOC_PATH, MODULE_PATH):
        actual = subprocess.run(
            ["git", "show", f"{commit}:{relative}"], cwd=repo,
            check=True, capture_output=True,
        ).stdout
        if actual != (repo / relative).read_bytes():
            raise ValueError(f"party training authority differs from commit: {relative}")
    return commit


def _submitted_party(row: dict[str, Any]) -> str | None:
    args = final_submit(messages_to_trajectory(row["messages"]))
    if args is None:
        return None
    value = _map_submit_args(dict(args), grader="set_match", template_id=PARTY_TEMPLATE)
    if isinstance(value, set) and len(value) == 1:
        return str(next(iter(value)))
    if isinstance(value, (list, tuple)) and len(value) == 1:
        return str(value[0])
    return None


def _replace_kind(instance_id: str, old: str, new: str) -> str:
    marker = f":{old}:"
    if instance_id.count(marker) != 1:
        raise ValueError("party instance ID kind marker is not unique")
    return instance_id.replace(marker, f":{new}:", 1)


@dataclass(frozen=True)
class SuccessorTransform:
    """Complete deterministic result of applying the frozen rule to a predecessor."""

    successor_rows: list[dict[str, Any]]
    decisions: tuple[PartyDecision, ...]
    non_party_rows: int
    refusal_rows: int
    excluded_party_rows: int
    reclassified_control_to_switcher: int
    reclassified_switcher_to_control: int
    strata: tuple[StratumResult, ...]
    successor_n_tokens: int


def derive_successor_transform(
    predecessor_rows: list[dict[str, Any]],
    source_rows: list[dict[str, Any]],
) -> SuccessorTransform:
    """Pure transform used identically by materialization and verification."""

    successor_rows: list[dict[str, Any]] = []
    decisions: list[PartyDecision] = []
    counts: dict[str, int] = defaultdict(int)
    non_party = refusals = excluded = control_to_switcher = switcher_to_control = 0
    for row_index, row in enumerate(predecessor_rows):
        if row.get("template_id") != PARTY_TEMPLATE:
            successor_rows.append(row)
            non_party += 1
            continue
        instance_id = str(row["key"][0])
        row_hash = sha256_digest(row)
        if row.get("reason") == "refusal_correct":
            successor_rows.append(row)
            refusals += 1
            counts["party_at_vote_refusal"] += 1
            decisions.append(PartyDecision(
                predecessor_row_index=row_index,
                predecessor_instance_id=instance_id,
                predecessor_row_sha256=row_hash,
                declared_kind="refusal", evidence=None, submitted_party=None,
                action="preserve_refusal", successor_kind="refusal",
                reason="refusal_row_preserved_exactly", successor_instance_id=instance_id,
                successor_row_sha256=row_hash,
            ))
            continue
        declared, event_id, person_id = _parse_party_identity(row)
        evidence = classify_party_fact(
            person_id=person_id, vote_event_id=event_id, source_rows=source_rows
        )
        submitted = _submitted_party(row)
        canonical = evidence.canonical_kind
        reason = evidence.exclusion_reason
        if canonical is not None and submitted != evidence.asof_parties[0]:
            canonical = None
            reason = "submitted_party_differs_from_canonical_asof"
        if canonical is None:
            excluded += 1
            decisions.append(PartyDecision(
                predecessor_row_index=row_index,
                predecessor_instance_id=instance_id,
                predecessor_row_sha256=row_hash,
                declared_kind=declared, evidence=evidence, submitted_party=submitted,
                action="exclude", successor_kind=None,
                reason=reason or "canonical_classification_excluded",
                successor_instance_id=None, successor_row_sha256=None,
            ))
            continue
        successor = row
        action: Literal["retain", "reclassify"] = "retain"
        successor_id = instance_id
        if canonical != declared:
            action = "reclassify"
            successor_id = _replace_kind(instance_id, declared, canonical)
            successor = {**row, "key": [successor_id, *list(row["key"])[1:]]}
            if declared == "control":
                control_to_switcher += 1
            else:
                switcher_to_control += 1
        successor_rows.append(successor)
        counts[f"party_at_vote_{canonical}"] += 1
        decisions.append(PartyDecision(
            predecessor_row_index=row_index,
            predecessor_instance_id=instance_id,
            predecessor_row_sha256=row_hash,
            declared_kind=declared, evidence=evidence, submitted_party=submitted,
            action=action, successor_kind=canonical,
            reason="canonical_rule_retained" if action == "retain" else "canonical_rule_reclassified",
            successor_instance_id=successor_id,
            successor_row_sha256=sha256_digest(successor),
        ))
    strata = tuple(
        StratumResult(
            stratum=stratum,
            target_rows=target,
            retained_rows=counts[stratum],
            shortfall_rows=max(0, target - counts[stratum]),
        )
        for stratum, target in TARGETS
    )
    try:
        successor_n_tokens = sum(int(row["n_tokens"]) for row in successor_rows)
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("successor row has invalid n_tokens") from exc
    return SuccessorTransform(
        successor_rows=successor_rows,
        decisions=tuple(decisions),
        non_party_rows=non_party,
        refusal_rows=refusals,
        excluded_party_rows=excluded,
        reclassified_control_to_switcher=control_to_switcher,
        reclassified_switcher_to_control=switcher_to_control,
        strata=strata,
        successor_n_tokens=successor_n_tokens,
    )


def verify_transform_outputs(
    expected: SuccessorTransform,
    *,
    decisions: tuple[PartyDecision, ...],
    successor_rows: list[dict[str, Any]],
) -> None:
    """Reject any semantic or ordering mutation in either transform output."""

    if decisions != expected.decisions:
        raise ValueError("party decision ledger differs from deterministic transform")
    if successor_rows != expected.successor_rows:
        raise ValueError("successor corpus differs from deterministic transform")


def build_successor_manifest(
    *,
    authority: PartyTrainingCorrectionAuthority,
    authority_commit_sha: str,
    predecessor_record_bytes: bytes,
    predecessor_corpus_bytes: bytes,
    source_payload: bytes,
    decisions_payload: bytes,
    corpus_payload: bytes,
    transform: SuccessorTransform,
    total_future_topup_rows: int,
) -> PartyTrainingSuccessorManifest:
    """Reconstruct every portable-manifest field from bound inputs."""

    predecessor_rows = [
        line for line in predecessor_corpus_bytes.splitlines() if line.strip()
    ]
    return PartyTrainingSuccessorManifest(
        authority_commit_sha=authority_commit_sha,
        authority_record_sha256=authority.record_sha256,
        predecessor_record_sha256=sha256_bytes(predecessor_record_bytes),
        predecessor_corpus_sha256=sha256_bytes(predecessor_corpus_bytes),
        source_snapshot_sha256=sha256_bytes(source_payload),
        decisions_sha256=sha256_bytes(decisions_payload),
        corrected_corpus_v2_sha256=sha256_bytes(corpus_payload),
        predecessor_rows=len(predecessor_rows),
        successor_rows=len(transform.successor_rows),
        successor_n_tokens=transform.successor_n_tokens,
        non_party_rows=transform.non_party_rows,
        refusal_rows=transform.refusal_rows,
        excluded_party_rows=transform.excluded_party_rows,
        reclassified_control_to_switcher=transform.reclassified_control_to_switcher,
        reclassified_switcher_to_control=transform.reclassified_switcher_to_control,
        strata=transform.strata,
        total_future_topup_rows=total_future_topup_rows,
    )


def verify_manifest_exact(
    actual: PartyTrainingSuccessorManifest,
    expected: PartyTrainingSuccessorManifest,
) -> None:
    if actual != expected:
        raise ValueError("party training manifest differs from exact reconstruction")


def _write_archive(path: Path, members: dict[str, bytes]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name in ARCHIVE_MEMBERS:
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, members[name], compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)


def build_successor(repo: Path) -> PartyTrainingSuccessor:
    repo = repo.resolve()
    authority_bytes = (repo / AUTHORITY_PATH).read_bytes()
    authority = PartyTrainingCorrectionAuthority.model_validate_json(authority_bytes)
    if build_authority(repo) != authority:
        raise ValueError("party training authority does not rebuild")
    commit = _authority_commit(repo)
    predecessor_bytes = (repo / PREDECESSOR_CORPUS_PATH).read_bytes()
    predecessor_rows = [json.loads(line) for line in predecessor_bytes.splitlines()]
    people = _target_people(predecessor_bytes)
    conn = psycopg2.connect(get_db_url())
    try:
        conn.set_session(readonly=True, isolation_level="REPEATABLE READ", autocommit=False)
        source_rows = query_source_snapshot(conn.cursor(), people)
        conn.rollback()
    finally:
        conn.close()
    source_payload = _jsonl(source_rows)
    if sha256_bytes(source_payload) != authority.frozen_source_snapshot_sha256:
        raise ValueError("live party source differs from frozen correction authority")
    if source_counts(source_rows) != authority.frozen_source_counts:
        raise ValueError("live party source counts differ from frozen correction authority")

    transform = derive_successor_transform(predecessor_rows, source_rows)
    predecessor_record = U8BCorrectedCorpusRegrade.model_validate_json(
        (repo / PREDECESSOR_RECORD_PATH).read_bytes()
    )
    non_party_shortfalls = sum(
        item.shortfall_rows for item in predecessor_record.strata
        if not item.stratum.startswith("party_at_vote_")
    )
    total_topups = non_party_shortfalls + sum(
        item.shortfall_rows for item in transform.strata
    )
    decisions_payload = _jsonl(
        [item.model_dump(mode="json") for item in transform.decisions]
    )
    corpus_payload = _jsonl(transform.successor_rows)
    predecessor_record_bytes = (repo / PREDECESSOR_RECORD_PATH).read_bytes()
    manifest = build_successor_manifest(
        authority=authority,
        authority_commit_sha=commit,
        predecessor_record_bytes=predecessor_record_bytes,
        predecessor_corpus_bytes=predecessor_bytes,
        source_payload=source_payload,
        decisions_payload=decisions_payload,
        corpus_payload=corpus_payload,
        transform=transform,
        total_future_topup_rows=total_topups,
    )
    members = {
        "source_snapshot.jsonl": source_payload,
        "decisions.jsonl": decisions_payload,
        "corrected_corpus_v2.jsonl": corpus_payload,
        "manifest.json": canonical_json_bytes(manifest),
    }
    _write_archive(repo / PORTABLE_PATH, members)
    atomic_write(repo / SUCCESSOR_CORPUS_PATH, corpus_payload)
    values = {
        "authority_sha256": sha256_bytes(authority_bytes),
        "authority_record_sha256": authority.record_sha256,
        "authority_commit_sha": commit,
        "predecessor_record_sha256": sha256_bytes(predecessor_record_bytes),
        "predecessor_corpus_sha256": sha256_bytes(predecessor_bytes),
        "portable_sha256": sha256_bytes((repo / PORTABLE_PATH).read_bytes()),
        "corrected_corpus_v2_sha256": sha256_bytes(corpus_payload),
        "source_snapshot_sha256": sha256_bytes(source_payload),
        "decisions_sha256": sha256_bytes(decisions_payload),
        "predecessor_rows": len(predecessor_rows),
        "successor_rows": len(transform.successor_rows),
        "successor_n_tokens": transform.successor_n_tokens,
        "non_party_rows_preserved": transform.non_party_rows,
        "refusal_rows_preserved": transform.refusal_rows,
        "excluded_party_rows": transform.excluded_party_rows,
        "reclassified_control_to_switcher": transform.reclassified_control_to_switcher,
        "reclassified_switcher_to_control": transform.reclassified_switcher_to_control,
        "strata": transform.strata, "total_future_topup_rows": total_topups,
    }
    draft = PartyTrainingSuccessor.model_construct(**values, record_sha256="0" * 64)
    payload = draft.model_dump(mode="python", exclude={"record_sha256"})
    record = PartyTrainingSuccessor(**payload, record_sha256=sha256_digest(payload))
    atomic_write(repo / SUCCESSOR_RECORD_PATH, canonical_json_bytes(record))
    return record


def load_verified_successor(repo: Path) -> PartyTrainingSuccessor:
    repo = repo.resolve()
    record_bytes = (repo / SUCCESSOR_RECORD_PATH).read_bytes()
    record = PartyTrainingSuccessor.model_validate_json(record_bytes)
    if canonical_json_bytes(record) != record_bytes:
        raise ValueError("party training successor record is not canonical")
    authority_bytes = (repo / AUTHORITY_PATH).read_bytes()
    authority = PartyTrainingCorrectionAuthority.model_validate_json(authority_bytes)
    if build_authority(repo) != authority:
        raise ValueError("party training correction authority binding differs")
    if _authority_commit(repo) != record.authority_commit_sha:
        raise ValueError("party training correction commit binding differs")
    if sha256_bytes(authority_bytes) != record.authority_sha256:
        raise ValueError("party training correction authority file differs")
    archive_path = repo / PORTABLE_PATH
    if sha256_bytes(archive_path.read_bytes()) != record.portable_sha256:
        raise ValueError("party training portable archive differs")
    with zipfile.ZipFile(archive_path) as archive:
        if tuple(sorted(archive.namelist())) != tuple(sorted(ARCHIVE_MEMBERS)):
            raise ValueError("party training archive member set differs")
        members = {name: archive.read(name) for name in ARCHIVE_MEMBERS}
    manifest = PartyTrainingSuccessorManifest.model_validate_json(members["manifest.json"])
    if canonical_json_bytes(manifest) != members["manifest.json"]:
        raise ValueError("party training manifest is not canonical")
    checks = {
        "source_snapshot.jsonl": record.source_snapshot_sha256,
        "decisions.jsonl": record.decisions_sha256,
        "corrected_corpus_v2.jsonl": record.corrected_corpus_v2_sha256,
    }
    for name, expected in checks.items():
        if sha256_bytes(members[name]) != expected:
            raise ValueError(f"party training archive member differs: {name}")
    if (repo / SUCCESSOR_CORPUS_PATH).read_bytes() != members["corrected_corpus_v2.jsonl"]:
        raise ValueError("external corrected corpus v2 differs from portable member")
    source_rows = [json.loads(line) for line in members["source_snapshot.jsonl"].splitlines()]
    if sha256_bytes(_jsonl(source_rows)) != authority.frozen_source_snapshot_sha256:
        raise ValueError("party training source snapshot differs from frozen authority")
    if source_counts(source_rows) != authority.frozen_source_counts:
        raise ValueError("party training source counts differ from frozen authority")
    predecessor = [
        json.loads(line) for line in (repo / PREDECESSOR_CORPUS_PATH).read_bytes().splitlines()
    ]
    successor = [json.loads(line) for line in members["corrected_corpus_v2.jsonl"].splitlines()]
    decisions = tuple(
        PartyDecision.model_validate_json(line)
        for line in members["decisions.jsonl"].splitlines()
    )
    if _jsonl([item.model_dump(mode="json") for item in decisions]) != members["decisions.jsonl"]:
        raise ValueError("party decision ledger is not canonical")
    transform = derive_successor_transform(predecessor, source_rows)
    verify_transform_outputs(
        transform, decisions=decisions, successor_rows=successor
    )
    if _jsonl(transform.successor_rows) != members["corrected_corpus_v2.jsonl"]:
        raise ValueError("party training successor corpus is not canonical")
    predecessor_record_bytes = (repo / PREDECESSOR_RECORD_PATH).read_bytes()
    predecessor_record = U8BCorrectedCorpusRegrade.model_validate_json(
        predecessor_record_bytes
    )
    non_party_shortfalls = sum(
        item.shortfall_rows for item in predecessor_record.strata
        if not item.stratum.startswith("party_at_vote_")
    )
    total_topups = non_party_shortfalls + sum(
        item.shortfall_rows for item in transform.strata
    )
    expected_manifest = build_successor_manifest(
        authority=authority,
        authority_commit_sha=record.authority_commit_sha,
        predecessor_record_bytes=predecessor_record_bytes,
        predecessor_corpus_bytes=(repo / PREDECESSOR_CORPUS_PATH).read_bytes(),
        source_payload=members["source_snapshot.jsonl"],
        decisions_payload=members["decisions.jsonl"],
        corpus_payload=members["corrected_corpus_v2.jsonl"],
        transform=transform,
        total_future_topup_rows=total_topups,
    )
    verify_manifest_exact(manifest, expected_manifest)
    expected_record_values = {
        "authority_sha256": sha256_bytes(authority_bytes),
        "authority_record_sha256": authority.record_sha256,
        "authority_commit_sha": record.authority_commit_sha,
        "predecessor_record_sha256": sha256_bytes(predecessor_record_bytes),
        "predecessor_corpus_sha256": sha256_bytes(
            (repo / PREDECESSOR_CORPUS_PATH).read_bytes()
        ),
        "portable_sha256": sha256_bytes(archive_path.read_bytes()),
        "corrected_corpus_v2_sha256": sha256_bytes(
            members["corrected_corpus_v2.jsonl"]
        ),
        "source_snapshot_sha256": sha256_bytes(members["source_snapshot.jsonl"]),
        "decisions_sha256": sha256_bytes(members["decisions.jsonl"]),
        "predecessor_rows": len(predecessor),
        "successor_rows": len(transform.successor_rows),
        "successor_n_tokens": transform.successor_n_tokens,
        "non_party_rows_preserved": transform.non_party_rows,
        "refusal_rows_preserved": transform.refusal_rows,
        "excluded_party_rows": transform.excluded_party_rows,
        "reclassified_control_to_switcher": transform.reclassified_control_to_switcher,
        "reclassified_switcher_to_control": transform.reclassified_switcher_to_control,
        "strata": transform.strata,
        "total_future_topup_rows": total_topups,
    }
    expected_draft = PartyTrainingSuccessor.model_construct(
        **expected_record_values, record_sha256="0" * 64
    )
    expected_payload = expected_draft.model_dump(
        mode="python", exclude={"record_sha256"}
    )
    expected_record = PartyTrainingSuccessor(
        **expected_payload, record_sha256=sha256_digest(expected_payload)
    )
    if record != expected_record:
        raise ValueError("party training successor record differs from reconstruction")
    return record


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--authority-output", type=Path, default=Path(AUTHORITY_PATH))
    parser.add_argument("--authority", action="store_true")
    parser.add_argument("--build", action="store_true")
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    if args.authority:
        authority = build_authority(args.repo)
        atomic_write(args.authority_output, canonical_json_bytes(authority))
        print(f"wrote {args.authority_output}: {authority.record_sha256}")
    elif args.build:
        record = build_successor(args.repo)
        print(f"{record.status}: {record.record_sha256}")
    elif args.verify:
        record = load_verified_successor(args.repo)
        print(f"{record.status}: {record.record_sha256}")
    else:
        parser.error("choose exactly one of --authority, --build, or --verify")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
