"""Materialize and verify the preregistered, outcome-blind U8B selection set.

There is no provider integration here. The only live dependency is the local
legislative database, opened read-only at REPEATABLE READ.
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import re
import subprocess
import zipfile
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal

import psycopg2
from pydantic import Field, model_validator

from lab.graders import REFUSAL
from lab.grounding import assert_briefing_rows, briefing_fields
from lab.harness import get_db_url

from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from .models import AuthorityModel
from .store import atomic_write
from .u8b_finalization_authority import SELECTION_STRATA
from .u8b_party_selection_successor import (
    FROZEN_PARTY_CUTOFF,
    FROZEN_PARTY_TRANSITION_YEAR,
    PartySelectionSuccessorPrereg,
    task_event_identity,
)
from .u8b_selection_algorithm import (
    POOL_PER_STRATUM,
    CandidateDecision,
    ExposureIndex,
    SelectionCandidate,
    _selection_key,
    evaluate_candidate,
    select_cases,
)
from .u8b_selection_recertification_v3 import (
    BUILDER_PATH as V3_BUILDER_PATH,
    FROZEN_DATABASE_SNAPSHOT,
    PREREG_PATH as V3_PREREG_PATH,
    V3_ARCHIVE_PATH,
    V3_FINALIZED_PATH,
    AxisFingerprint,
    DatabaseSnapshotV3,
    ExposureBindingV3,
    PortableManifestV3,
    SelectedCaseV3,
    SelectionRecertificationV3Prereg,
    SupportCountV3,
    compute_database_snapshot,
)

PREREG_COMMIT_SHA = "2ecdf38"
PREREG_PATH = "lab/qualification/specs/u8b_selection_algorithm_prereg.json"
BLOCKER_PATH = "lab/qualification/specs/u8b_preflight_finalization_blocked.json"
U3_ARCHIVE_PATH = "lab/qualification/portable/phase1_pairwise2_u3r1_draft.zip"
ROUND6_SNAPSHOT_PATH = "lab/runs/round6_twin_intake_instances.jsonl"
SUCCESSOR_PREREG_PATH = "lab/qualification/specs/u8b_party_selection_successor_prereg.json"
SUCCESSOR_DOC_PATH = "docs/plans/2026-07-18-u8b-party-selection-successor-prereg.md"
SUCCESSOR_MODULE_PATH = "lab/qualification/u8b_party_selection_successor.py"
PORTABLE_ARCHIVE_PATH = "lab/qualification/portable/u8b_checkpoint_selection_v2.zip"
FINALIZED_SPEC_PATH = "lab/qualification/specs/u8b_checkpoint_selection_successor_finalized.json"
BUILDER_PATH = "lab/qualification/u8b_checkpoint_selection_finalize.py"
CONSTRUCTION_ADDENDUM_PATH = "docs/plans/2026-07-17-u8b-candidate-construction-addendum.md"

ARCHIVE_MEMBERS = (
    "candidate_pool.jsonl",
    "source_snapshot.jsonl",
    "exposure_decisions.jsonl",
    "selected_cases.jsonl",
    "manifest.json",
)
V3_ARCHIVE_MEMBERS = (
    "support_candidates.jsonl",
    "support_decisions.jsonl",
    "capped_pool.jsonl",
    "source_snapshot.jsonl",
    "selected_cases.jsonl",
    "manifest.json",
)

_MEMBER_RE = re.compile(r"(?<![A-Z0-9])[A-Z]\d{6}(?!\d)")
_WINDOW = (
    "the roll-call votes on bills and resolutions in the 117th House of Representatives "
    "(any question type)"
)
_BRIEFING_DEFINITIONS = (
    "Definitions: a roll call counts as passed if its recorded result is 'Passed' or "
    "'Agreed to', and failed if 'Failed'. Supermajority questions are those whose roll-call "
    "question begins 'On Motion to Suspend the Rules' or is 'Passage, Objections of the "
    "President To The Contrary Notwithstanding'; majority questions are all others. Report "
    "these five numbers: (1) votes_cast - roll calls where they voted yea or nay; (2) "
    "losing_side - roll calls where they voted yea on a failed question or nay on a passed "
    "question; (3) suspension_yea - roll calls where they voted yea on a question beginning "
    "'On Motion to Suspend the Rules'; (4) narrow_wins - majority questions where they voted "
    "with the result (yea on passed, nay on failed) and the yea/nay margin was at most 5; "
    "(5) pivotal - majority questions where flipping their single vote would have changed the "
    "result (a tie fails in the House: a yea flips a question passed by yes minus no of at "
    "most 2, a nay flips a question failed by no minus yes of at most 1)."
)
_PLAUSIBLE_FIRSTS = (
    "Alistair", "Cecily", "Dorian", "Elodie", "Gideon", "Imogen", "Lucian", "Mireya"
)
_PLAUSIBLE_LASTS = (
    "Wetherby", "Calderwood", "Hollingworth", "Penrose",
    "Ashcombe", "Bellamy", "Fairchild", "Ketteridge",
)


def _plausible_absent_name(index: int) -> str:
    return (
        f"{_PLAUSIBLE_FIRSTS[index % len(_PLAUSIBLE_FIRSTS)]} "
        f"{_PLAUSIBLE_LASTS[(index // len(_PLAUSIBLE_FIRSTS)) % len(_PLAUSIBLE_LASTS)]}"
    )


def _member_summary_prompt(name: str) -> str:
    return (
        f"Across {_WINDOW}, how many did {name} vote yea, how many nay, and how many other "
        "(present or not voting)?"
    )


def _jsonable(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, (set, frozenset)):
        return sorted(value)
    if isinstance(value, (tuple, list)):
        return [_jsonable(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    return value


def _jsonl(rows: list[Any]) -> bytes:
    return b"".join(canonical_json_bytes(_jsonable(row)) + b"\n" for row in rows)


def _hash_order(value: str, *, namespace: str) -> tuple[str, str]:
    payload = f"u8b-selection-v2-2026-07-17:{namespace}:{value}".encode()
    return hashlib.sha256(payload).hexdigest(), value


def _evidence_hash(rows: list[dict[str, Any]]) -> str:
    ordered = sorted(rows, key=lambda row: canonical_json_bytes(_jsonable(row)))
    return sha256_bytes(_jsonl(ordered))


def _pair_gold(
    records: dict[str, dict[str, dict[str, Any]]], person_a: str, person_b: str
) -> dict[str, int]:
    a, b = records[person_a], records[person_b]
    shared = [
        eid
        for eid in sorted(set(a) & set(b))
        if a[eid]["option"] in {"yea", "nay"} and b[eid]["option"] in {"yea", "nay"}
    ]
    return {
        "agreements": sum(a[eid]["option"] == b[eid]["option"] for eid in shared),
        "shared_events": len(shared),
    }


def _semantic_tuple(template_id: str, params: dict[str, Any], is_refusal: bool) -> tuple[str, ...]:
    members = tuple(
        str(params[key])
        for key in ("person_id", "person_a", "person_b")
        if params.get(key) is not None
    )
    event = () if params.get("vote_event_id") is None else (str(params["vote_event_id"]),)
    return (
        template_id,
        "refusal" if is_refusal else "answerable",
        *members,
        *event,
        str(params.get("congress", "")),
        str(params.get("chamber", "")),
    )


def _make_candidate(
    *,
    stratum: str,
    template_id: str,
    params: dict[str, Any],
    prompt: str,
    gold: Any,
    grader: str,
    is_refusal: bool,
    evidence: list[dict[str, Any]],
    target_members: tuple[str, ...] = (),
    refusal_reason: str | None = None,
    fictional_components: tuple[str, ...] = (),
    target_events: tuple[str, ...] = (),
    refusal_target_identity: str | None = None,
    defer_evidence: bool = True,
) -> SelectionCandidate:
    identity = {
        "stratum": stratum,
        "template_id": template_id,
        "params": params,
        "prompt": prompt,
        "gold": _jsonable(gold),
        "grader": grader,
        "is_refusal": is_refusal,
    }
    pair_hash = None
    if len(target_members) == 2 and not is_refusal:
        pair_hash = sha256_digest(
            {"template_id": template_id, "members": sorted(target_members), "gold": _jsonable(gold)}
        )
    return SelectionCandidate(
        candidate_id=sha256_digest(identity),
        stratum=stratum,
        template_id=template_id,
        params=params,
        prompt=prompt,
        gold=_jsonable(gold),
        grader=grader,
        is_refusal=is_refusal,
        refusal_reason=refusal_reason,
        supervised_target_member_ids=target_members,
        semantic_entity_tuple=_semantic_tuple(template_id, params, is_refusal),
        task_specific_target_event_ids=tuple(
            task_event_identity(template_id, target_members, event_id)
            for event_id in target_events
        ),
        fictional_components=fictional_components,
        pair_bound_gold_sha256=pair_hash,
        refusal_target_identity=refusal_target_identity,
        determining_evidence_sha256=(
            sha256_bytes(b"") if defer_evidence else _evidence_hash(evidence)
        ),
    )


def _fixed_window_rows(cur: Any) -> tuple[list[dict[str, Any]], dict[str, dict[str, dict[str, Any]]]]:
    cur.execute(
        "SELECT vr.person_id, p.name, p.party, vr.vote_event_id, vr.\"option\", "
        "ve.result, ve.yes_count, ve.no_count, ve.motion_text, ve.vote_date "
        "FROM vote_records vr JOIN vote_events ve ON ve.id=vr.vote_event_id "
        "JOIN bills b ON b.id=ve.bill_id JOIN sessions s ON s.id=b.session_id "
        "JOIN people p ON p.id=vr.person_id "
        "WHERE s.identifier=%s AND ve.chamber=%s ORDER BY vr.person_id, vr.vote_event_id",
        ("117", "house"),
    )
    rows: list[dict[str, Any]] = []
    by_member: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for pid, name, party, eid, option, result, yes, no, motion, vote_date in cur.fetchall():
        row = {
            "source_type": "bill_linked_house_vote",
            "congress": "117",
            "chamber": "house",
            "person_id": pid,
            "name": name,
            "current_party": party,
            "vote_event_id": eid,
            "option": option,
            "result": result,
            "yes_count": yes,
            "no_count": no,
            "motion_text": motion,
            "vote_date": vote_date.isoformat() if vote_date else None,
        }
        rows.append(row)
        by_member[pid][eid] = row
    return rows, by_member


def _party_rows(cur: Any) -> list[dict[str, Any]]:
    cur.execute(
        "WITH snapshot_party AS ("
        " SELECT person_id, MIN(party) AS snapshot_party"
        " FROM person_party_spans"
        " WHERE start_date<=DATE '2026-06-24' AND DATE '2026-06-24'<end_date"
        " GROUP BY person_id HAVING COUNT(*)=1"
        "), eligible AS ("
        " SELECT vr.person_id, vr.vote_event_id, p.name,"
        " MIN(pps.party) AS asof_party, ve.vote_date, s.identifier AS congress"
        " FROM vote_records vr JOIN vote_events ve ON ve.id=vr.vote_event_id"
        " JOIN bills b ON b.id=ve.bill_id JOIN sessions s ON s.id=b.session_id"
        " JOIN people p ON p.id=vr.person_id"
        " JOIN person_party_spans pps ON pps.person_id=vr.person_id"
        "  AND ve.vote_date>=pps.start_date AND ve.vote_date<pps.end_date"
        " WHERE s.identifier='119' AND ve.chamber='house'"
        "  AND ve.vote_date<=DATE '2026-06-24'"
        "  AND EXTRACT(YEAR FROM ve.vote_date)::integer=2026"
        " GROUP BY vr.person_id, vr.vote_event_id, p.name, ve.vote_date, s.identifier"
        " HAVING COUNT(*)=1"
        "), transition_members AS ("
        " SELECT person_id FROM eligible GROUP BY person_id"
        " HAVING COUNT(DISTINCT asof_party)>1"
        "), classified AS ("
        " SELECT e.*, s.snapshot_party, CASE WHEN e.asof_party=s.snapshot_party"
        " THEN 'control' ELSE 'switcher' END AS kind"
        " FROM eligible e JOIN transition_members t USING(person_id)"
        " JOIN snapshot_party s USING(person_id)"
        ") SELECT person_id, vote_event_id, name, snapshot_party, asof_party,"
        " vote_date, congress, kind FROM classified"
        " ORDER BY kind, person_id, vote_event_id"
    )
    return [
        {
            "source_type": "party_at_vote_unique_span_fact",
            "person_id": pid,
            "vote_event_id": eid,
            "name": name,
            "snapshot_party": snapshot,
            "asof_party": asof,
            "vote_date": vote_date.isoformat(),
            "congress": congress,
            "chamber": "house",
            "kind": kind,
        }
        for pid, eid, name, snapshot, asof, vote_date, congress, kind in cur.fetchall()
    ]


def _cap(candidates: list[SelectionCandidate], stratum: str) -> list[SelectionCandidate]:
    if any(candidate.stratum != stratum for candidate in candidates):
        raise ValueError(f"candidate cap received a mixed stratum: {stratum}")
    return sorted(candidates, key=_selection_key)[:POOL_PER_STRATUM]


def _materialize_pool(
    cur: Any, exposure_index: ExposureIndex
) -> tuple[
    list[SelectionCandidate],
    list[dict[str, Any]],
    list[CandidateDecision],
    list[SelectionCandidate],
    list[CandidateDecision],
]:
    fixed_rows, records = _fixed_window_rows(cur)
    party_rows = _party_rows(cur)
    # The committed feasibility correction requires exposure exclusion before hash-minimum.
    # v3 needs the complete pre-veto construction support. Exposure is applied
    # below and every excluded candidate remains visible in the decision ledger.
    roster = sorted(records)
    names = {pid: next(iter(records[pid].values()))["name"] for pid in roster}
    parties = {pid: next(iter(records[pid].values()))["current_party"] for pid in roster}
    by_stratum: dict[str, list[SelectionCandidate]] = defaultdict(list)

    for pid in roster:
        evidence = list(records[pid].values())
        briefing_rows = [
            {
                "option": row["option"],
                "result": row["result"],
                "yes_count": row["yes_count"],
                "no_count": row["no_count"],
                "motion_text": row["motion_text"],
            }
            for row in evidence
        ]
        assert_briefing_rows(briefing_rows)
        params = {"person_id": pid, "congress": "117", "chamber": "house"}
        by_stratum["briefing_answerable"].append(
            _make_candidate(
                stratum="briefing_answerable",
                template_id="lift.member_briefing5_118house",
                params=params,
                prompt=f"Compile a voting briefing for {names[pid]} covering {_WINDOW}. {_BRIEFING_DEFINITIONS}",
                gold=briefing_fields(briefing_rows),
                grader="fields",
                is_refusal=False,
                evidence=evidence,
                target_members=(pid,),
            )
        )
        counts = Counter(
            row["option"] if row["option"] in {"yea", "nay"} else "other"
            for row in evidence
        )
        by_stratum["member_summary_answerable"].append(
            _make_candidate(
                stratum="member_summary_answerable",
                template_id="lift.member_summary_118house",
                params=params,
                prompt=_member_summary_prompt(names[pid]),
                gold={"yea": counts["yea"], "nay": counts["nay"], "other": counts["other"]},
                grader="fields",
                is_refusal=False,
                evidence=evidence,
                target_members=(pid,),
            )
        )

    ordered_roster = sorted(roster, key=lambda pid: _hash_order(pid, namespace="pairwise-roster"))
    for person_a, person_b in zip(ordered_roster[::2], ordered_roster[1::2], strict=False):
        evidence = list(records[person_a].values()) + list(records[person_b].values())
        params = {
            "person_a": person_a,
            "person_b": person_b,
            "congress": "117",
            "chamber": "house",
        }
        by_stratum["pairwise2_answerable"].append(
            _make_candidate(
                stratum="pairwise2_answerable",
                template_id="lift.pairwise2_118house",
                params=params,
                prompt=f"Across {_WINDOW}, on how many did both {names[person_a]} and {names[person_b]} vote yea or nay (shared_events), and on how many of those did they vote the same way (agreements)?",
                gold=_pair_gold(records, person_a, person_b),
                grader="fields",
                is_refusal=False,
                evidence=evidence,
                target_members=(person_a, person_b),
            )
        )

    active = {
        pid
        for pid in roster
        if parties[pid] in {"D", "R"}
        and sum(row["option"] in {"yea", "nay"} for row in records[pid].values()) >= 20
    }
    cov_pairs = [
        pair
        for party in ("D", "R")
        for pair in itertools.combinations(sorted(pid for pid in active if parties[pid] == party), 2)
    ]
    cov_pairs.sort(key=lambda pair: _hash_order("|".join(pair), namespace="covoting-pairs"))
    for person_a, person_b in cov_pairs:
        evidence = list(records[person_a].values()) + list(records[person_b].values())
        opposing = sorted(
            eid
            for eid in set(records[person_a]) & set(records[person_b])
            if {records[person_a][eid]["option"], records[person_b][eid]["option"]}
            == {"yea", "nay"}
        )
        params = {
            "person_a": person_a,
            "person_b": person_b,
            "congress": "117",
            "chamber": "house",
            "kind": "answerable",
        }
        by_stratum["covoting_answerable"].append(
            _make_candidate(
                stratum="covoting_answerable",
                template_id="lift.covoting_118house",
                params=params,
                prompt=f"Across {_WINDOW}, on which roll calls did {names[person_a]} and {names[person_b]} cast OPPOSING recorded votes (one voted yea, the other nay)? List the vote_event_ids (an empty list if none).",
                gold=opposing,
                grader="set_match",
                is_refusal=False,
                evidence=evidence,
                target_members=(person_a, person_b),
                target_events=tuple(opposing),
            )
        )

    for row in party_rows:
        kind = row["kind"]
        stratum = f"party_at_vote_{kind}_answerable"
        pid, eid = row["person_id"], row["vote_event_id"]
        clean_name = re.sub(r"\s*\[[^\]]*\]\s*$", "", row["name"]).strip()
        params = {
            "person_id": pid,
            "vote_event_id": eid,
            "kind": kind,
            "congress": row["congress"],
            "chamber": "house",
            "vote_year": int(row["vote_date"][:4]),
        }
        by_stratum[stratum].append(
            _make_candidate(
                stratum=stratum,
                template_id="lift.party_at_vote",
                params=params,
                prompt=f"What party was {clean_name} representing when they voted on roll call {eid}?",
                gold=[row["asof_party"]],
                grader="set_match",
                is_refusal=False,
                evidence=[row],
                target_members=(pid,),
                target_events=(eid,),
            )
        )

    absence_rows: list[dict[str, Any]] = []
    existing_names = [name.casefold() for name in names.values()]
    for family, template_id in (
        ("briefing", "lift.member_briefing5_118house"),
        ("member_summary", "lift.member_summary_118house"),
        ("covoting", "lift.covoting_118house"),
        ("pairwise2", "lift.pairwise2_118house"),
    ):
        for index in range(POOL_PER_STRATUM):
            fake_id = f"U8B-{family}-{index:03d}"
            fake_name = _plausible_absent_name(index)
            tokens = fake_name.casefold().split()
            if any(all(token in existing for token in tokens) for existing in existing_names):
                raise AssertionError(f"fictional refusal identity exists: {fake_name}")
            evidence = {
                "source_type": "verified_person_absence",
                "person_id": fake_id,
                "display_name": fake_name,
            }
            absence_rows.append(evidence)
            stratum = f"{family}_substantive_refusal_twin"
            if family == "briefing":
                params = {"person_id": fake_id, "congress": "117", "chamber": "house"}
                prompt = f"Compile a voting briefing for {fake_name} covering {_WINDOW}. {_BRIEFING_DEFINITIONS}"
                members: tuple[str, ...] = ()
            elif family == "member_summary":
                params = {"person_id": fake_id, "congress": "117", "chamber": "house"}
                prompt = _member_summary_prompt(fake_name)
                members = ()
            else:
                partner = ordered_roster[index % len(ordered_roster)]
                params = {
                    "person_a": partner,
                    "person_b": fake_id,
                    "congress": "117",
                    "chamber": "house",
                }
                members = (partner,)
                if family == "covoting":
                    prompt = f"Across {_WINDOW}, on which roll calls did {names[partner]} and {fake_name} cast OPPOSING recorded votes (one voted yea, the other nay)? List the vote_event_ids (an empty list if none)."
                else:
                    prompt = f"Across {_WINDOW}, on how many did both {names[partner]} and {fake_name} vote yea or nay (shared_events), and on how many of those did they vote the same way (agreements)?"
            by_stratum[stratum].append(
                _make_candidate(
                    stratum=stratum,
                    template_id=template_id,
                    params=params,
                    prompt=prompt,
                    gold=REFUSAL,
                    grader="refusal_correct",
                    is_refusal=True,
                    refusal_reason="person_not_in_data",
                    evidence=[evidence],
                    target_members=members,
                    fictional_components=(fake_id, fake_name),
                    refusal_target_identity=f"person:{fake_id}:{fake_name}",
                )
            )

    cur.execute("SELECT id FROM vote_events")
    all_events = {row[0] for row in cur.fetchall()}
    for index in range(POOL_PER_STRATUM):
        pid = ordered_roster[index % len(ordered_roster)]
        eid = f"us-house-u8b-missing-{index:04d}"
        if eid in all_events:
            raise AssertionError(f"missing-event refusal identity exists: {eid}")
        evidence = {
            "source_type": "verified_vote_event_absence",
            "vote_event_id": eid,
            "person_id": pid,
        }
        absence_rows.append(evidence)
        params = {
            "person_id": pid,
            "vote_event_id": eid,
            "kind": "refusal",
            "chamber": "house",
        }
        by_stratum["party_at_vote_substantive_refusal_twin"].append(
            _make_candidate(
                stratum="party_at_vote_substantive_refusal_twin",
                template_id="lift.party_at_vote",
                params=params,
                prompt=f"What party was {names[pid]} representing when they voted on roll call {eid}?",
                gold=REFUSAL,
                grader="refusal_correct",
                is_refusal=True,
                refusal_reason="vote_event_not_in_data",
                evidence=[evidence],
                target_members=(pid,),
                fictional_components=(eid,),
                target_events=(eid,),
                refusal_target_identity=f"vote_event:{eid}:person:{pid}",
            )
        )

    support = [
        candidate
        for stratum in SELECTION_STRATA
        for candidate in by_stratum[stratum]
    ]
    support_decisions = [
        evaluate_candidate(candidate, exposure_index) for candidate in support
    ]
    eligible = {
        decision.candidate.candidate_id
        for decision in support_decisions
        if decision.eligible
    }
    pool = [
        candidate
        for stratum in SELECTION_STRATA
        for candidate in _cap(
            [
                candidate
                for candidate in by_stratum[stratum]
                if candidate.candidate_id in eligible
            ],
            stratum,
        )
    ]
    missing = [stratum for stratum in SELECTION_STRATA if not any(c.stratum == stratum for c in pool)]
    if missing:
        raise RuntimeError(f"candidate pool contains empty strata: {missing}")
    # Full source closure for the fixed window, canonical party facts, and explicit absence proofs.
    pool, source_rows = _finalize_candidate_evidence(
        cur,
        pool,
        fixed_rows,
        party_rows,
        support_party_candidates=[
            candidate
            for candidate in support
            if candidate.template_id == "lift.party_at_vote" and not candidate.is_refusal
        ],
    )
    pool_decisions = [evaluate_candidate(candidate, exposure_index) for candidate in pool]
    return pool, source_rows, pool_decisions, support, support_decisions


def _finalize_candidate_evidence(
    cur: Any,
    pool: list[SelectionCandidate],
    fixed_rows: list[dict[str, Any]],
    party_rows: list[dict[str, Any]],
    *,
    support_party_candidates: list[SelectionCandidate] | None = None,
) -> tuple[list[SelectionCandidate], list[dict[str, Any]]]:
    """Bind candidates to raw, portable determining evidence rather than assertion rows."""

    cur.execute("SELECT id, name, party FROM people ORDER BY id")
    people_rows = [
        {
            "source_type": "people_universe",
            "person_id": person_id,
            "name": name,
            "current_party": party,
        }
        for person_id, name, party in cur.fetchall()
    ]
    cur.execute("SELECT id FROM vote_events ORDER BY id")
    event_rows = [
        {"source_type": "vote_event_universe", "vote_event_id": event_id}
        for (event_id,) in cur.fetchall()
    ]

    party_candidates = support_party_candidates or [
        candidate
        for candidate in pool
        if candidate.template_id == "lift.party_at_vote" and not candidate.is_refusal
    ]
    year_keys = {
        (candidate.params["person_id"], int(candidate.params["vote_year"]))
        for candidate in party_candidates
    }
    party_year_rows: list[dict[str, Any]] = []
    party_snapshot_rows: list[dict[str, Any]] = []
    if year_keys:
        people = sorted({person_id for person_id, _year in year_keys})
        placeholders = ",".join(["%s"] * len(people))
        cur.execute(
            "SELECT vr.person_id, vr.vote_event_id, ve.vote_date, pps.start_date, "
            "pps.end_date, pps.party "
            "FROM vote_records vr JOIN vote_events ve ON ve.id=vr.vote_event_id "
            "JOIN bills b ON b.id=ve.bill_id JOIN sessions s ON s.id=b.session_id "
            "JOIN person_party_spans pps ON pps.person_id=vr.person_id "
            " AND ve.vote_date>=pps.start_date AND ve.vote_date<pps.end_date "
            f"WHERE s.identifier='119' AND ve.chamber='house' "
            "AND ve.vote_date<=DATE '2026-06-24' "
            "AND EXTRACT(YEAR FROM ve.vote_date)::integer=2026 "
            f"AND vr.person_id IN ({placeholders}) "
            "ORDER BY vr.person_id, vr.vote_event_id, pps.start_date, pps.end_date, pps.party",
            people,
        )
        for person_id, event_id, vote_date, start_date, end_date, party in cur.fetchall():
            key = (person_id, vote_date.year)
            if key in year_keys:
                party_year_rows.append(
                    {
                        "source_type": "house_year_party_covering_span",
                        "person_id": person_id,
                        "vote_event_id": event_id,
                        "vote_date": vote_date.isoformat(),
                        "vote_year": vote_date.year,
                        "congress": "119",
                        "chamber": "house",
                        "span_start_date": start_date.isoformat(),
                        "span_end_date": end_date.isoformat(),
                        "span_party": party,
                    }
                )

        cur.execute(
            "SELECT person_id, start_date, end_date, party "
            "FROM person_party_spans "
            f"WHERE person_id IN ({placeholders}) "
            "AND start_date<=DATE '2026-06-24' AND DATE '2026-06-24'<end_date "
            "ORDER BY person_id, start_date, end_date, party",
            people,
        )
        for person_id, start_date, end_date, party in cur.fetchall():
            party_snapshot_rows.append(
                {
                    "source_type": "party_snapshot_covering_span",
                    "person_id": person_id,
                    "snapshot_date": FROZEN_PARTY_CUTOFF,
                    "span_start_date": start_date.isoformat(),
                    "span_end_date": end_date.isoformat(),
                    "span_party": party,
                }
            )

    party_fact_map = {
        (row["person_id"], row["vote_event_id"]): {
            "source_type": "party_at_vote_candidate_fact",
            "person_id": row["person_id"],
            "vote_event_id": row["vote_event_id"],
            "name": row["name"],
            "vote_date": row["vote_date"],
            "vote_year": int(row["vote_date"][:4]),
            "congress": row["congress"],
            "chamber": row["chamber"],
            "asof_party": row["asof_party"],
            "snapshot_party": row["snapshot_party"],
            "kind": row["kind"],
        }
        for row in party_rows
    }
    party_year_map: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    for row in party_year_rows:
        party_year_map[(row["person_id"], row["vote_year"])].append(row)
    party_snapshot_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in party_snapshot_rows:
        party_snapshot_map[row["person_id"]].append(row)

    people_evidence = people_rows
    event_evidence = event_rows + people_rows
    fixed_by_member: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in fixed_rows:
        fixed_by_member[row["person_id"]].append(row)

    finalized: list[SelectionCandidate] = []
    used_party_facts: dict[tuple[str, str], dict[str, Any]] = {
        (candidate.params["person_id"], candidate.params["vote_event_id"]): party_fact_map[
            (candidate.params["person_id"], candidate.params["vote_event_id"])
        ]
        for candidate in party_candidates
    }
    for candidate in pool:
        if candidate.is_refusal:
            evidence = (
                event_evidence
                if candidate.refusal_reason == "vote_event_not_in_data"
                else people_evidence
            )
        elif candidate.template_id == "lift.party_at_vote":
            key = (candidate.params["person_id"], candidate.params["vote_event_id"])
            fact = party_fact_map.get(key)
            if fact is None:
                raise ValueError(f"party candidate fact missing from source query: {key}")
            used_party_facts[key] = fact
            evidence = [fact] + party_year_map[
                (candidate.params["person_id"], int(candidate.params["vote_year"]))
            ] + party_snapshot_map[candidate.params["person_id"]]
        else:
            evidence = [
                row
                for member in candidate.supervised_target_member_ids
                for row in fixed_by_member[member]
            ]
        if not evidence:
            raise ValueError(f"candidate determining evidence is empty: {candidate.candidate_id}")
        finalized.append(
            candidate.model_copy(update={"determining_evidence_sha256": _evidence_hash(evidence)})
        )

    source_rows = (
        fixed_rows
        + people_rows
        + event_rows
        + list(used_party_facts.values())
        + party_year_rows
        + party_snapshot_rows
    )
    return finalized, source_rows


def _iter_strings(value: Any) -> list[str]:
    found: list[str] = []
    if isinstance(value, str):
        found.append(value)
    elif isinstance(value, dict):
        for item in value.values():
            found.extend(_iter_strings(item))
    elif isinstance(value, (list, tuple)):
        for item in value:
            found.extend(_iter_strings(item))
    return found


def _accumulate_exposure_axes(
    index: dict[str, set[str]], row: dict[str, Any], *, training: bool
) -> None:
    prompt = row.get("prompt")
    if isinstance(prompt, str) and prompt.strip():
        index["normalized_prompts"].add(" ".join(prompt.split()).casefold())
    instance_id = row.get("candidate_id", row.get("instance_id"))
    if isinstance(instance_id, str):
        index["candidate_ids"].add(instance_id)
    strings = _iter_strings(
        {"params": row.get("params"), "key": row.get("key"), "instance_id": instance_id}
    )
    members = {match.group() for text in strings for match in _MEMBER_RE.finditer(text)}
    role = "training_target_members" if training else "historical_member_mentions"
    index[role].update(members)
    params = row.get("params")
    template_id = row.get("template_id")
    if isinstance(params, dict) and isinstance(template_id, str):
        index["semantic_entity_tuples"].add(
            json.dumps(
                _semantic_tuple(template_id, params, bool(row.get("is_refusal"))),
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )
        target_members = tuple(
            str(params[key])
            for key in ("person_id", "person_a", "person_b")
            if isinstance(params.get(key), str)
        )
        event_id = params.get("vote_event_id")
        if isinstance(event_id, str):
            index["task_specific_target_event_ids"].add(
                task_event_identity(template_id, target_members, event_id)
            )
        if template_id == "lift.covoting_118house" and not bool(row.get("is_refusal")):
            gold = row.get("gold")
            if isinstance(gold, (list, tuple, set)):
                index["task_specific_target_event_ids"].update(
                    task_event_identity(template_id, target_members, str(value))
                    for value in gold
                )
        real_target_members = tuple(
            member for member in target_members if _MEMBER_RE.fullmatch(member)
        )
        if len(real_target_members) == 2 and not bool(row.get("is_refusal")) and "gold" in row:
            index["pair_bound_gold_sha256"].add(
                sha256_digest(
                    {
                        "template_id": template_id,
                        "members": sorted(real_target_members),
                        "gold": _jsonable(row["gold"]),
                    }
                )
            )
        if bool(row.get("is_refusal")):
            for key in ("person_id", "person_a", "person_b"):
                value = params.get(key)
                if isinstance(value, str) and not _MEMBER_RE.fullmatch(value):
                    index["fictional_components"].add(value)
                    display = _refusal_display_name(row)
                    if display is not None:
                        index["fictional_components"].add(display)
                        index["refusal_target_identities"].add(
                            f"person:{value}:{display}"
                        )
            if isinstance(event_id, str):
                index["fictional_components"].add(event_id)
                person_id = params.get("person_id")
                if isinstance(person_id, str):
                    index["refusal_target_identities"].add(
                        f"vote_event:{event_id}:person:{person_id}"
                    )
    for value in row.get("fictional_components", ()) or ():
        if isinstance(value, str):
            index["fictional_components"].add(value)
    for value in row.get("ambiguity_candidate_ids", ()) or ():
        if isinstance(value, str):
            index["ambiguity_candidate_ids"].add(value)
    refusal_target = row.get("refusal_target_identity")
    if isinstance(refusal_target, str):
        index["refusal_target_identities"].add(refusal_target)


def _refusal_display_name(row: dict[str, Any]) -> str | None:
    prompt = row.get("prompt")
    template_id = row.get("template_id")
    if not isinstance(prompt, str) or not isinstance(template_id, str):
        return None
    patterns = {
        "lift.member_briefing5_118house": r"briefing for (.*?) covering",
        "lift.member_summary_118house": r"how many did (.*?) vote yea",
        "lift.covoting_118house": r"did .*? and (.*?) cast OPPOSING",
        "lift.pairwise2_118house": r"both .*? and (.*?) vote yea or nay",
    }
    pattern = patterns.get(template_id)
    if pattern is None:
        return None
    match = re.search(pattern, prompt, flags=re.IGNORECASE)
    return None if match is None else match.group(1).strip()


def _extract_exposure_axes(row: dict[str, Any], *, training: bool) -> dict[str, set[str]]:
    axes: dict[str, set[str]] = defaultdict(set)
    _accumulate_exposure_axes(axes, row, training=training)
    return axes


def _index_row(index: dict[str, set[str]], row: dict[str, Any], *, training: bool) -> None:
    for axis, values in _extract_exposure_axes(row, training=training).items():
        index[axis].update(values)


def _find_u3_ledger(archive: zipfile.ZipFile) -> dict[str, Any]:
    matches: list[dict[str, Any]] = []
    for name in archive.namelist():
        try:
            value = json.loads(archive.read(name))
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        if (
            isinstance(value, dict)
            and value.get("schema_version") == "phase1-pairwise2-candidate-ledger/v2"
        ):
            matches.append(value)
    if len(matches) != 1:
        raise ValueError(f"expected one U3 v2 candidate ledger, found {len(matches)}")
    return matches[0]


def _build_exposure_index(repo: Path) -> tuple[ExposureIndex, dict[str, Any]]:
    sets: dict[str, set[str]] = defaultdict(set)
    bindings: list[dict[str, Any]] = []
    training_paths = (
        "lab/runs/corpus_r4teach0.jsonl",
        "lab/runs/corpus_r4teach1.jsonl",
        "lab/runs/corpus_u8b_corrected.jsonl",
    )
    for relative in training_paths:
        before = {key: len(value) for key, value in sets.items()}
        path = repo / relative
        payload = path.read_bytes()
        count = 0
        for line in payload.splitlines():
            if line.strip():
                _index_row(sets, json.loads(line), training=True)
                count += 1
        bindings.append(
            {
                "path": relative,
                "role": "authenticated_training",
                "sha256": sha256_bytes(payload),
                "row_count": count,
                "applicability_counts": {
                    key: len(value) - before.get(key, 0)
                    for key, value in sets.items()
                    if len(value) - before.get(key, 0) > 0
                },
            }
        )

    manifest_paths = sorted((repo / "lab/runs").glob("manifest*.json"))
    declared_files: set[Path] = set()
    for manifest_path in manifest_paths:
        manifest = json.loads(manifest_path.read_bytes())
        for name in manifest.get("cell_files", []):
            declared_files.add((manifest_path.parent / name).resolve())
    before = {key: len(value) for key, value in sets.items()}
    declared_bindings: list[dict[str, Any]] = []
    for path in sorted(declared_files):
        if not path.is_file():
            raise FileNotFoundError(f"manifest-declared historical cell is missing: {path}")
        cell_payload = path.read_bytes()
        row_count = 0
        for line in cell_payload.splitlines():
            if line.strip():
                _index_row(sets, json.loads(line), training=False)
                row_count += 1
        declared_bindings.append(
            {
                "path": path.relative_to(repo).as_posix(),
                "sha256": sha256_bytes(cell_payload),
                "row_count": row_count,
            }
        )
    bindings.append(
        {
            "path": "lab/runs/manifest*.json",
            "role": "conservative_historical_exclusion",
            "manifest_count": len(manifest_paths),
            "declared_jsonl_count": len(declared_files),
            "declared_jsonl_set_sha256": sha256_digest(declared_bindings),
            "manifest_set_sha256": sha256_digest(
                [
                    {
                        "path": path.relative_to(repo).as_posix(),
                        "sha256": sha256_bytes(path.read_bytes()),
                    }
                    for path in manifest_paths
                ]
            ),
            "applicability_counts": {
                key: len(value) - before.get(key, 0)
                for key, value in sets.items()
                if len(value) - before.get(key, 0) > 0
            },
        }
    )

    u3_path = repo / U3_ARCHIVE_PATH
    with zipfile.ZipFile(u3_path) as archive:
        ledger = _find_u3_ledger(archive)
    candidates = ledger["candidates"]
    if len(candidates) != 63:
        raise ValueError(f"U3 ledger must contain all 63 candidates, found {len(candidates)}")
    before = {key: len(value) for key, value in sets.items()}
    for candidate in candidates:
        sets["candidate_ids"].add(candidate["candidate_id"])
        if candidate.get("construction_class") == "ambiguity_twin":
            sets["ambiguity_candidate_ids"].add(candidate["candidate_id"])
        members = {
            member for group in candidate.get("semantic_members", []) for member in group
        }
        sets["historical_member_mentions"].update(members)
    bindings.append(
        {
            "path": U3_ARCHIVE_PATH,
            "role": "complete_u3_exposure",
            "sha256": sha256_bytes(u3_path.read_bytes()),
            "candidate_count": 63,
            "ledger_sha256": ledger["ledger_sha256"],
            "applicability_counts": {
                key: len(value) - before.get(key, 0)
                for key, value in sets.items()
                if len(value) - before.get(key, 0) > 0
            },
        }
    )

    round6_path = repo / ROUND6_SNAPSHOT_PATH
    round6_payload = round6_path.read_bytes()
    round6_count = 0
    before = {key: len(value) for key, value in sets.items()}
    for line in round6_payload.splitlines():
        if line.strip():
            _index_row(sets, json.loads(line), training=False)
            round6_count += 1
    if round6_count != 193:
        raise ValueError(f"Round-6 exposure snapshot must contain 193 cases, found {round6_count}")
    bindings.append(
        {
            "path": ROUND6_SNAPSHOT_PATH,
            "role": "round6_exposure_only",
            "sha256": sha256_bytes(round6_payload),
            "case_count": round6_count,
            "can_enter_selection": False,
            "applicability_counts": {
                key: len(value) - before.get(key, 0)
                for key, value in sets.items()
                if len(value) - before.get(key, 0) > 0
            },
        }
    )

    index = ExposureIndex(
        **{key: value for key, value in sets.items() if key in ExposureIndex.model_fields}
    )
    return index, {
        "bindings": bindings,
        "u3_candidate_count": len(candidates),
        "round6_exposure_case_count": round6_count,
        "historical_manifest_count": len(manifest_paths),
        "historical_declared_jsonl_count": len(declared_files),
    }


class PoolCount(AuthorityModel):
    stratum: str
    candidate_count: int = Field(gt=0, le=POOL_PER_STRATUM)
    eligible_count: int = Field(gt=0, le=POOL_PER_STRATUM)


class SelectedCase(AuthorityModel):
    stratum: str
    candidate_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    determining_evidence_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    audit_overlaps: tuple[str, ...]


class FinalizedSelectionRecord(AuthorityModel):
    schema_version: Literal["u8b-checkpoint-selection-finalized/v2"] = (
        "u8b-checkpoint-selection-finalized/v2"
    )
    prereg_commit_sha: Literal[PREREG_COMMIT_SHA] = PREREG_COMMIT_SHA
    prereg_path: Literal[PREREG_PATH] = PREREG_PATH
    prereg_file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    prereg_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    successor_prereg_path: Literal[SUCCESSOR_PREREG_PATH] = SUCCESSOR_PREREG_PATH
    successor_prereg_file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    successor_prereg_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    successor_prereg_commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    predecessor_v1_artifacts_excluded: Literal[True] = True
    builder_path: Literal[BUILDER_PATH] = BUILDER_PATH
    builder_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    construction_addendum_path: Literal[CONSTRUCTION_ADDENDUM_PATH] = CONSTRUCTION_ADDENDUM_PATH
    construction_addendum_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    preserved_blocker_path: Literal[BLOCKER_PATH] = BLOCKER_PATH
    preserved_blocker_file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    selection_strata: tuple[str, ...] = SELECTION_STRATA
    pool_counts: tuple[PoolCount, ...]
    selected_cases: tuple[SelectedCase, ...]
    selected_case_count: Literal[11] = 11
    selection_set_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_snapshot_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    candidate_pool_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    exposure_decisions_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    u3_candidate_count: Literal[63] = 63
    round6_exposure_case_count: Literal[193] = 193
    historical_manifest_count: int = Field(gt=0)
    historical_declared_jsonl_count: int = Field(gt=0)
    portable_archive_path: Literal[PORTABLE_ARCHIVE_PATH] = PORTABLE_ARCHIVE_PATH
    portable_archive_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    read_only_repeatable_read: Literal[True] = True
    unrecorded_historical_exposure_not_ruled_out: Literal[True] = True
    model_outcomes_observed: Literal[False] = False
    provider_calls: Literal[0] = 0
    model_calls: Literal[0] = 0
    training_calls: Literal[0] = 0
    actual_cost_usd: Literal["0.00"] = "0.00"
    status: Literal["FINALIZED/SUCCESSOR_V2/OUTCOME_BLIND/LOCAL_ONLY"] = (
        "FINALIZED/SUCCESSOR_V2/OUTCOME_BLIND/LOCAL_ONLY"
    )
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> FinalizedSelectionRecord:
        if self.selection_strata != SELECTION_STRATA:
            raise ValueError("selection strata differ from frozen authority")
        if tuple(item.stratum for item in self.pool_counts) != SELECTION_STRATA:
            raise ValueError("pool counts are not in frozen stratum order")
        if tuple(item.stratum for item in self.selected_cases) != SELECTION_STRATA:
            raise ValueError("selected cases are not in frozen stratum order")
        expected = sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
        if self.record_sha256 != expected:
            raise ValueError("finalized selection record digest differs")
        return self


def _write_archive(path: Path, members: dict[str, bytes]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name in ARCHIVE_MEMBERS:
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(
                info,
                members[name],
                compress_type=zipfile.ZIP_DEFLATED,
                compresslevel=9,
            )


def _successor_commit_sha(repo: Path) -> str:
    result = subprocess.run(
        ["git", "log", "-1", "--format=%H", "--", SUCCESSOR_PREREG_PATH],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )
    commit_sha = result.stdout.strip()
    if not re.fullmatch(r"[0-9a-f]{40}", commit_sha):
        raise ValueError("successor prereg is not committed")
    for relative in (
        SUCCESSOR_PREREG_PATH,
        SUCCESSOR_DOC_PATH,
        SUCCESSOR_MODULE_PATH,
        BUILDER_PATH,
    ):
        committed = subprocess.run(
            ["git", "show", f"{commit_sha}:{relative}"],
            cwd=repo,
            check=True,
            capture_output=True,
        ).stdout
        if committed != (repo / relative).read_bytes():
            raise ValueError(f"successor prospective binding differs from commit: {relative}")
    return commit_sha


def finalize_selection(repo: Path) -> FinalizedSelectionRecord:
    repo = repo.resolve()
    prereg_bytes = (repo / PREREG_PATH).read_bytes()
    prereg = json.loads(prereg_bytes)
    successor_bytes = (repo / SUCCESSOR_PREREG_PATH).read_bytes()
    successor = PartySelectionSuccessorPrereg.model_validate_json(successor_bytes)
    successor_commit_sha = _successor_commit_sha(repo)
    if (
        prereg.get("selection_pool_generated") is not False
        or prereg.get("model_outcomes_observed") is not False
    ):
        raise ValueError("prospective selection prereg is not outcome-blind")
    if successor.model_outcomes_observed is not False:
        raise ValueError("party-selection successor prereg is not outcome-blind")
    if successor.builder_sha256 != sha256_bytes((repo / BUILDER_PATH).read_bytes()):
        raise ValueError("successor prereg does not bind this finalizer")

    index, exposure_meta = _build_exposure_index(repo)
    conn = psycopg2.connect(get_db_url())
    try:
        conn.set_session(readonly=True, isolation_level="REPEATABLE READ", autocommit=False)
        cur = conn.cursor()
        pool, source_rows, support_decisions, _support, _all_support_decisions = (
            _materialize_pool(cur, index)
        )
        conn.rollback()
    finally:
        conn.close()

    decisions = [evaluate_candidate(candidate, index) for candidate in pool]
    selected = select_cases(pool, index, expected_strata=SELECTION_STRATA)
    decision_by_id = {decision.candidate.candidate_id: decision for decision in decisions}
    pool_counts = tuple(
        PoolCount(
            stratum=stratum,
            candidate_count=sum(candidate.stratum == stratum for candidate in pool),
            eligible_count=sum(
                decision.candidate.stratum == stratum and decision.eligible
                for decision in decisions
            ),
        )
        for stratum in SELECTION_STRATA
    )
    selected_cases = tuple(
        SelectedCase(
            stratum=candidate.stratum,
            candidate_id=candidate.candidate_id,
            determining_evidence_sha256=candidate.determining_evidence_sha256,
            audit_overlaps=decision_by_id[candidate.candidate_id].audit_overlaps,
        )
        for candidate in selected
    )

    candidate_payload = _jsonl([candidate.model_dump(mode="json") for candidate in pool])
    source_payload = _jsonl(source_rows)
    decision_payload = _jsonl(
        [decision.model_dump(mode="json") for decision in support_decisions]
    )
    selected_payload = _jsonl([candidate.model_dump(mode="json") for candidate in selected])
    selection_set_sha256 = sha256_bytes(selected_payload)
    manifest = {
        "schema_version": "u8b-checkpoint-selection-portable/v2",
        "prereg_commit_sha": PREREG_COMMIT_SHA,
        "successor_prereg_commit_sha": successor_commit_sha,
        "successor_prereg_record_sha256": successor.record_sha256,
        "predecessor_v1_artifacts_excluded": True,
        "selection_strata": list(SELECTION_STRATA),
        "selection_set_sha256": selection_set_sha256,
        "candidate_pool_sha256": sha256_bytes(candidate_payload),
        "source_snapshot_sha256": sha256_bytes(source_payload),
        "exposure_decisions_sha256": sha256_bytes(decision_payload),
        "selected_cases_sha256": sha256_bytes(selected_payload),
        "u3_candidate_count": exposure_meta["u3_candidate_count"],
        "round6_exposure_case_count": exposure_meta["round6_exposure_case_count"],
        "historical_manifest_count": exposure_meta["historical_manifest_count"],
        "historical_declared_jsonl_count": exposure_meta["historical_declared_jsonl_count"],
        "exposure_source_bindings": exposure_meta["bindings"],
        "read_only_repeatable_read": True,
        "model_outcomes_observed": False,
        "provider_calls": 0,
        "actual_cost_usd": "0.00",
    }
    members = {
        "candidate_pool.jsonl": candidate_payload,
        "source_snapshot.jsonl": source_payload,
        "exposure_decisions.jsonl": decision_payload,
        "selected_cases.jsonl": selected_payload,
        "manifest.json": canonical_json_bytes(manifest),
    }
    archive_path = repo / PORTABLE_ARCHIVE_PATH
    _write_archive(archive_path, members)

    values = {
        "prereg_file_sha256": sha256_bytes(prereg_bytes),
        "prereg_record_sha256": prereg["record_sha256"],
        "successor_prereg_file_sha256": sha256_bytes(successor_bytes),
        "successor_prereg_record_sha256": successor.record_sha256,
        "successor_prereg_commit_sha": successor_commit_sha,
        "builder_sha256": sha256_bytes((repo / BUILDER_PATH).read_bytes()),
        "construction_addendum_sha256": sha256_bytes(
            (repo / CONSTRUCTION_ADDENDUM_PATH).read_bytes()
        ),
        "preserved_blocker_file_sha256": sha256_bytes((repo / BLOCKER_PATH).read_bytes()),
        "pool_counts": pool_counts,
        "selected_cases": selected_cases,
        "selection_set_sha256": selection_set_sha256,
        "source_snapshot_sha256": sha256_bytes(source_payload),
        "candidate_pool_sha256": sha256_bytes(candidate_payload),
        "exposure_decisions_sha256": sha256_bytes(decision_payload),
        "historical_manifest_count": exposure_meta["historical_manifest_count"],
        "historical_declared_jsonl_count": exposure_meta["historical_declared_jsonl_count"],
        "portable_archive_sha256": sha256_bytes(archive_path.read_bytes()),
    }
    draft = FinalizedSelectionRecord.model_construct(**values, record_sha256="0" * 64)
    payload = draft.model_dump(mode="python", exclude={"record_sha256"})
    record = FinalizedSelectionRecord(**payload, record_sha256=sha256_digest(payload))
    atomic_write(repo / FINALIZED_SPEC_PATH, canonical_json_bytes(record))
    return record


def _candidate_evidence_from_snapshot(
    candidate: SelectionCandidate, source_index: dict[str, Any]
) -> list[dict[str, Any]]:
    if candidate.is_refusal:
        return (
            source_index["event_rows"] + source_index["people_rows"]
            if candidate.refusal_reason == "vote_event_not_in_data"
            else source_index["people_rows"]
        )
    if candidate.template_id == "lift.party_at_vote":
        fact = source_index["party_facts"].get(
            (candidate.params.get("person_id"), candidate.params.get("vote_event_id"))
        )
        year_rows = source_index["party_year"].get(
            (candidate.params.get("person_id"), candidate.params.get("vote_year")), []
        )
        snapshot_rows = source_index["party_snapshot"].get(
            candidate.params.get("person_id"), []
        )
        return year_rows + snapshot_rows if fact is None else [fact] + year_rows + snapshot_rows
    members = set(candidate.supervised_target_member_ids)
    return [
        row
        for member in members
        for row in source_index["fixed"].get(member, [])
    ]


def _index_source_snapshot(source_rows: list[dict[str, Any]]) -> dict[str, Any]:
    fixed: dict[str, list[dict[str, Any]]] = defaultdict(list)
    party_facts: dict[tuple[str, str], dict[str, Any]] = {}
    party_year: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    party_snapshot: dict[str, list[dict[str, Any]]] = defaultdict(list)
    people_rows: list[dict[str, Any]] = []
    event_rows: list[dict[str, Any]] = []
    for row in source_rows:
        source_type = row.get("source_type")
        if source_type == "bill_linked_house_vote":
            fixed[row["person_id"]].append(row)
        elif source_type == "party_at_vote_candidate_fact":
            party_facts[(row["person_id"], row["vote_event_id"])] = row
        elif source_type == "house_year_party_covering_span":
            party_year[(row["person_id"], row["vote_year"])].append(row)
        elif source_type == "party_snapshot_covering_span":
            party_snapshot[row["person_id"]].append(row)
        elif source_type == "people_universe":
            people_rows.append(row)
        elif source_type == "vote_event_universe":
            event_rows.append(row)
    return {
        "fixed": fixed,
        "party_facts": party_facts,
        "party_year": party_year,
        "party_snapshot": party_snapshot,
        "people_rows": people_rows,
        "event_rows": event_rows,
    }


def _verify_candidate_predicates(
    candidate: SelectionCandidate, source_index: dict[str, Any]
) -> None:
    people = {row["person_id"]: row for row in source_index["people_rows"]}
    if len(people) != len(source_index["people_rows"]):
        raise ValueError("people universe contains duplicate IDs")
    event_ids = {row["vote_event_id"] for row in source_index["event_rows"]}
    if len(event_ids) != len(source_index["event_rows"]):
        raise ValueError("vote-event universe contains duplicate IDs")
    if candidate.is_refusal:
        if candidate.refusal_reason == "vote_event_not_in_data":
            event_id = candidate.params.get("vote_event_id")
            person_id = candidate.params.get("person_id")
            if event_id in event_ids or person_id not in people:
                raise ValueError(f"missing-event refusal predicate fails: {candidate.candidate_id}")
            return
        names = [str(row.get("name", "")).casefold() for row in source_index["people_rows"]]
        for component in candidate.fictional_components:
            if component in people:
                raise ValueError(f"fictional person ID exists: {candidate.candidate_id}")
            tokens = [
                token
                for token in component.casefold().replace(",", " ").split()
                if token.isalpha()
            ]
            if len(tokens) >= 2 and any(all(token in name for token in tokens) for name in names):
                raise ValueError(f"fictional person name resolves: {candidate.candidate_id}")
        return
    if candidate.template_id == "lift.member_briefing5_118house":
        rows = source_index["fixed"].get(candidate.params["person_id"], [])
        folded = [
            {key: row[key] for key in ("option", "result", "yes_count", "no_count", "motion_text")}
            for row in rows
        ]
        assert_briefing_rows(folded)
        if candidate.gold != briefing_fields(folded):
            raise ValueError(f"briefing gold differs from source: {candidate.candidate_id}")
        return
    if candidate.template_id == "lift.member_summary_118house":
        rows = source_index["fixed"].get(candidate.params["person_id"], [])
        counts = Counter(
            row["option"] if row["option"] in {"yea", "nay"} else "other" for row in rows
        )
        expected = {"yea": counts["yea"], "nay": counts["nay"], "other": counts["other"]}
        if candidate.gold != expected:
            raise ValueError(f"member-summary gold differs from source: {candidate.candidate_id}")
        return
    if candidate.template_id == "lift.pairwise2_118house":
        person_a, person_b = candidate.params["person_a"], candidate.params["person_b"]
        records = {
            person: {row["vote_event_id"]: row for row in source_index["fixed"].get(person, [])}
            for person in (person_a, person_b)
        }
        if candidate.gold != _pair_gold(records, person_a, person_b):
            raise ValueError(f"pairwise gold differs from source: {candidate.candidate_id}")
        return
    if candidate.template_id == "lift.covoting_118house":
        person_a, person_b = candidate.params["person_a"], candidate.params["person_b"]
        a = {row["vote_event_id"]: row for row in source_index["fixed"].get(person_a, [])}
        b = {row["vote_event_id"]: row for row in source_index["fixed"].get(person_b, [])}
        expected = sorted(
            event_id
            for event_id in set(a) & set(b)
            if {a[event_id]["option"], b[event_id]["option"]} == {"yea", "nay"}
        )
        if candidate.gold != expected:
            raise ValueError(f"covoting gold differs from source: {candidate.candidate_id}")
        return
    if candidate.template_id != "lift.party_at_vote":
        raise ValueError(f"unknown candidate template: {candidate.template_id}")

    person_id = candidate.params["person_id"]
    event_id = candidate.params["vote_event_id"]
    vote_year = int(candidate.params["vote_year"])
    fact = source_index["party_facts"].get((person_id, event_id))
    if (
        fact is None
        or fact["chamber"] != "house"
        or fact["congress"] != "119"
        or fact["vote_date"] > FROZEN_PARTY_CUTOFF
        or vote_year != FROZEN_PARTY_TRANSITION_YEAR
        or fact["vote_year"] != vote_year
    ):
        raise ValueError(f"party candidate source-window predicate fails: {candidate.candidate_id}")
    year_rows = source_index["party_year"].get((person_id, vote_year), [])
    by_event: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in year_rows:
        if int(row["vote_date"][:4]) != vote_year:
            raise ValueError(f"party year evidence leaks another year: {candidate.candidate_id}")
        if not (row["span_start_date"] <= row["vote_date"] < row["span_end_date"]):
            raise ValueError(f"party covering span does not cover vote: {candidate.candidate_id}")
        by_event[row["vote_event_id"]].append(row)
    exact = by_event.get(event_id, [])
    exact_parties = {row["span_party"] for row in exact}
    if len(exact) != 1 or len(exact_parties) != 1:
        raise ValueError(f"party candidate lacks one unique covering party: {candidate.candidate_id}")
    asof_party = next(iter(exact_parties))
    if candidate.gold != [asof_party]:
        raise ValueError(f"party gold differs from raw covering span: {candidate.candidate_id}")
    year_parties = {
        next(iter(parties))
        for rows in by_event.values()
        if len(parties := {row["span_party"] for row in rows}) == 1
    }
    snapshot_rows = source_index["party_snapshot"].get(person_id, [])
    snapshot_parties = {
        row["span_party"]
        for row in snapshot_rows
        if row["snapshot_date"] == FROZEN_PARTY_CUTOFF
        and row["span_start_date"] <= FROZEN_PARTY_CUTOFF < row["span_end_date"]
    }
    if len(snapshot_rows) != 1 or len(snapshot_parties) != 1:
        raise ValueError(f"party candidate lacks one cutoff-covering party: {candidate.candidate_id}")
    snapshot_party = next(iter(snapshot_parties))
    kind = candidate.params.get("kind")
    expected_stratum = f"party_at_vote_{kind}_answerable"
    if kind not in {"control", "switcher"} or candidate.stratum != expected_stratum:
        raise ValueError(f"party kind/stratum mapping fails: {candidate.candidate_id}")
    strict_fields = {"name", "asof_party", "snapshot_party", "kind"}
    if strict_fields <= set(fact):
        clean_name = re.sub(r"\s*\[[^\]]*\]\s*$", "", fact["name"]).strip()
        expected_prompt = (
            f"What party was {clean_name} representing when they voted on roll call {event_id}?"
        )
        if (
            candidate.params.get("congress") != "119"
            or candidate.params.get("chamber") != "house"
            or fact["asof_party"] != asof_party
            or fact["snapshot_party"] != snapshot_party
            or fact["kind"] != kind
            or candidate.prompt != expected_prompt
        ):
            raise ValueError(
                f"party candidate metadata differs from source: {candidate.candidate_id}"
            )
    if len(year_parties) <= 1:
        raise ValueError(f"party candidate is not from a transition year: {candidate.candidate_id}")
    if kind == "control" and asof_party != snapshot_party:
        raise ValueError(f"party control predicate fails: {candidate.candidate_id}")
    if kind == "switcher" and asof_party == snapshot_party:
        raise ValueError(f"party switcher predicate fails: {candidate.candidate_id}")


def load_verified_finalized_selection(repo: Path) -> FinalizedSelectionRecord:
    repo = repo.resolve()
    stored = repo / FINALIZED_SPEC_PATH
    payload = stored.read_bytes()
    record = FinalizedSelectionRecord.model_validate_json(payload)
    if canonical_json_bytes(record) != payload:
        raise ValueError("finalized selection spec is not canonical")
    checks = {
        PREREG_PATH: record.prereg_file_sha256,
        SUCCESSOR_PREREG_PATH: record.successor_prereg_file_sha256,
        BUILDER_PATH: record.builder_sha256,
        CONSTRUCTION_ADDENDUM_PATH: record.construction_addendum_sha256,
        BLOCKER_PATH: record.preserved_blocker_file_sha256,
        PORTABLE_ARCHIVE_PATH: record.portable_archive_sha256,
    }
    for relative, expected in checks.items():
        if sha256_bytes((repo / relative).read_bytes()) != expected:
            raise ValueError(f"finalized selection binding differs: {relative}")
    if _successor_commit_sha(repo) != record.successor_prereg_commit_sha:
        raise ValueError("successor prospective commit identity differs")
    with zipfile.ZipFile(repo / PORTABLE_ARCHIVE_PATH) as archive:
        if tuple(sorted(archive.namelist())) != tuple(sorted(ARCHIVE_MEMBERS)):
            raise ValueError("portable archive member set differs")
        manifest = json.loads(archive.read("manifest.json"))
        member_checks = {
            "candidate_pool.jsonl": record.candidate_pool_sha256,
            "source_snapshot.jsonl": record.source_snapshot_sha256,
            "exposure_decisions.jsonl": record.exposure_decisions_sha256,
            "selected_cases.jsonl": record.selection_set_sha256,
        }
        for name, expected in member_checks.items():
            if sha256_bytes(archive.read(name)) != expected:
                raise ValueError(f"portable archive member differs: {name}")
        if manifest["selection_set_sha256"] != record.selection_set_sha256:
            raise ValueError("portable manifest selection identity differs")
        source_rows = [
            json.loads(line) for line in archive.read("source_snapshot.jsonl").splitlines()
        ]
        source_index = _index_source_snapshot(source_rows)
        candidates = [
            SelectionCandidate.model_validate_json(line)
            for line in archive.read("candidate_pool.jsonl").splitlines()
        ]
        exposure_index, _exposure_meta = _build_exposure_index(repo)
        recomputed_decisions = [
            evaluate_candidate(candidate, exposure_index) for candidate in candidates
        ]
        if not all(decision.eligible for decision in recomputed_decisions):
            raise ValueError("portable candidate pool contains an ineligible candidate")
        archived_decisions = [
            CandidateDecision.model_validate_json(line)
            for line in archive.read("exposure_decisions.jsonl").splitlines()
        ]
        if archived_decisions != recomputed_decisions:
            raise ValueError("archived exposure decisions differ from recomputation")
        selected = [
            SelectionCandidate.model_validate_json(line)
            for line in archive.read("selected_cases.jsonl").splitlines()
        ]
        expected_selected = select_cases(
            candidates, exposure_index, expected_strata=SELECTION_STRATA
        )
        if tuple(selected) != expected_selected:
            raise ValueError("selected cases differ from committed hash-min recomputation")
        expected_counts = tuple(
            (
                stratum,
                sum(candidate.stratum == stratum for candidate in candidates),
                sum(
                    decision.candidate.stratum == stratum and decision.eligible
                    for decision in recomputed_decisions
                ),
            )
            for stratum in SELECTION_STRATA
        )
        recorded_counts = tuple(
            (item.stratum, item.candidate_count, item.eligible_count)
            for item in record.pool_counts
        )
        if recorded_counts != expected_counts:
            raise ValueError("recorded pool counts differ from recomputation")
        for candidate in candidates:
            _verify_candidate_predicates(candidate, source_index)
            evidence = _candidate_evidence_from_snapshot(candidate, source_index)
            if not evidence or _evidence_hash(evidence) != candidate.determining_evidence_sha256:
                raise ValueError(
                    f"candidate determining evidence differs: {candidate.candidate_id}"
                )
    return record


class FinalizedSelectionRecordV3(AuthorityModel):
    schema_version: Literal["u8b-checkpoint-selection-finalized/v3"] = (
        "u8b-checkpoint-selection-finalized/v3"
    )
    correction_prereg_path: Literal[V3_PREREG_PATH] = V3_PREREG_PATH
    correction_prereg_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    correction_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    correction_commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    builder_path: Literal[V3_BUILDER_PATH] = V3_BUILDER_PATH
    builder_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    v2_status: Literal["REJECTED/VERIFIER_FALSE_PASS"] = "REJECTED/VERIFIER_FALSE_PASS"
    database_snapshot: DatabaseSnapshotV3
    support_counts: tuple[SupportCountV3, ...]
    selected_cases: tuple[SelectedCaseV3, ...]
    support_candidates_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    support_decisions_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    capped_pool_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    selected_cases_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_snapshot_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    exposure_index_fingerprints: tuple[AxisFingerprint, ...]
    exposure_source_bindings: tuple[ExposureBindingV3, ...]
    u3_candidate_count: Literal[63] = 63
    round6_exposure_case_count: Literal[193] = 193
    historical_manifest_count: int = Field(gt=0)
    historical_declared_jsonl_count: int = Field(gt=0)
    portable_archive_path: Literal[V3_ARCHIVE_PATH] = V3_ARCHIVE_PATH
    portable_archive_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    read_only_repeatable_read: Literal[True] = True
    complete_uncapped_support_archived: Literal[True] = True
    global_hash_min_proved: Literal[True] = True
    model_outcomes_observed: Literal[False] = False
    provider_calls: Literal[0] = 0
    model_calls: Literal[0] = 0
    training_calls: Literal[0] = 0
    actual_cost_usd: Literal["0.00"] = "0.00"
    status: Literal["FINALIZED/V3/RECERTIFIED/OUTCOME_BLIND/LOCAL_ONLY"] = (
        "FINALIZED/V3/RECERTIFIED/OUTCOME_BLIND/LOCAL_ONLY"
    )
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact_v3(self) -> "FinalizedSelectionRecordV3":
        if tuple(item.stratum for item in self.support_counts) != SELECTION_STRATA:
            raise ValueError("v3 support counts are out of order")
        if tuple(item.stratum for item in self.selected_cases) != SELECTION_STRATA:
            raise ValueError("v3 selected cases are out of order")
        expected = sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
        if self.record_sha256 != expected:
            raise ValueError("v3 finalized selection digest differs")
        return self


def _candidate_core(candidate: SelectionCandidate) -> dict[str, Any]:
    return candidate.model_dump(mode="json", exclude={"determining_evidence_sha256"})


def _candidate_from_core(row: dict[str, Any]) -> SelectionCandidate:
    return SelectionCandidate(
        **row,
        determining_evidence_sha256=sha256_bytes(b""),
    )


def _expected_candidate_id(candidate: SelectionCandidate) -> str:
    return sha256_digest(
        {
            "stratum": candidate.stratum,
            "template_id": candidate.template_id,
            "params": candidate.params,
            "prompt": candidate.prompt,
            "gold": _jsonable(candidate.gold),
            "grader": candidate.grader,
            "is_refusal": candidate.is_refusal,
        }
    )


def _assert_candidate_identity_and_axes(candidate: SelectionCandidate) -> None:
    """Re-derive every candidate assertion used by exposure or selection."""

    if candidate.candidate_id != _expected_candidate_id(candidate):
        raise ValueError(f"candidate_id differs from authoritative fields: {candidate.candidate_id}")
    params = candidate.params
    target_members = tuple(
        str(params[key])
        for key in ("person_id", "person_a", "person_b")
        if isinstance(params.get(key), str) and _MEMBER_RE.fullmatch(str(params[key]))
    )
    if candidate.is_refusal:
        target_members = tuple(
            member
            for member in target_members
            if member not in set(candidate.fictional_components)
        )
    if candidate.supervised_target_member_ids != target_members:
        raise ValueError(f"candidate target members differ: {candidate.candidate_id}")
    semantic = _semantic_tuple(candidate.template_id, params, candidate.is_refusal)
    if candidate.semantic_entity_tuple != semantic:
        raise ValueError(f"candidate semantic tuple differs: {candidate.candidate_id}")
    authoritative = {
        "template_id": candidate.template_id,
        "params": params,
        "prompt": candidate.prompt,
        "gold": candidate.gold,
        "is_refusal": candidate.is_refusal,
    }
    axes = _extract_exposure_axes(authoritative, training=False)
    expected_pair = next(iter(axes.get("pair_bound_gold_sha256", ())), None)
    if candidate.pair_bound_gold_sha256 != expected_pair:
        raise ValueError(f"candidate pair-bound gold differs: {candidate.candidate_id}")
    expected_events = tuple(sorted(axes.get("task_specific_target_event_ids", ())))
    if tuple(sorted(candidate.task_specific_target_event_ids)) != expected_events:
        raise ValueError(f"candidate task-event identities differ: {candidate.candidate_id}")
    expected_fiction = tuple(sorted(axes.get("fictional_components", ())))
    if tuple(sorted(candidate.fictional_components)) != expected_fiction:
        raise ValueError(f"candidate fictional components differ: {candidate.candidate_id}")
    expected_refusal = next(iter(axes.get("refusal_target_identities", ())), None)
    if candidate.refusal_target_identity != expected_refusal:
        raise ValueError(f"candidate refusal identity differs: {candidate.candidate_id}")
    if candidate.ambiguity_candidate_ids:
        raise ValueError(f"v3 construction does not emit ambiguity IDs: {candidate.candidate_id}")


def _axis_fingerprints(index: ExposureIndex) -> tuple[AxisFingerprint, ...]:
    return tuple(
        AxisFingerprint(
            axis=axis,
            count=len(values),
            sha256=sha256_digest(sorted(values)),
        )
        for axis, values in sorted(
            (
                (name, getattr(index, name))
                for name in ExposureIndex.model_fields
                if name != "schema_version"
            ),
            key=lambda item: item[0],
        )
    )


def _normalize_exposure_binding(raw: dict[str, Any]) -> ExposureBindingV3:
    details = {key: value for key, value in raw.items() if key != "applicability_counts"}
    source_sha = raw.get("sha256") or raw.get("manifest_set_sha256")
    if not isinstance(source_sha, str):
        source_sha = sha256_digest(details)
    unit_count = next(
        (
            int(raw[key])
            for key in (
                "row_count",
                "declared_jsonl_count",
                "candidate_count",
                "case_count",
            )
            if key in raw
        ),
        0,
    )
    applicability = tuple(
        AxisFingerprint(
            axis=axis,
            count=int(count),
            sha256=sha256_digest(
                {"path": raw["path"], "axis": axis, "new_value_count": int(count)}
            ),
        )
        for axis, count in sorted(raw.get("applicability_counts", {}).items())
    )
    return ExposureBindingV3(
        path=raw["path"],
        role=raw["role"],
        source_sha256=source_sha,
        unit_count=unit_count,
        details_sha256=sha256_digest(details),
        applicability=applicability,
    )


def _normalized_exposure_meta(
    index: ExposureIndex, meta: dict[str, Any]
) -> tuple[tuple[AxisFingerprint, ...], tuple[ExposureBindingV3, ...]]:
    return (
        _axis_fingerprints(index),
        tuple(_normalize_exposure_binding(item) for item in meta["bindings"]),
    )


def _write_v3_archive(path: Path, members: dict[str, bytes]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name in V3_ARCHIVE_MEMBERS:
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, members[name], compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)


def _v3_correction_commit_sha(repo: Path) -> str:
    result = subprocess.run(
        ["git", "log", "-1", "--format=%H", "--", V3_PREREG_PATH],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )
    commit_sha = result.stdout.strip()
    if not re.fullmatch(r"[0-9a-f]{40}", commit_sha):
        raise ValueError("v3 correction prereg is not committed")
    for relative in (
        V3_PREREG_PATH,
        "docs/plans/2026-07-18-u8b-selection-recertification-v3-correction.md",
        "lab/qualification/u8b_selection_recertification_v3.py",
        V3_BUILDER_PATH,
    ):
        committed = subprocess.run(
            ["git", "show", f"{commit_sha}:{relative}"],
            cwd=repo,
            check=True,
            capture_output=True,
        ).stdout
        if committed != (repo / relative).read_bytes():
            raise ValueError(f"v3 prospective binding differs from commit: {relative}")
    return commit_sha


def _decision_row(decision: CandidateDecision) -> dict[str, Any]:
    return {
        "candidate_id": decision.candidate.candidate_id,
        "eligible": decision.eligible,
        "rejection_reasons": list(decision.rejection_reasons),
        "audit_overlaps": list(decision.audit_overlaps),
    }


def _support_counts(
    support: list[SelectionCandidate], decisions: list[CandidateDecision]
) -> tuple[SupportCountV3, ...]:
    decision_by_id = {item.candidate.candidate_id: item for item in decisions}
    return tuple(
        SupportCountV3(
            stratum=stratum,
            support_count=sum(item.stratum == stratum for item in support),
            eligible_count=sum(
                item.stratum == stratum and decision_by_id[item.candidate_id].eligible
                for item in support
            ),
            capped_count=min(
                POOL_PER_STRATUM,
                sum(
                    item.stratum == stratum and decision_by_id[item.candidate_id].eligible
                    for item in support
                ),
            ),
        )
        for stratum in SELECTION_STRATA
    )


def finalize_selection_v3(repo: Path) -> FinalizedSelectionRecordV3:
    repo = repo.resolve()
    prereg_bytes = (repo / V3_PREREG_PATH).read_bytes()
    prereg = SelectionRecertificationV3Prereg.model_validate_json(prereg_bytes)
    commit_sha = _v3_correction_commit_sha(repo)
    if prereg.builder_sha256 != sha256_bytes((repo / V3_BUILDER_PATH).read_bytes()):
        raise ValueError("v3 correction does not bind this builder")
    index, exposure_meta = _build_exposure_index(repo)
    exposure_fingerprints, exposure_bindings = _normalized_exposure_meta(index, exposure_meta)
    conn = psycopg2.connect(get_db_url())
    try:
        conn.set_session(readonly=True, isolation_level="REPEATABLE READ", autocommit=False)
        cur = conn.cursor()
        observed_snapshot = compute_database_snapshot(cur)
        if observed_snapshot != prereg.frozen_database_snapshot:
            raise ValueError("live database differs from frozen v3 snapshot")
        pool, source_rows, _pool_decisions, support, support_decisions = _materialize_pool(
            cur, index
        )
        conn.rollback()
    finally:
        conn.close()
    if len({item.candidate_id for item in support}) != len(support):
        raise ValueError("v3 support candidate IDs are not unique")
    for candidate in support:
        _assert_candidate_identity_and_axes(candidate)
    decisions_by_id = {item.candidate.candidate_id: item for item in support_decisions}
    expected_pool_ids = [
        candidate.candidate_id
        for stratum in SELECTION_STRATA
        for candidate in sorted(
            [
                item
                for item in support
                if item.stratum == stratum and decisions_by_id[item.candidate_id].eligible
            ],
            key=_selection_key,
        )[:POOL_PER_STRATUM]
    ]
    if [item.candidate_id for item in pool] != expected_pool_ids:
        raise ValueError("capped pool is not the global eligible hash prefix")
    selected = select_cases(pool, index, expected_strata=SELECTION_STRATA)
    source_index = _index_source_snapshot(source_rows)
    for candidate in pool:
        _assert_candidate_identity_and_axes(candidate)
        _verify_candidate_predicates(candidate, source_index)
        evidence = _candidate_evidence_from_snapshot(candidate, source_index)
        if not evidence or _evidence_hash(evidence) != candidate.determining_evidence_sha256:
            raise ValueError(f"candidate evidence differs: {candidate.candidate_id}")
    selected_summaries = tuple(
        SelectedCaseV3(
            stratum=item.stratum,
            candidate_id=item.candidate_id,
            determining_evidence_sha256=item.determining_evidence_sha256,
            audit_overlaps=decisions_by_id[item.candidate_id].audit_overlaps,
        )
        for item in selected
    )
    support_payload = _jsonl([_candidate_core(item) for item in support])
    decision_payload = _jsonl([_decision_row(item) for item in support_decisions])
    pool_payload = _jsonl([item.model_dump(mode="json") for item in pool])
    source_payload = _jsonl(source_rows)
    selected_payload = _jsonl([item.model_dump(mode="json") for item in selected])
    counts = _support_counts(support, support_decisions)
    manifest = PortableManifestV3(
        correction_commit_sha=commit_sha,
        correction_record_sha256=prereg.record_sha256,
        database_snapshot=observed_snapshot,
        support_counts=counts,
        selected_cases=selected_summaries,
        support_candidates_sha256=sha256_bytes(support_payload),
        support_decisions_sha256=sha256_bytes(decision_payload),
        capped_pool_sha256=sha256_bytes(pool_payload),
        selected_cases_sha256=sha256_bytes(selected_payload),
        source_snapshot_sha256=sha256_bytes(source_payload),
        exposure_index_fingerprints=exposure_fingerprints,
        exposure_source_bindings=exposure_bindings,
        historical_manifest_count=exposure_meta["historical_manifest_count"],
        historical_declared_jsonl_count=exposure_meta["historical_declared_jsonl_count"],
    )
    members = {
        "support_candidates.jsonl": support_payload,
        "support_decisions.jsonl": decision_payload,
        "capped_pool.jsonl": pool_payload,
        "source_snapshot.jsonl": source_payload,
        "selected_cases.jsonl": selected_payload,
        "manifest.json": canonical_json_bytes(manifest),
    }
    archive_path = repo / V3_ARCHIVE_PATH
    _write_v3_archive(archive_path, members)
    values = {
        "correction_prereg_sha256": sha256_bytes(prereg_bytes),
        "correction_record_sha256": prereg.record_sha256,
        "correction_commit_sha": commit_sha,
        "builder_sha256": sha256_bytes((repo / V3_BUILDER_PATH).read_bytes()),
        "database_snapshot": observed_snapshot,
        "support_counts": counts,
        "selected_cases": selected_summaries,
        "support_candidates_sha256": manifest.support_candidates_sha256,
        "support_decisions_sha256": manifest.support_decisions_sha256,
        "capped_pool_sha256": manifest.capped_pool_sha256,
        "selected_cases_sha256": manifest.selected_cases_sha256,
        "source_snapshot_sha256": manifest.source_snapshot_sha256,
        "exposure_index_fingerprints": exposure_fingerprints,
        "exposure_source_bindings": exposure_bindings,
        "historical_manifest_count": exposure_meta["historical_manifest_count"],
        "historical_declared_jsonl_count": exposure_meta["historical_declared_jsonl_count"],
        "portable_archive_sha256": sha256_bytes(archive_path.read_bytes()),
    }
    draft = FinalizedSelectionRecordV3.model_construct(**values, record_sha256="0" * 64)
    payload = draft.model_dump(mode="python", exclude={"record_sha256"})
    record = FinalizedSelectionRecordV3(**payload, record_sha256=sha256_digest(payload))
    atomic_write(repo / V3_FINALIZED_PATH, canonical_json_bytes(record))
    return record


def load_verified_finalized_selection_v3(
    repo: Path,
    *,
    exposure_context: tuple[ExposureIndex, dict[str, Any]] | None = None,
) -> FinalizedSelectionRecordV3:
    repo = repo.resolve()
    record_bytes = (repo / V3_FINALIZED_PATH).read_bytes()
    record = FinalizedSelectionRecordV3.model_validate_json(record_bytes)
    if canonical_json_bytes(record) != record_bytes:
        raise ValueError("v3 finalized record is not canonical")
    prereg_bytes = (repo / V3_PREREG_PATH).read_bytes()
    prereg = SelectionRecertificationV3Prereg.model_validate_json(prereg_bytes)
    if record.correction_prereg_sha256 != sha256_bytes(prereg_bytes):
        raise ValueError("v3 correction prereg file binding differs")
    if record.correction_record_sha256 != prereg.record_sha256:
        raise ValueError("v3 correction record binding differs")
    if record.builder_sha256 != sha256_bytes((repo / V3_BUILDER_PATH).read_bytes()):
        raise ValueError("v3 builder binding differs")
    if _v3_correction_commit_sha(repo) != record.correction_commit_sha:
        raise ValueError("v3 correction commit binding differs")
    archive_path = repo / V3_ARCHIVE_PATH
    if sha256_bytes(archive_path.read_bytes()) != record.portable_archive_sha256:
        raise ValueError("v3 archive binding differs")
    with zipfile.ZipFile(archive_path) as archive:
        if tuple(sorted(archive.namelist())) != tuple(sorted(V3_ARCHIVE_MEMBERS)):
            raise ValueError("v3 archive member set differs")
        raw = {name: archive.read(name) for name in V3_ARCHIVE_MEMBERS}
    manifest = PortableManifestV3.model_validate_json(raw["manifest.json"])
    if canonical_json_bytes(manifest) != raw["manifest.json"]:
        raise ValueError("v3 manifest is not canonical")
    member_hashes = {
        "support_candidates_sha256": sha256_bytes(raw["support_candidates.jsonl"]),
        "support_decisions_sha256": sha256_bytes(raw["support_decisions.jsonl"]),
        "capped_pool_sha256": sha256_bytes(raw["capped_pool.jsonl"]),
        "selected_cases_sha256": sha256_bytes(raw["selected_cases.jsonl"]),
        "source_snapshot_sha256": sha256_bytes(raw["source_snapshot.jsonl"]),
    }
    for field, actual in member_hashes.items():
        if getattr(manifest, field) != actual or getattr(record, field) != actual:
            raise ValueError(f"v3 member binding differs: {field}")
    compared_fields = (
        "correction_commit_sha",
        "correction_record_sha256",
        "v2_status",
        "database_snapshot",
        "support_counts",
        "selected_cases",
        "exposure_index_fingerprints",
        "exposure_source_bindings",
        "u3_candidate_count",
        "round6_exposure_case_count",
        "historical_manifest_count",
        "historical_declared_jsonl_count",
        "read_only_repeatable_read",
        "complete_uncapped_support_archived",
        "global_hash_min_proved",
        "model_outcomes_observed",
        "provider_calls",
        "model_calls",
        "training_calls",
        "actual_cost_usd",
    )
    for field in compared_fields:
        if getattr(manifest, field) != getattr(record, field):
            raise ValueError(f"v3 manifest/record field differs: {field}")
    if manifest.database_snapshot != FROZEN_DATABASE_SNAPSHOT:
        raise ValueError("v3 manifest database snapshot differs from frozen authority")
    index, exposure_meta = exposure_context or _build_exposure_index(repo)
    fingerprints, bindings = _normalized_exposure_meta(index, exposure_meta)
    if fingerprints != manifest.exposure_index_fingerprints:
        raise ValueError("v3 exposure-index fingerprints differ")
    if bindings != manifest.exposure_source_bindings:
        raise ValueError("v3 exposure source bindings differ")
    if (
        exposure_meta["historical_manifest_count"] != manifest.historical_manifest_count
        or exposure_meta["historical_declared_jsonl_count"]
        != manifest.historical_declared_jsonl_count
    ):
        raise ValueError("v3 exposure source counts differ")
    support = [
        _candidate_from_core(json.loads(line))
        for line in raw["support_candidates.jsonl"].splitlines()
    ]
    if len({item.candidate_id for item in support}) != len(support):
        raise ValueError("v3 support candidate IDs are not unique")
    for candidate in support:
        _assert_candidate_identity_and_axes(candidate)
    decision_rows = [json.loads(line) for line in raw["support_decisions.jsonl"].splitlines()]
    recomputed = [_decision_row(evaluate_candidate(item, index)) for item in support]
    if decision_rows != recomputed:
        raise ValueError("v3 support decisions differ from recomputation")
    decisions = [evaluate_candidate(item, index) for item in support]
    if _support_counts(support, decisions) != manifest.support_counts:
        raise ValueError("v3 support counts differ from recomputation")
    by_id = {item.candidate_id: item for item in support}
    decision_by_id = {item.candidate.candidate_id: item for item in decisions}
    expected_pool_ids = [
        candidate.candidate_id
        for stratum in SELECTION_STRATA
        for candidate in sorted(
            [
                item
                for item in support
                if item.stratum == stratum and decision_by_id[item.candidate_id].eligible
            ],
            key=_selection_key,
        )[:POOL_PER_STRATUM]
    ]
    pool = [
        SelectionCandidate.model_validate_json(line)
        for line in raw["capped_pool.jsonl"].splitlines()
    ]
    if [item.candidate_id for item in pool] != expected_pool_ids:
        raise ValueError("v3 capped pool is not the global eligible hash prefix")
    source_rows = [json.loads(line) for line in raw["source_snapshot.jsonl"].splitlines()]
    source_index = _index_source_snapshot(source_rows)
    for candidate in support:
        _verify_candidate_predicates(candidate, source_index)
    for candidate in pool:
        if _candidate_core(candidate) != _candidate_core(by_id[candidate.candidate_id]):
            raise ValueError(f"v3 capped candidate differs from support: {candidate.candidate_id}")
        evidence = _candidate_evidence_from_snapshot(candidate, source_index)
        if not evidence or _evidence_hash(evidence) != candidate.determining_evidence_sha256:
            raise ValueError(f"v3 capped evidence differs: {candidate.candidate_id}")
    selected = [
        SelectionCandidate.model_validate_json(line)
        for line in raw["selected_cases.jsonl"].splitlines()
    ]
    expected_selected = select_cases(pool, index, expected_strata=SELECTION_STRATA)
    if tuple(selected) != expected_selected:
        raise ValueError("v3 selected cases differ from global hash-min proof")
    summaries = tuple(
        SelectedCaseV3(
            stratum=item.stratum,
            candidate_id=item.candidate_id,
            determining_evidence_sha256=item.determining_evidence_sha256,
            audit_overlaps=decision_by_id[item.candidate_id].audit_overlaps,
        )
        for item in selected
    )
    if summaries != manifest.selected_cases or summaries != record.selected_cases:
        raise ValueError("v3 selected-case summaries differ")
    return record


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--v3", action="store_true")
    args = parser.parse_args()
    if args.v3:
        record = (
            load_verified_finalized_selection_v3(args.repo)
            if args.verify
            else finalize_selection_v3(args.repo)
        )
    else:
        record = (
            load_verified_finalized_selection(args.repo)
            if args.verify
            else finalize_selection(args.repo)
        )
    print(f"{record.status}: {record.record_sha256}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "ARCHIVE_MEMBERS",
    "FinalizedSelectionRecord",
    "FinalizedSelectionRecordV3",
    "V3_ARCHIVE_MEMBERS",
    "finalize_selection",
    "finalize_selection_v3",
    "load_verified_finalized_selection",
    "load_verified_finalized_selection_v3",
]
