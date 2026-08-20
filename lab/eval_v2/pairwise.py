"""Source-backed semantics for the clean pairwise evaluation slice.

This module deliberately reads historical artifacts as data.  It does not import or
execute the legacy qualification runtime.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any
from zipfile import ZipFile

from lab.eval_v2.contracts import (
    AdmissionVerdict,
    AnswerVerdict,
    EvidenceState,
    OutcomeOwner,
    QualificationVerdict,
    SampleEvaluation,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
INVENTORY_PATH = REPO_ROOT / "lab/eval_v2/fixtures/u8b_pairwise_inventory_v1.json"

DEV_SPLIT_SALT = "round2r-condorcet-2026-07-02"
TRAIN_SPLIT_SALT = "round4-trainsplit-2026-07-05"


@dataclass(frozen=True, slots=True)
class PairwiseGold:
    agreements: int
    shared_events: int


@dataclass(frozen=True, slots=True)
class VoteRecord:
    event_id: str
    option: str


@dataclass(frozen=True, slots=True)
class MemberEvidence:
    person_id: str
    queried_as: str
    state: EvidenceState
    complete: bool
    records: tuple[VoteRecord, ...]


@dataclass(frozen=True, slots=True)
class PairwiseSubmission:
    refused: bool
    agreements: int | None = None
    shared_events: int | None = None


@dataclass(frozen=True, slots=True)
class PairwiseCandidate:
    position: int
    candidate_id: str
    prompt: str
    person_a: str
    person_b: str | None
    is_refusal: bool
    stored_gold: PairwiseGold | str
    split: str | None
    train_split: str | None
    ambiguity_candidate_ids: tuple[str, ...]
    fictional_components: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SourceSnapshot:
    people: Mapping[str, str]
    votes: Mapping[str, tuple[VoteRecord, ...]]
    selected: Mapping[str, Mapping[str, Any]]
    source_sha256: str
    selected_sha256: str
    provenance_valid: bool


def snapshot_person_id_lookup_payload(
    source: SourceSnapshot,
    person_id: str,
    congress: str,
    chamber: str,
) -> dict[str, object]:
    """Return the authoritative exact-ID contract for the frozen 118-house snapshot."""

    person_id = person_id.strip()
    if not person_id:
        return {"error": "person_id must be a non-empty string."}
    if congress != "118" or chamber != "house":
        return {"error": f"Voting scope unavailable in {chamber} Congress {congress}."}
    person_name = source.people.get(person_id)
    person = (
        {"person_id": person_id, "name": person_name}
        if person_name is not None and source.votes.get(person_id)
        else None
    )
    return {
        "status": "found" if person is not None else "not_found",
        "person": person,
        "scope": {"congress": congress, "chamber": chamber},
    }


@dataclass(frozen=True, slots=True)
class PairwiseAuditRow:
    candidate: PairwiseCandidate
    recomputed_gold: PairwiseGold | str
    stored_gold_matches: bool
    canonical_evidence: tuple[MemberEvidence, ...]
    checks: tuple[tuple[str, bool], ...]
    reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PairwiseAudit:
    rows: tuple[PairwiseAuditRow, ...]
    _source: SourceSnapshot = field(repr=False, compare=False)

    @property
    def source(self) -> SourceSnapshot:
        return self._source

    @property
    def failure_reasons(self) -> tuple[str, ...]:
        return tuple(
            f"{row.candidate.candidate_id}:{reason}" for row in self.rows for reason in row.reasons
        )

    def audit_candidate(self, candidate: PairwiseCandidate) -> PairwiseAuditRow:
        return _audit_candidate(candidate, self._source)


def _repo_path(relative_path: str) -> Path:
    path = (REPO_ROOT / relative_path).resolve()
    if REPO_ROOT not in path.parents:
        raise ValueError(f"artifact path escapes repository: {relative_path}")
    return path


def _read_json(path: Path) -> Mapping[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"expected JSON object: {path}")
    return value


def _decode_jsonl_line(line: bytes) -> Mapping[str, Any]:
    value = json.loads(line)
    if not isinstance(value, dict):
        raise ValueError("expected JSONL objects")
    return value


def _freeze_mapping(values: Mapping[str, Any]) -> Mapping[str, Any]:
    return MappingProxyType(dict(values))


def load_source_snapshot(
    inventory: Mapping[str, Any] | None = None,
    *,
    candidate_ids: Collection[str] | None = None,
) -> SourceSnapshot:
    """Load and integrity-check the frozen source, optionally retaining selected candidates.

    Archive members are always streamed and hashed in full. Candidate filtering only limits the
    identities and member vote rows retained in memory.
    """

    inventory = inventory or _read_json(INVENTORY_PATH)
    source_spec = inventory["source_snapshot"]
    archive_path = _repo_path(str(source_spec["archive_path"]))
    required = tuple(str(name) for name in source_spec["required_members"])

    requested_ids = None if candidate_ids is None else {str(value) for value in candidate_ids}
    selected: dict[str, Mapping[str, Any]] = {}
    target_person_ids: set[str] | None = None if requested_ids is None else set()
    people: dict[str, str] = {}
    votes: dict[str, list[VoteRecord]] = {}

    with ZipFile(archive_path) as archive:
        missing = sorted(set(required) - set(archive.namelist()))
        if missing:
            raise ValueError(f"portable source archive is missing: {missing}")
        manifest = json.loads(archive.read("manifest.json"))
        selected_hash = hashlib.sha256()
        with archive.open("selected_identities.jsonl") as selected_file:
            for line in selected_file:
                selected_hash.update(line)
                row = _decode_jsonl_line(line)
                candidate_id = str(row.get("candidate_id", ""))
                if row.get("template_id") != "lift.pairwise2_118house" or (
                    requested_ids is not None and candidate_id not in requested_ids
                ):
                    continue
                selected[candidate_id] = _freeze_mapping(row)
                if target_person_ids is not None:
                    params = row["params"]
                    target_person_ids.add(str(params["person_a"]))
                    if params.get("person_b") is not None:
                        target_person_ids.add(str(params["person_b"]))
                    target_person_ids.update(
                        str(value) for value in row.get("ambiguity_candidate_ids", ())
                    )

        if requested_ids is not None:
            missing_candidates = sorted(requested_ids - set(selected))
            if missing_candidates:
                raise ValueError(f"missing frozen candidates: {missing_candidates}")

        source_hash = hashlib.sha256()
        with archive.open("source_snapshot.jsonl") as source_file:
            for line in source_file:
                source_hash.update(line)
                row = _decode_jsonl_line(line)
                person_id = str(row.get("person_id", ""))
                if target_person_ids is not None and person_id not in target_person_ids:
                    continue
                source_type = row.get("source_type")
                if source_type == "person":
                    people[person_id] = str(row["name"])
                elif source_type == "bill_linked_118_vote":
                    votes.setdefault(person_id, []).append(
                        VoteRecord(
                            event_id=str(row["vote_event_id"]),
                            option=str(row["option"]).casefold(),
                        )
                    )

    source_sha256 = source_hash.hexdigest()
    selected_sha256 = selected_hash.hexdigest()
    provenance_valid = (
        manifest.get("source_snapshot_sha256") == source_sha256
        and manifest.get("selected_identities_sha256") == selected_sha256
        and source_spec.get("source_snapshot_sha256") == source_sha256
        and source_spec.get("selected_identities_sha256") == selected_sha256
        and manifest.get("provider_calls") == 0
        and manifest.get("training_calls") == 0
    )

    frozen_votes = {
        person_id: tuple(sorted(records, key=lambda record: record.event_id))
        for person_id, records in votes.items()
    }
    return SourceSnapshot(
        people=MappingProxyType(people),
        votes=MappingProxyType(frozen_votes),
        selected=MappingProxyType(selected),
        source_sha256=source_sha256,
        selected_sha256=selected_sha256,
        provenance_valid=provenance_valid,
    )


def _member_split(person_id: str) -> str:
    digest = hashlib.sha256(f"{DEV_SPLIT_SALT}:{person_id}".encode()).hexdigest()
    return "dev" if int(digest[:8], 16) % 5 < 4 else "holdout"


def _member_train_split(person_id: str) -> str:
    if _member_split(person_id) != "dev":
        return "not_dev"
    digest = hashlib.sha256(f"{TRAIN_SPLIT_SALT}:{person_id}".encode()).hexdigest()
    return "train" if int(digest[:8], 16) % 4 < 3 else "eval"


def _pair_train_split(person_a: str, person_b: str) -> str:
    a = _member_train_split(person_a)
    b = _member_train_split(person_b)
    return a if a == b else "mixed"


def _parse_gold(raw: object, *, refusal: bool) -> PairwiseGold | str:
    if refusal:
        if raw != "not_in_the_data":
            raise ValueError(f"invalid refusal gold: {raw!r}")
        return "not_in_the_data"
    if not isinstance(raw, dict):
        raise ValueError("answerable pairwise gold must be an object")
    return PairwiseGold(
        agreements=int(raw["agreements"]),
        shared_events=int(raw["shared_events"]),
    )


def load_candidates(
    inventory: Mapping[str, Any] | None = None,
    source: SourceSnapshot | None = None,
    candidate_ids: Collection[str] | None = None,
) -> tuple[PairwiseCandidate, ...]:
    inventory = inventory or _read_json(INVENTORY_PATH)
    source = source or load_source_snapshot(inventory, candidate_ids=candidate_ids)
    protocol = _read_json(_repo_path(str(inventory["protocol_path"])))
    bounds = inventory["logical_positions"]
    first, last = int(bounds["first"]), int(bounds["last"])
    schedule = {int(row["position"]): str(row["candidate_id"]) for row in protocol["schedule"]}

    requested_ids = None if candidate_ids is None else {str(value) for value in candidate_ids}
    scheduled_requested: set[str] = set()
    candidates: list[PairwiseCandidate] = []
    for position in range(first, last + 1):
        candidate_id = schedule.get(position)
        if requested_ids is not None and candidate_id not in requested_ids:
            continue
        if candidate_id is None or candidate_id not in source.selected:
            raise ValueError(f"missing frozen candidate for position {position}")
        scheduled_requested.add(candidate_id)
        row = source.selected[candidate_id]
        params = row["params"]
        candidates.append(
            PairwiseCandidate(
                position=position,
                candidate_id=candidate_id,
                prompt=str(row["prompt"]),
                person_a=str(params["person_a"]),
                person_b=(str(params["person_b"]) if params.get("person_b") is not None else None),
                is_refusal=bool(row["is_refusal"]),
                stored_gold=_parse_gold(row["gold"], refusal=bool(row["is_refusal"])),
                split=str(params["split"]) if params.get("split") is not None else None,
                train_split=(
                    str(params["train_split"]) if params.get("train_split") is not None else None
                ),
                ambiguity_candidate_ids=tuple(
                    str(value) for value in row.get("ambiguity_candidate_ids", ())
                ),
                fictional_components=tuple(
                    str(value) for value in row.get("fictional_components", ())
                ),
            )
        )
    if requested_ids is not None:
        missing_scheduled = sorted(requested_ids - scheduled_requested)
        if missing_scheduled:
            raise ValueError(f"candidates are outside the frozen schedule: {missing_scheduled}")
    return tuple(candidates)


def recompute_pairwise(
    person_a: str,
    person_b: str,
    votes: Mapping[str, tuple[VoteRecord, ...]],
) -> PairwiseGold:
    """Compute pairwise totals directly from frozen vote records."""

    a = {
        record.event_id: record.option
        for record in votes.get(person_a, ())
        if record.option in {"yea", "nay"}
    }
    b = {
        record.event_id: record.option
        for record in votes.get(person_b, ())
        if record.option in {"yea", "nay"}
    }
    shared = sorted(set(a) & set(b))
    return PairwiseGold(
        agreements=sum(a[event_id] == b[event_id] for event_id in shared),
        shared_events=len(shared),
    )


def _canonical_evidence(
    candidate: PairwiseCandidate, source: SourceSnapshot
) -> tuple[MemberEvidence, ...]:
    if candidate.is_refusal:
        return (
            MemberEvidence(
                person_id=candidate.person_a,
                queried_as=candidate.person_a,
                state=EvidenceState.COMPLETE_EMPTY,
                complete=True,
                records=(),
            ),
        )
    assert candidate.person_b is not None
    return tuple(
        MemberEvidence(
            person_id=person_id,
            queried_as=source.people[person_id],
            state=EvidenceState.OBSERVED,
            complete=True,
            records=source.votes[person_id],
        )
        for person_id in (candidate.person_a, candidate.person_b)
    )


def _audit_candidate(candidate: PairwiseCandidate, source: SourceSnapshot) -> PairwiseAuditRow:
    reasons: list[str] = []
    checks: dict[str, bool] = {
        "source_provenance": source.provenance_valid,
        "unambiguous": not candidate.ambiguity_candidate_ids,
    }

    if candidate.is_refusal:
        checks.update(
            {
                "refusal_has_one_target": candidate.person_b is None,
                "refusal_target_absent": candidate.person_a not in source.people,
                "refusal_target_declared_fictional": (
                    candidate.person_a in candidate.fictional_components
                ),
                "split_assignment": True,
                "tool_reachability": True,
            }
        )
        recomputed: PairwiseGold | str = "not_in_the_data"
    else:
        if candidate.person_b is None:
            checks.update(
                {
                    "two_source_members_exist": False,
                    "split_assignment": False,
                    "tool_reachability": False,
                }
            )
            recomputed = PairwiseGold(agreements=0, shared_events=0)
        else:
            missing = [
                person_id
                for person_id in (candidate.person_a, candidate.person_b)
                if person_id not in source.people
            ]
            unreachable = [
                person_id
                for person_id in (candidate.person_a, candidate.person_b)
                if person_id not in source.votes
            ]
            recomputed = recompute_pairwise(candidate.person_a, candidate.person_b, source.votes)
            checks.update(
                {
                    "two_source_members_exist": not missing,
                    "tool_reachability": not unreachable,
                    "split_assignment": (
                        candidate.split == "dev"
                        and all(
                            _member_split(person_id) == "dev"
                            for person_id in (candidate.person_a, candidate.person_b)
                        )
                        and candidate.train_split
                        == _pair_train_split(candidate.person_a, candidate.person_b)
                    ),
                }
            )

    stored_matches = recomputed == candidate.stored_gold
    checks["stored_gold_matches"] = stored_matches
    reason_names = {
        "source_provenance": "source_provenance_invalid",
        "unambiguous": "declared_ambiguity",
        "refusal_has_one_target": "refusal_has_second_member",
        "refusal_target_absent": "refusal_target_exists",
        "refusal_target_declared_fictional": "refusal_target_not_declared_fictional",
        "two_source_members_exist": "source_member_missing",
        "tool_reachability": "tool_unreachable",
        "split_assignment": "split_assignment_mismatch",
        "stored_gold_matches": "stored_gold_mismatch",
    }
    reasons.extend(reason_names[name] for name, passed in checks.items() if not passed)

    evidence: tuple[MemberEvidence, ...]
    try:
        evidence = _canonical_evidence(candidate, source)
    except KeyError:
        evidence = ()
    return PairwiseAuditRow(
        candidate=candidate,
        recomputed_gold=recomputed,
        stored_gold_matches=stored_matches,
        canonical_evidence=evidence,
        checks=tuple(checks.items()),
        reasons=tuple(reasons),
    )


def load_pairwise_audit(
    candidate_ids: Collection[str] | None = None,
) -> PairwiseAudit:
    inventory = _read_json(INVENTORY_PATH)
    source = load_source_snapshot(inventory, candidate_ids=candidate_ids)
    candidates = load_candidates(inventory, source, candidate_ids)
    rows = tuple(_audit_candidate(candidate, source) for candidate in candidates)

    counts = inventory["expected_counts"]
    if candidate_ids is None and len(rows) != int(counts["total"]):
        raise ValueError("pairwise population count differs from frozen inventory")
    if len({row.candidate.candidate_id for row in rows}) != len(rows):
        raise ValueError("duplicate pairwise candidate identity")
    if len({row.candidate.position for row in rows}) != len(rows):
        raise ValueError("duplicate pairwise logical position")
    return PairwiseAudit(rows=rows, _source=source)


def _aggregate_evidence_state(
    evidence: tuple[MemberEvidence, ...],
) -> EvidenceState:
    if not evidence:
        return EvidenceState.NOT_QUERIED
    precedence = (
        EvidenceState.TOOL_ERROR,
        EvidenceState.TRUNCATED,
        EvidenceState.SCOPE_UNAVAILABLE,
        EvidenceState.NOT_QUERIED,
        EvidenceState.COMPLETE_EMPTY,
    )
    states = {item.state for item in evidence}
    return next((state for state in precedence if state in states), EvidenceState.OBSERVED)


def evaluate_pairwise(
    candidate: PairwiseCandidate,
    gold: PairwiseGold | str,
    submission: PairwiseSubmission,
    evidence: tuple[MemberEvidence, ...],
) -> SampleEvaluation:
    """Compose grading, evidence qualification, and corpus admission once."""

    evidence_state = _aggregate_evidence_state(evidence)
    if evidence_state is EvidenceState.TOOL_ERROR:
        return SampleEvaluation(
            answer_verdict=AnswerVerdict.NOT_EVALUATED,
            evidence_qualification=QualificationVerdict.NOT_EVALUATED,
            corpus_admission=AdmissionVerdict.NOT_EVALUATED,
            evidence_state=evidence_state,
            owner=OutcomeOwner.APPARATUS,
            reason="legislative tool error",
        )

    if candidate.is_refusal:
        answer_pass = submission.refused and gold == "not_in_the_data"
        proving_row = next(
            (item for item in evidence if item.person_id == candidate.person_a), None
        )
        evidence_pass = bool(
            answer_pass
            and proving_row is not None
            and proving_row.complete
            and proving_row.state is EvidenceState.COMPLETE_EMPTY
            and not proving_row.records
        )
    else:
        answer_pass = bool(
            not submission.refused
            and isinstance(gold, PairwiseGold)
            and submission.agreements == gold.agreements
            and submission.shared_events == gold.shared_events
        )
        required_ids = {candidate.person_a, candidate.person_b}
        by_id = {item.person_id: item for item in evidence}
        complete = all(
            person_id is not None
            and person_id in by_id
            and by_id[person_id].complete
            and by_id[person_id].state is EvidenceState.OBSERVED
            for person_id in required_ids
        )
        if complete and candidate.person_b is not None:
            derived = recompute_pairwise(
                candidate.person_a,
                candidate.person_b,
                {
                    person_id: by_id[person_id].records
                    for person_id in required_ids
                    if person_id is not None
                },
            )
            evidence_pass = bool(
                not submission.refused
                and derived.agreements == submission.agreements
                and derived.shared_events == submission.shared_events
            )
        else:
            evidence_pass = False

    answer_verdict = AnswerVerdict.PASS if answer_pass else AnswerVerdict.FAIL
    qualification = QualificationVerdict.PASS if evidence_pass else QualificationVerdict.FAIL
    admission = AdmissionVerdict.ADMIT if answer_pass and evidence_pass else AdmissionVerdict.REJECT
    reason = None
    if not answer_pass:
        reason = "answer_mismatch"
    elif not evidence_pass:
        reason = {
            EvidenceState.NOT_QUERIED: "evidence_not_queried",
            EvidenceState.SCOPE_UNAVAILABLE: "evidence_scope_unavailable",
            EvidenceState.TRUNCATED: "evidence_observation_invalid",
        }.get(evidence_state, "evidence_does_not_completely_support_answer")
    return SampleEvaluation(
        answer_verdict=answer_verdict,
        evidence_qualification=qualification,
        corpus_admission=admission,
        evidence_state=evidence_state,
        owner=OutcomeOwner.MODEL,
        reason=reason,
    )


def canonical_submission(row: PairwiseAuditRow) -> PairwiseSubmission:
    if row.candidate.is_refusal:
        return PairwiseSubmission(refused=True)
    assert isinstance(row.recomputed_gold, PairwiseGold)
    return PairwiseSubmission(
        refused=False,
        agreements=row.recomputed_gold.agreements,
        shared_events=row.recomputed_gold.shared_events,
    )


__all__ = [
    "MemberEvidence",
    "PairwiseAudit",
    "PairwiseAuditRow",
    "PairwiseCandidate",
    "PairwiseGold",
    "PairwiseSubmission",
    "SourceSnapshot",
    "VoteRecord",
    "canonical_submission",
    "evaluate_pairwise",
    "load_candidates",
    "load_pairwise_audit",
    "load_source_snapshot",
    "recompute_pairwise",
    "snapshot_person_id_lookup_payload",
]
