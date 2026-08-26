"""Append-only successor for the failed U8B Gate-1 top-up identity freeze."""

from __future__ import annotations

import argparse
import io
import re
import subprocess
import zipfile
from pathlib import Path
from typing import Any, Literal

import psycopg2
from pydantic import Field, model_validator

from lab.experiments.lift_instances import (
    CHAMBER,
    CONGRESS,
    TEMPLATE_LIFT_COVOTING,
    TEMPLATE_LIFT_PARTY,
    _apply_train_split,
    _covoting_118_prompt,
    _house_member_ids,
    _names,
    _pair_tags,
    _split_universe,
    _train_split_fields,
)
from lab.graders import REFUSAL
from lab.harness import Instance, get_db_url
from lab.templates import _COVOTING_ACTIVE_FLOOR

from . import u8b_topup_selection as parent
from .canonical import (
    canonical_json_bytes,
    sha256_bytes,
    sha256_digest,
    validate_canonical_bytes,
)
from .experiment_spec import (
    RuntimeDependencyContract,
    authenticate_runtime_dependency_contract,
    build_runtime_dependency_contract,
)
from .models import AuthorityModel
from .store import atomic_write

DOC_PATH = "docs/plans/2026-07-18-u8b-topup-selection-successor.md"
MODULE_PATH = "lab/qualification/u8b_topup_selection_successor.py"
FAILURE_PATH = "lab/qualification/specs/u8b_topup_selection_failure_v1.json"
AUTHORITY_PATH = "lab/qualification/specs/u8b_topup_selection_successor_authority.json"
FREEZE_PATH = "lab/qualification/specs/u8b_topup_identity_freeze_v2.json"
ARCHIVE_PATH = "lab/qualification/portable/u8b_topup_identity_freeze_v2.zip"

PARENT_AUTHORITY_PATH = parent.AUTHORITY_PATH
PARENT_FREEZE_PATH = parent.FREEZE_PATH
PARENT_ARCHIVE_PATH = parent.ARCHIVE_PATH
SEED = parent.SEED
ALGORITHM_VERSION = parent.ALGORITHM_VERSION
SPLIT = parent.SPLIT
TRAIN_SPLIT = parent.TRAIN_SPLIT
TARGETS = parent.TARGETS
SUPPORT_REQUESTS = parent.SUPPORT_REQUESTS
FAILED_STRATA = ("covoting_crossbody_empty", "party_at_vote_refusal")
PARENT_FAILURE_COUNTS = (
    ("covoting_answerable", 400, 397, 6),
    ("covoting_crossbody_empty", 100, 63, 74),
    ("pairwise2_answerable", 131, 130, 38),
    ("pairwise2_refusal", 32, 32, 10),
    ("party_at_vote_control", 100, 95, 20),
    ("party_at_vote_switcher", 100, 64, 11),
    ("party_at_vote_refusal", 50, 0, 3),
)
MISSING_EVENT_START = 7000
MISSING_EVENT_STOP = 8000
R6_MISSING_EVENT_START = 8000
SENATE_CHAMBER = "senate"
ARCHIVE_MEMBERS = parent.ARCHIVE_MEMBERS


class FailureStratumCount(AuthorityModel):
    stratum: str
    support_rows: int = Field(ge=0)
    eligible_rows: int = Field(ge=0)
    target_rows: int = Field(gt=0)


class ParentFailureRecord(AuthorityModel):
    schema_version: Literal["u8b-topup-selection-failure/v1"] = "u8b-topup-selection-failure/v1"
    failed_authority_path: Literal[PARENT_AUTHORITY_PATH] = PARENT_AUTHORITY_PATH
    failed_authority_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    failed_authority_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    failed_authority_commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    failed_implementation_commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    attempted_command: Literal["uv run python -m lab.qualification.u8b_topup_selection --build"] = (
        "uv run python -m lab.qualification.u8b_topup_selection --build"
    )
    hard_stop_message: Literal[
        "insufficient eligible top-up support for covoting_crossbody_empty: 63 < 74"
    ] = "insufficient eligible top-up support for covoting_crossbody_empty: 63 < 74"
    aggregate_counts: tuple[FailureStratumCount, ...]
    parent_freeze_absent: Literal[True] = True
    parent_archive_absent: Literal[True] = True
    identities_published: Literal[False] = False
    identities_retained: Literal[False] = False
    diagnostic_is_retrospective: Literal[True] = True
    seed_search_performed: Literal[False] = False
    provider_calls: Literal[0] = 0
    model_calls: Literal[0] = 0
    training_calls: Literal[0] = 0
    actual_cost_usd: Literal["0.00"] = "0.00"
    status: Literal["FAILED/NO_OUTPUT/NO_EXTERNAL_CALLS"] = "FAILED/NO_OUTPUT/NO_EXTERNAL_CALLS"
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> ParentFailureRecord:
        actual = tuple(
            (item.stratum, item.support_rows, item.eligible_rows, item.target_rows)
            for item in self.aggregate_counts
        )
        if actual != PARENT_FAILURE_COUNTS:
            raise ValueError("parent failure aggregate counts differ")
        expected = sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
        if self.record_sha256 != expected:
            raise ValueError("parent failure record digest differs")
        return self


class SuccessorAuthority(AuthorityModel):
    schema_version: Literal["u8b-topup-selection-successor-authority/v1"] = (
        "u8b-topup-selection-successor-authority/v1"
    )
    parent_authority_path: Literal[PARENT_AUTHORITY_PATH] = PARENT_AUTHORITY_PATH
    parent_authority_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    parent_authority_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    parent_authority_commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    parent_failure_path: Literal[FAILURE_PATH] = FAILURE_PATH
    parent_failure_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    parent_failure_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    doc_path: Literal[DOC_PATH] = DOC_PATH
    doc_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    module_path: Literal[MODULE_PATH] = MODULE_PATH
    module_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    implementation_closure: parent.TopupImplementationClosure
    source_snapshot_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_counts: tuple[parent.SourceCount, ...]
    seed: Literal[SEED] = SEED
    algorithm_version: Literal[ALGORITHM_VERSION] = ALGORITHM_VERSION
    split: Literal[SPLIT] = SPLIT
    train_split: Literal[TRAIN_SPLIT] = TRAIN_SPLIT
    support_requests: tuple[tuple[str, int], ...] = SUPPORT_REQUESTS
    targets: tuple[tuple[str, int], ...] = TARGETS
    failed_strata: tuple[str, str] = FAILED_STRATA
    preserved_parent_strata_rule: Literal["parent_support_unchanged_except_failed_strata"] = (
        "parent_support_unchanged_except_failed_strata"
    )
    crossbody_universe_rule: Literal[
        "complete_dev_train_active_house_x_proven_house_absent_active_senate"
    ] = "complete_dev_train_active_house_x_proven_house_absent_active_senate"
    party_refusal_universe_rule: Literal[
        "one_unique_7000_series_absent_event_per_sorted_dev_train_house_member"
    ] = "one_unique_7000_series_absent_event_per_sorted_dev_train_house_member"
    missing_event_start: Literal[MISSING_EVENT_START] = MISSING_EVENT_START
    missing_event_stop_exclusive: Literal[MISSING_EVENT_STOP] = MISSING_EVENT_STOP
    round6_missing_event_start: Literal[R6_MISSING_EVENT_START] = R6_MISSING_EVENT_START
    complete_vote_event_universe_bound: Literal[True] = True
    selection_member_overlap_is_hard_veto: Literal[True] = True
    all_parent_nonmember_overlap_vetoes_preserved: Literal[True] = True
    seed_search_permitted: Literal[False] = False
    observed_successor_support_counts_recorded: Literal[False] = False
    identities_materialized: Literal[False] = False
    policies: tuple[parent.TemplatePolicy, ...]
    provider_calls: Literal[0] = 0
    model_calls: Literal[0] = 0
    training_calls: Literal[0] = 0
    actual_cost_usd: Literal["0.00"] = "0.00"
    status: Literal["FROZEN/NO_IDENTITIES/NO_EXTERNAL_CALLS"] = (
        "FROZEN/NO_IDENTITIES/NO_EXTERNAL_CALLS"
    )
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> SuccessorAuthority:
        if self.targets != TARGETS or self.support_requests != SUPPORT_REQUESTS:
            raise ValueError("successor support requests or targets differ")
        if self.failed_strata != FAILED_STRATA:
            raise ValueError("successor failed strata differ")
        if self.missing_event_stop_exclusive > self.round6_missing_event_start:
            raise ValueError("training and Round 6 missing-event namespaces overlap")
        expected = sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
        if self.record_sha256 != expected:
            raise ValueError("successor authority digest differs")
        return self


class SuccessorFreezeRecord(AuthorityModel):
    schema_version: Literal["u8b-topup-identity-freeze/v2"] = "u8b-topup-identity-freeze/v2"
    authority_path: Literal[AUTHORITY_PATH] = AUTHORITY_PATH
    authority_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    authority_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    authority_commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    archive_path: Literal[ARCHIVE_PATH] = ARCHIVE_PATH
    archive_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_snapshot_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    support_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    decisions_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    selected_identities_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    selected_rows: Literal[162] = 162
    stratum_counts: tuple[parent.StratumCount, ...]
    complete_candidate_universes_verified: Literal[True] = True
    deterministic_overlap_reconstruction_passed: Literal[True] = True
    exact_policy_closure_bound: Literal[True] = True
    topup_generation_authorized: Literal[False] = False
    provider_calls: Literal[0] = 0
    model_calls: Literal[0] = 0
    training_calls: Literal[0] = 0
    actual_cost_usd: Literal["0.00"] = "0.00"
    status: Literal["FROZEN/VERIFIED/NO_EXTERNAL_CALLS"] = "FROZEN/VERIFIED/NO_EXTERNAL_CALLS"
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> SuccessorFreezeRecord:
        selected = tuple((item.stratum, item.selected_rows) for item in self.stratum_counts)
        if selected != TARGETS:
            raise ValueError("successor selected stratum accounting differs")
        expected = sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
        if self.record_sha256 != expected:
            raise ValueError("successor freeze digest differs")
        return self


def _git_path_commit(repo: Path, path: str) -> str:
    value = subprocess.run(
        ["git", "log", "-1", "--format=%H", "--", path],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    if not re.fullmatch(r"[0-9a-f]{40}", value):
        raise ValueError(f"path is not committed: {path}")
    return value


def _committed_bytes(repo: Path, commit: str, path: str) -> bytes:
    return subprocess.run(
        ["git", "show", f"{commit}:{path}"], cwd=repo, check=True, capture_output=True
    ).stdout


def build_failure_record(repo: Path) -> ParentFailureRecord:
    repo = repo.resolve()
    if (repo / PARENT_FREEZE_PATH).exists() or (repo / PARENT_ARCHIVE_PATH).exists():
        raise ValueError("parent freeze outputs unexpectedly exist")
    authority_bytes = (repo / PARENT_AUTHORITY_PATH).read_bytes()
    authority = validate_canonical_bytes(authority_bytes, parent.TopupSelectionAuthority)
    authority_commit = parent._authority_commit(repo, authority)
    counts = tuple(
        FailureStratumCount(
            stratum=stratum, support_rows=support, eligible_rows=eligible, target_rows=target
        )
        for stratum, support, eligible, target in PARENT_FAILURE_COUNTS
    )
    values = {
        "failed_authority_sha256": sha256_bytes(authority_bytes),
        "failed_authority_record_sha256": authority.record_sha256,
        "failed_authority_commit_sha": authority_commit,
        "failed_implementation_commit_sha": (
            authority.implementation_closure.implementation_commit_sha
        ),
        "aggregate_counts": counts,
    }
    draft = ParentFailureRecord.model_construct(**values, record_sha256="0" * 64)
    payload = draft.model_dump(mode="python", exclude={"record_sha256"})
    return ParentFailureRecord(**payload, record_sha256=sha256_digest(payload))


def query_source_snapshot(cur: Any) -> list[dict[str, Any]]:
    rows = parent.query_source_snapshot(cur)
    cur.execute("SELECT id, chamber, vote_date, bill_id FROM vote_events ORDER BY id")
    rows.extend(
        {
            "source_type": "vote_event_universe",
            "vote_event_id": event_id,
            "chamber": chamber,
            "vote_date": vote_date.isoformat() if vote_date else None,
            "bill_id": bill_id,
        }
        for event_id, chamber, vote_date, bill_id in cur
    )
    return rows


def _implementation_commit(repo: Path) -> str:
    commits = {_git_path_commit(repo, path) for path in (DOC_PATH, MODULE_PATH, FAILURE_PATH)}
    if len(commits) != 1:
        raise ValueError("successor implementation artifacts were not committed together")
    commit = commits.pop()
    for path in (DOC_PATH, MODULE_PATH, FAILURE_PATH):
        if _committed_bytes(repo, commit, path) != (repo / path).read_bytes():
            raise ValueError(f"successor implementation differs from commit: {path}")
    return commit


def _implementation_closure(repo: Path) -> parent.TopupImplementationClosure:
    contract = build_runtime_dependency_contract(repo, _implementation_commit(repo))
    return parent.TopupImplementationClosure(
        implementation_commit_sha=contract.implementation_commit_sha,
        implementation_tree_sha=contract.implementation_tree_sha,
        dependencies=contract.dependencies,
        dependency_set_sha256=contract.dependency_set_sha256,
    )


def _authenticate_implementation_closure(
    repo: Path, closure: parent.TopupImplementationClosure
) -> None:
    authenticate_runtime_dependency_contract(
        repo,
        RuntimeDependencyContract(
            implementation_commit_sha=closure.implementation_commit_sha,
            implementation_tree_sha=closure.implementation_tree_sha,
            dependencies=closure.dependencies,
            dependency_set_sha256=closure.dependency_set_sha256,
        ),
    )


def build_authority(repo: Path) -> SuccessorAuthority:
    repo = repo.resolve()
    parent_bytes = (repo / PARENT_AUTHORITY_PATH).read_bytes()
    parent_authority = validate_canonical_bytes(parent_bytes, parent.TopupSelectionAuthority)
    failure_bytes = (repo / FAILURE_PATH).read_bytes()
    failure = validate_canonical_bytes(failure_bytes, ParentFailureRecord)
    if build_failure_record(repo) != failure:
        raise ValueError("parent failure record does not rebuild")
    conn = psycopg2.connect(get_db_url())
    try:
        conn.set_session(readonly=True, isolation_level="REPEATABLE READ", autocommit=False)
        source_rows = query_source_snapshot(conn.cursor())
        conn.rollback()
    finally:
        conn.close()
    values = {
        "parent_authority_sha256": sha256_bytes(parent_bytes),
        "parent_authority_record_sha256": parent_authority.record_sha256,
        "parent_authority_commit_sha": failure.failed_authority_commit_sha,
        "parent_failure_sha256": sha256_bytes(failure_bytes),
        "parent_failure_record_sha256": failure.record_sha256,
        "doc_sha256": sha256_bytes((repo / DOC_PATH).read_bytes()),
        "module_sha256": sha256_bytes((repo / MODULE_PATH).read_bytes()),
        "implementation_closure": _implementation_closure(repo),
        "source_snapshot_sha256": sha256_bytes(parent._jsonl(source_rows)),
        "source_counts": parent._source_counts(source_rows),
        "policies": parent._policy_contracts(),
    }
    draft = SuccessorAuthority.model_construct(**values, record_sha256="0" * 64)
    payload = draft.model_dump(mode="python", exclude={"record_sha256"})
    return SuccessorAuthority(**payload, record_sha256=sha256_digest(payload))


def _authority_commit(repo: Path, authority: SuccessorAuthority) -> str:
    commit = _git_path_commit(repo, AUTHORITY_PATH)
    if _committed_bytes(repo, commit, AUTHORITY_PATH) != (repo / AUTHORITY_PATH).read_bytes():
        raise ValueError("successor authority differs from its commit")
    implementation_commit = authority.implementation_closure.implementation_commit_sha
    ancestor = subprocess.run(
        ["git", "merge-base", "--is-ancestor", implementation_commit, commit],
        cwd=repo,
        check=False,
    )
    if ancestor.returncode != 0 or implementation_commit == commit:
        raise ValueError("successor authority does not postdate its implementation commit")
    _authenticate_implementation_closure(repo, authority.implementation_closure)
    return commit


def _complete_crossbody_universe(conn: Any, source_sha256: str) -> list[parent.SelectionCandidate]:
    cur = conn.cursor()
    cur.execute(
        "SELECT vr.person_id, p.party, ve.chamber, p.name, COUNT(*) AS nvotes "
        "FROM vote_records vr JOIN vote_events ve ON ve.id=vr.vote_event_id "
        "JOIN bills b ON b.id=ve.bill_id JOIN sessions s ON s.id=b.session_id "
        "JOIN people p ON p.id=vr.person_id "
        "WHERE s.identifier=%s AND vr.\"option\" IN ('yea','nay') "
        "AND p.party IN ('D','R') "
        "GROUP BY vr.person_id, p.party, ve.chamber, p.name "
        f"HAVING COUNT(*) >= {_COVOTING_ACTIVE_FLOOR}",
        (CONGRESS,),
    )
    names: dict[str, str] = {}
    house: list[str] = []
    senate: list[str] = []
    for person_id, _party, chamber, name, _votes in cur.fetchall():
        names[person_id] = name
        if chamber == CHAMBER:
            house.append(person_id)
        elif chamber == SENATE_CHAMBER:
            senate.append(person_id)
        else:
            raise ValueError(f"unexpected chamber in cross-body universe: {chamber!r}")
    house = sorted(_apply_train_split(_split_universe(sorted(set(house)), SPLIT), TRAIN_SPLIT))
    senate = sorted(_apply_train_split(_split_universe(sorted(set(senate)), SPLIT), TRAIN_SPLIT))
    if not house or not senate:
        raise ValueError("complete cross-body universe has an empty side")
    placeholders = ",".join(["%s"] * len(senate))
    cur.execute(
        "SELECT DISTINCT vr.person_id FROM vote_records vr "
        "JOIN vote_events ve ON ve.id=vr.vote_event_id "
        "JOIN bills b ON b.id=ve.bill_id JOIN sessions s ON s.id=b.session_id "
        f"WHERE vr.person_id IN ({placeholders}) AND s.identifier=%s AND ve.chamber=%s",
        [*senate, CONGRESS, CHAMBER],
    )
    hits = sorted(row[0] for row in cur.fetchall())
    if hits:
        raise AssertionError(f"cross-body senators have bill-linked 118-House records: {hits}")
    candidates: list[parent.SelectionCandidate] = []
    for partner in house:
        for senator in senate:
            instance = Instance(
                instance_id=f"{TEMPLATE_LIFT_COVOTING}:{SEED}:successor-crossbody:{partner}:{senator}",
                template_id=TEMPLATE_LIFT_COVOTING,
                tier="C",
                params={
                    "person_a": partner,
                    "person_b": senator,
                    "congress": CONGRESS,
                    "chamber": CHAMBER,
                    "kind": "crossbody_empty",
                    **_pair_tags(partner, senator),
                },
                prompt=_covoting_118_prompt(names[partner], names[senator]),
                gold=set(),
                grader="set_match",
                is_refusal=False,
            )
            candidates.append(
                parent._candidate(
                    parent._instance_row(instance), "covoting_crossbody_empty", source_sha256
                )
            )
    return candidates


def _complete_party_refusal_universe(
    conn: Any, source_sha256: str
) -> list[parent.SelectionCandidate]:
    members = sorted(
        _apply_train_split(_split_universe(_house_member_ids(conn), SPLIT), TRAIN_SPLIT)
    )
    if not members:
        raise ValueError("complete party-refusal universe has no train members")
    if MISSING_EVENT_START + len(members) > MISSING_EVENT_STOP:
        raise ValueError("train-only missing-event namespace is too small for complete roster")
    event_ids = [
        f"us-house-118-2024-{MISSING_EVENT_START + index:04d}" for index in range(len(members))
    ]
    cur = conn.cursor()
    placeholders = ",".join(["%s"] * len(event_ids))
    cur.execute(f"SELECT id FROM vote_events WHERE id IN ({placeholders})", event_ids)
    hits = sorted(row[0] for row in cur.fetchall())
    if hits:
        raise AssertionError(f"train-only missing-event IDs unexpectedly exist: {hits}")
    names = _names(cur, members)
    if set(names) != set(members):
        raise ValueError("party-refusal train roster contains unnamed members")
    candidates: list[parent.SelectionCandidate] = []
    for person_id, event_id in zip(members, event_ids, strict=True):
        instance = Instance(
            instance_id=(
                f"{TEMPLATE_LIFT_PARTY}:{SEED}:successor-missing-event:{event_id}:{person_id}"
            ),
            template_id=TEMPLATE_LIFT_PARTY,
            tier="C",
            params={
                "person_id": person_id,
                "vote_event_id": event_id,
                "kind": "refusal",
                "split": SPLIT,
                **_train_split_fields(person_id),
            },
            prompt=(
                f"What party was {names[person_id]} representing when they voted on roll call "
                f"{event_id}?"
            ),
            gold=REFUSAL,
            grader="refusal_correct",
            is_refusal=True,
            refusal_reason="vote_event_not_in_data",
        )
        candidates.append(
            parent._candidate(
                parent._instance_row(instance), "party_at_vote_refusal", source_sha256
            )
        )
    return candidates


def _support(conn: Any, source_sha256: str) -> list[parent.SelectionCandidate]:
    legacy = [
        candidate
        for candidate in parent._support(conn, source_sha256)
        if candidate.stratum not in FAILED_STRATA
    ]
    candidates = [
        *legacy,
        *_complete_crossbody_universe(conn, source_sha256),
        *_complete_party_refusal_universe(conn, source_sha256),
    ]
    ids = [candidate.candidate_id for candidate in candidates]
    if len(ids) != len(set(ids)):
        raise ValueError("successor support contains duplicate candidate identities")
    return sorted(candidates, key=lambda item: (item.stratum, item.candidate_id))


def _materialize(
    repo: Path,
) -> tuple[SuccessorAuthority, str, dict[str, bytes], tuple[parent.StratumCount, ...]]:
    authority = validate_canonical_bytes((repo / AUTHORITY_PATH).read_bytes(), SuccessorAuthority)
    if build_authority(repo) != authority:
        raise ValueError("successor authority does not rebuild")
    commit = _authority_commit(repo, authority)
    conn = psycopg2.connect(get_db_url())
    try:
        conn.set_session(readonly=True, isolation_level="REPEATABLE READ", autocommit=False)
        source_rows = query_source_snapshot(conn.cursor())
        source_payload = parent._jsonl(source_rows)
        if sha256_bytes(source_payload) != authority.source_snapshot_sha256:
            raise ValueError("successor source snapshot differs from authority")
        support = _support(conn, authority.source_snapshot_sha256)
        conn.rollback()
    finally:
        conn.close()
    decisions = parent._decisions(repo, support)
    selected = parent.select_topups(decisions)
    support_payload = parent._jsonl([item.model_dump(mode="json") for item in support])
    decision_payload = parent._jsonl([item.model_dump(mode="json") for item in decisions])
    selected_payload = parent._jsonl([item.model_dump(mode="json") for item in selected])
    counts = tuple(
        parent.StratumCount(
            stratum=stratum,
            support_rows=sum(item.stratum == stratum for item in support),
            eligible_rows=sum(
                item.eligible and item.candidate.stratum == stratum for item in decisions
            ),
            selected_rows=target,
        )
        for stratum, target in TARGETS
    )
    manifest = {
        "schema_version": "u8b-topup-identity-freeze-portable/v2",
        "authority_commit_sha": commit,
        "authority_record_sha256": authority.record_sha256,
        "source_snapshot_sha256": sha256_bytes(source_payload),
        "support_sha256": sha256_bytes(support_payload),
        "decisions_sha256": sha256_bytes(decision_payload),
        "selected_identities_sha256": sha256_bytes(selected_payload),
        "stratum_counts": [item.model_dump(mode="json") for item in counts],
        "provider_calls": 0,
        "model_calls": 0,
        "training_calls": 0,
        "actual_cost_usd": "0.00",
    }
    members = {
        "source_snapshot.jsonl": source_payload,
        "support_candidates.jsonl": support_payload,
        "decisions.jsonl": decision_payload,
        "selected_identities.jsonl": selected_payload,
        "manifest.json": canonical_json_bytes(manifest),
    }
    return authority, commit, members, counts


def build_freeze(repo: Path) -> SuccessorFreezeRecord:
    repo = repo.resolve()
    if any((repo / path).exists() for path in (FREEZE_PATH, ARCHIVE_PATH)):
        raise ValueError("successor freeze outputs already exist; one-shot build refuses overwrite")
    authority, commit, members, counts = _materialize(repo)
    parent._write_archive(repo / ARCHIVE_PATH, members)
    values = {
        "authority_sha256": sha256_bytes((repo / AUTHORITY_PATH).read_bytes()),
        "authority_record_sha256": authority.record_sha256,
        "authority_commit_sha": commit,
        "archive_sha256": sha256_bytes((repo / ARCHIVE_PATH).read_bytes()),
        "source_snapshot_sha256": sha256_bytes(members["source_snapshot.jsonl"]),
        "support_sha256": sha256_bytes(members["support_candidates.jsonl"]),
        "decisions_sha256": sha256_bytes(members["decisions.jsonl"]),
        "selected_identities_sha256": sha256_bytes(members["selected_identities.jsonl"]),
        "stratum_counts": counts,
    }
    draft = SuccessorFreezeRecord.model_construct(**values, record_sha256="0" * 64)
    payload = draft.model_dump(mode="python", exclude={"record_sha256"})
    record = SuccessorFreezeRecord(**payload, record_sha256=sha256_digest(payload))
    atomic_write(repo / FREEZE_PATH, canonical_json_bytes(record))
    return record


def load_verified_freeze(repo: Path) -> SuccessorFreezeRecord:
    repo = repo.resolve()
    record = validate_canonical_bytes((repo / FREEZE_PATH).read_bytes(), SuccessorFreezeRecord)
    authority, commit, expected_members, counts = _materialize(repo)
    if commit != record.authority_commit_sha:
        raise ValueError("successor freeze authority commit differs")
    archive_bytes = (repo / ARCHIVE_PATH).read_bytes()
    if sha256_bytes(archive_bytes) != record.archive_sha256:
        raise ValueError("successor freeze archive differs")
    with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
        if tuple(sorted(archive.namelist())) != tuple(sorted(ARCHIVE_MEMBERS)):
            raise ValueError("successor archive member set differs")
        actual_members = {name: archive.read(name) for name in ARCHIVE_MEMBERS}
    if actual_members != expected_members:
        raise ValueError("successor archive differs from deterministic reconstruction")
    expected_values = {
        "authority_sha256": sha256_bytes((repo / AUTHORITY_PATH).read_bytes()),
        "authority_record_sha256": authority.record_sha256,
        "authority_commit_sha": commit,
        "archive_sha256": sha256_bytes(archive_bytes),
        "source_snapshot_sha256": sha256_bytes(actual_members["source_snapshot.jsonl"]),
        "support_sha256": sha256_bytes(actual_members["support_candidates.jsonl"]),
        "decisions_sha256": sha256_bytes(actual_members["decisions.jsonl"]),
        "selected_identities_sha256": sha256_bytes(actual_members["selected_identities.jsonl"]),
        "stratum_counts": counts,
    }
    draft = SuccessorFreezeRecord.model_construct(**expected_values, record_sha256="0" * 64)
    payload = draft.model_dump(mode="python", exclude={"record_sha256"})
    expected = SuccessorFreezeRecord(**payload, record_sha256=sha256_digest(payload))
    if record != expected:
        raise ValueError("successor freeze record differs from reconstruction")
    return record


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--failure", action="store_true")
    parser.add_argument("--authority", action="store_true")
    parser.add_argument("--build", action="store_true")
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    if sum((args.failure, args.authority, args.build, args.verify)) != 1:
        parser.error("choose exactly one of --failure, --authority, --build, or --verify")
    if args.failure:
        record = build_failure_record(args.repo)
        destination = args.repo / FAILURE_PATH
        if destination.exists():
            existing = validate_canonical_bytes(destination.read_bytes(), ParentFailureRecord)
            if existing != record:
                raise ValueError("existing parent failure record differs from reconstruction")
            print(f"verified {FAILURE_PATH}: {record.record_sha256}")
        else:
            atomic_write(destination, canonical_json_bytes(record))
            print(f"wrote {FAILURE_PATH}: {record.record_sha256}")
    elif args.authority:
        record = build_authority(args.repo)
        atomic_write(args.repo / AUTHORITY_PATH, canonical_json_bytes(record))
        print(f"wrote {AUTHORITY_PATH}: {record.record_sha256}")
    elif args.build:
        record = build_freeze(args.repo)
        print(f"{record.status}: {record.record_sha256}")
    else:
        record = load_verified_freeze(args.repo)
        print(f"{record.status}: {record.record_sha256}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "AUTHORITY_PATH",
    "FAILURE_PATH",
    "FREEZE_PATH",
    "ParentFailureRecord",
    "SuccessorAuthority",
    "SuccessorFreezeRecord",
    "build_authority",
    "build_failure_record",
    "build_freeze",
    "load_verified_freeze",
]
