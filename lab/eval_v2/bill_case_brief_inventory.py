"""Deterministic feasibility, allocation, and ordering for bill case briefs."""

from __future__ import annotations

import argparse
import hashlib
import json
import zipfile
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Any

from lab.eval_v2.bill_case_brief import (
    EvidenceRecord,
    EvidenceType,
    HistoricalStage,
    canonical_json_bytes,
    records_at_cutoff,
    reduce_historical_status,
    sponsorship_state_at_cutoff,
)

INVENTORY_RULESET_VERSION = "bill-case-brief-inventory-rules/v1"
ALLOCATION_RULESET_VERSION = "bill-case-brief-global-selection-matching/v2"
ALLOCATION_SALT = "congress-118-case-brief-inventory-2026-08-21"
ARCHETYPE_QUOTA = 8
ROSTER_DEPTH = 3


class Archetype(StrEnum):
    EARLY_SPARSE = "early_sparse_record"
    COALITION_GROWTH = "coalition_growth"
    WITHDRAWAL_RESPONSORSHIP = "withdrawal_or_responsorship"
    MULTI_STEP_NO_ROLLCALL = "multi_step_without_rollcall"
    ROLL_CALL = "bill_linked_rollcall"
    LATE_TERMINAL = "late_or_terminal_state"


@dataclass(frozen=True, slots=True)
class Qualification:
    archetype: Archetype
    cutoff: date
    historical_stage: HistoricalStage
    evidence_count: int
    complexity: int

    @property
    def evidence_density(self) -> str:
        return _density(self.evidence_count)


@dataclass(frozen=True, slots=True)
class CandidateFeatures:
    bill_id: str
    jurisdiction_id: str
    session_id: str
    identifier: str
    qualifications: tuple[Qualification, ...]

    @property
    def chamber(self) -> str:
        return _chamber(self.identifier)

    @property
    def measure_type(self) -> str:
        return _measure_type(self.identifier)

    def qualification(self, archetype: Archetype) -> Qualification | None:
        return next(
            (item for item in self.qualifications if item.archetype is archetype),
            None,
        )


@dataclass(frozen=True, slots=True)
class RosterSlot:
    archetype: Archetype
    rank: int
    selected: CandidateFeatures
    substitutes: tuple[CandidateFeatures, CandidateFeatures]


def _measure_type(identifier: str) -> str:
    return "".join(character for character in identifier.upper() if character.isalpha())


def _chamber(identifier: str) -> str:
    return "senate" if _measure_type(identifier).startswith("S") else "house"


def _density(count: int) -> str:
    if count <= 3:
        return "sparse"
    if count <= 9:
        return "moderate"
    return "dense"


def _qualification(
    archetype: Archetype,
    cutoff: date,
    *,
    records: Sequence[EvidenceRecord],
    identifier: str,
) -> Qualification:
    scoped = records_at_cutoff(records, bill_id=records[0].bill_id, cutoff=cutoff)
    actions = tuple(row for row in records if row.record_type is EvidenceType.ACTION)
    stage = reduce_historical_status(actions, identifier=identifier, cutoff=cutoff)
    people = {
        str(row.payload.get("person_id"))
        for row in scoped
        if row.payload.get("person_id") is not None
    }
    return Qualification(
        archetype=archetype,
        cutoff=cutoff,
        historical_stage=stage,
        evidence_count=len(scoped),
        complexity=len({row.record_type for row in scoped}) + min(len(people), 8),
    )


def derive_candidate_features(
    construction_pool: Mapping[str, Any],
) -> tuple[CandidateFeatures, ...]:
    """Apply the frozen cutoff/archetype decision table to a U1 operator pool."""

    candidates: list[CandidateFeatures] = []
    for raw_candidate in construction_pool.get("candidates", ()):  # type: ignore[union-attr]
        identity = raw_candidate["identity"]
        records = tuple(EvidenceRecord.from_dict(row) for row in raw_candidate["records"])
        if not records:
            continue
        bill_id = str(identity["bill_id"])
        identifier = str(identity["identifier"])
        introduced_date = date.fromisoformat(str(identity["introduced_date"]))
        if any(row.bill_id != bill_id for row in records):
            raise ValueError(f"construction candidate mixes bill identities: {bill_id}")
        actions = sorted(
            (row for row in records if row.record_type is EvidenceType.ACTION),
            key=lambda row: (row.effective_date, row.action_order or 0, row.record_id),
        )
        primary = [row for row in records if row.record_type is EvidenceType.PRIMARY_SPONSOR]
        if not actions or len(primary) != 1:
            continue

        cutoffs: dict[Archetype, date] = {}
        early_cutoff = actions[min(1, len(actions) - 1)].effective_date
        if len(records_at_cutoff(records, bill_id=bill_id, cutoff=early_cutoff)) <= 4:
            cutoffs[Archetype.EARLY_SPARSE] = early_cutoff

        sponsorship_events = sorted(
            (
                row
                for row in records
                if row.record_type
                in {
                    EvidenceType.COSPONSOR_ADD,
                    EvidenceType.COSPONSOR_RESPONSOR,
                    EvidenceType.COSPONSOR_WITHDRAW,
                }
            ),
            key=lambda row: (row.effective_date, row.record_id),
        )
        additions_by_day = Counter(
            row.effective_date
            for row in sponsorship_events
            if row.record_type in {EvidenceType.COSPONSOR_ADD, EvidenceType.COSPONSOR_RESPONSOR}
        )
        for day in sorted(additions_by_day):
            try:
                state = sponsorship_state_at_cutoff(records, bill_id=bill_id, cutoff=day)
            except ValueError:
                continue
            if additions_by_day[day] >= 3 and len(state["active_cosponsors"]) >= 5:
                cutoffs[Archetype.COALITION_GROWTH] = day
                break

        withdrawal_days = [
            row.effective_date
            for row in sponsorship_events
            if row.record_type
            in {EvidenceType.COSPONSOR_WITHDRAW, EvidenceType.COSPONSOR_RESPONSOR}
        ]
        for day in withdrawal_days:
            try:
                sponsorship_state_at_cutoff(records, bill_id=bill_id, cutoff=day)
            except ValueError:
                continue
            cutoffs[Archetype.WITHDRAWAL_RESPONSORSHIP] = day
            break

        votes = sorted(
            (row for row in records if row.record_type is EvidenceType.VOTE),
            key=lambda row: (row.effective_date, row.record_id),
        )
        if votes:
            cutoffs[Archetype.ROLL_CALL] = votes[0].effective_date

        if len(actions) >= 4:
            fourth_action_cutoff = actions[3].effective_date
            if not any(vote.effective_date <= fourth_action_cutoff for vote in votes):
                cutoffs[Archetype.MULTI_STEP_NO_ROLLCALL] = fourth_action_cutoff

        late_stages = {
            HistoricalStage.PASSED_SECOND,
            HistoricalStage.RESOLVING_DIFFERENCES,
            HistoricalStage.ENROLLED,
            HistoricalStage.ENACTED,
            HistoricalStage.VETOED,
            HistoricalStage.FAILED,
            HistoricalStage.WITHDRAWN,
        }
        for action in actions:
            try:
                stage = reduce_historical_status(
                    actions,
                    identifier=identifier,
                    cutoff=action.effective_date,
                )
            except ValueError:
                continue
            if stage in late_stages:
                cutoffs[Archetype.LATE_TERMINAL] = action.effective_date
                break

        # Administrative action feeds can contain pre-introduction entries.  They
        # remain part of the pinned authority, but cannot define a historical
        # research cutoff for a measure that did not yet exist.
        cutoffs = {
            archetype: cutoff for archetype, cutoff in cutoffs.items() if cutoff >= introduced_date
        }
        qualifications: list[Qualification] = []
        for archetype, cutoff in sorted(cutoffs.items(), key=lambda item: item[0].value):
            try:
                qualifications.append(
                    _qualification(
                        archetype,
                        cutoff,
                        records=records,
                        identifier=identifier,
                    )
                )
            except ValueError:
                continue
        if qualifications:
            candidates.append(
                CandidateFeatures(
                    bill_id=bill_id,
                    jurisdiction_id=str(identity["jurisdiction_id"]),
                    session_id=str(identity["session_id"]),
                    identifier=identifier,
                    qualifications=tuple(qualifications),
                )
            )
    return tuple(sorted(candidates, key=lambda candidate: candidate.bill_id))


def _candidate_tiebreak(
    candidate: CandidateFeatures,
    archetype: Archetype,
    roster_index: int,
) -> tuple[Any, ...]:
    qualification = candidate.qualification(archetype)
    if qualification is None:
        raise ValueError("candidate does not qualify for requested archetype")
    desired_chamber = "house" if roster_index % 2 == 0 else "senate"
    desired_density = ("sparse", "moderate", "dense")[roster_index % 3]
    digest = hashlib.sha256(
        canonical_json_bytes(
            {
                "salt": ALLOCATION_SALT,
                "archetype": archetype.value,
                "roster_index": roster_index,
                "bill_id": candidate.bill_id,
                "cutoff": qualification.cutoff.isoformat(),
            }
        )
    ).hexdigest()
    return (
        candidate.chamber != desired_chamber,
        qualification.evidence_density != desired_density,
        qualification.complexity,
        candidate.measure_type,
        digest,
        candidate.bill_id,
    )


def allocate_inventory(
    candidates: Iterable[CandidateFeatures],
    *,
    quota: int = ARCHETYPE_QUOTA,
    roster_depth: int = ROSTER_DEPTH,
) -> tuple[tuple[RosterSlot, ...], dict[str, Any]]:
    """Allocate unique selections plus one-at-a-time replacement reserves.

    Global uniqueness applies to the 48 selected cases.  Each archetype also
    receives two globally unselected reserve cases; those same two ordered
    reserves are valid substitutes for each of its eight selected slots.  This
    proves the approved one-case-at-a-time replacement policy without inventing
    a stronger requirement for 144 simultaneous, globally unique identities.
    """

    ordered = tuple(sorted(candidates, key=lambda candidate: candidate.bill_id))
    if len({candidate.bill_id for candidate in ordered}) != len(ordered):
        raise ValueError("candidate bill IDs must be globally unique")
    eligible: dict[Archetype, tuple[CandidateFeatures, ...]] = {
        archetype: tuple(
            candidate for candidate in ordered if candidate.qualification(archetype) is not None
        )
        for archetype in Archetype
    }
    required = quota * roster_depth
    sparse = {
        archetype.value: len(rows) for archetype, rows in eligible.items() if len(rows) < required
    }
    if sparse:
        raise ValueError(f"archetype census below {required}: {sparse}")

    slot_order = sorted(Archetype, key=lambda item: (len(eligible[item]), item.value))
    reserve_count = roster_depth - 1
    if reserve_count < 1:
        raise ValueError("roster depth must include at least one substitute")
    assignment_width = quota + reserve_count
    slots = [
        (archetype, roster_index)
        for archetype in slot_order
        for roster_index in range(assignment_width)
    ]
    candidate_to_slot: dict[str, tuple[Archetype, int]] = {}
    slot_to_candidate: dict[tuple[Archetype, int], CandidateFeatures] = {}
    ranked_candidates = {
        slot: tuple(
            sorted(
                eligible[slot[0]],
                key=lambda candidate: _candidate_tiebreak(candidate, slot[0], slot[1]),
            )
        )
        for slot in slots
    }

    def assign(
        slot: tuple[Archetype, int],
        seen: set[str],
    ) -> bool:
        for candidate in ranked_candidates[slot]:
            if candidate.bill_id in seen:
                continue
            seen.add(candidate.bill_id)
            previous = candidate_to_slot.get(candidate.bill_id)
            if previous is None or assign(previous, seen):
                candidate_to_slot[candidate.bill_id] = slot
                slot_to_candidate[slot] = candidate
                return True
        return False

    for slot in slots:
        if not assign(slot, set()):
            counts = {archetype.value: len(rows) for archetype, rows in eligible.items()}
            raise ValueError(
                "global unique roster assignment is infeasible despite per-archetype census: "
                f"failed_slot={slot[0].value}/{slot[1]} counts={counts}"
            )

    rosters: list[RosterSlot] = []
    for archetype in Archetype:
        reserves = tuple(
            slot_to_candidate[(archetype, quota + index)] for index in range(reserve_count)
        )
        if len(reserves) != 2:
            raise ValueError("bill case brief inventory requires exactly two substitutes")
        for rank in range(quota):
            rosters.append(
                RosterSlot(
                    archetype=archetype,
                    rank=rank + 1,
                    selected=slot_to_candidate[(archetype, rank)],
                    substitutes=(reserves[0], reserves[1]),
                )
            )
    rosters.sort(key=lambda roster: (roster.archetype.value, roster.rank))
    report = {
        "ruleset_version": INVENTORY_RULESET_VERSION,
        "allocation_version": ALLOCATION_RULESET_VERSION,
        "quota": quota,
        "roster_depth": roster_depth,
        "census": {archetype.value: len(eligible[archetype]) for archetype in Archetype},
        "global_unique_selected_size": quota * len(Archetype),
        "global_unique_reserve_size": reserve_count * len(Archetype),
        "global_assignment_size": len(candidate_to_slot),
        "global_selected_assignment_feasible": True,
        "single_replacement_coverage_valid": True,
    }
    report["report_sha256"] = hashlib.sha256(canonical_json_bytes(report)).hexdigest()
    return tuple(rosters), report


def materialize_inventories(
    rosters: Sequence[RosterSlot],
    *,
    construction_pool_sha256: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build operator and model-safe inventories in four interleaved batches."""

    by_key = {(row.archetype, row.rank): row for row in rosters}
    ordered: list[RosterSlot] = []
    for batch in range(1, 5):
        for rank in ((batch * 2) - 1, batch * 2):
            ordered.extend(by_key[(archetype, rank)] for archetype in Archetype)
    if len(ordered) != 48:
        raise ValueError("inventory materialization requires exactly 48 selected slots")

    runtime_cases = []
    operator_rosters = []
    for position, roster in enumerate(ordered, start=1):
        qualification = roster.selected.qualification(roster.archetype)
        if qualification is None:
            raise ValueError("selected candidate lost its archetype qualification")
        batch = ((roster.rank - 1) // 2) + 1
        case_identity = {
            "bill_id": roster.selected.bill_id,
            "cutoff": qualification.cutoff.isoformat(),
            "archetype": roster.archetype.value,
        }
        case_id = "bcb_case_" + hashlib.sha256(canonical_json_bytes(case_identity)).hexdigest()[:24]
        runtime_cases.append(
            {
                "position": position,
                "batch": batch,
                "case_id": case_id,
                "bill_id": roster.selected.bill_id,
                "jurisdiction_id": roster.selected.jurisdiction_id,
                "session_id": roster.selected.session_id,
                "identifier": roster.selected.identifier,
                "cutoff": qualification.cutoff.isoformat(),
                "primary_archetype": roster.archetype.value,
                "construction_pool_sha256": construction_pool_sha256,
            }
        )
        operator_rosters.append(
            {
                "case_id": case_id,
                "rank": roster.rank,
                "archetype": roster.archetype.value,
                "selected_bill_id": roster.selected.bill_id,
                "substitute_bill_ids": [item.bill_id for item in roster.substitutes],
                "qualification": {
                    "archetype": qualification.archetype.value,
                    "cutoff": qualification.cutoff.isoformat(),
                    "historical_stage": qualification.historical_stage.value,
                    "evidence_count": qualification.evidence_count,
                    "evidence_density": qualification.evidence_density,
                    "complexity": qualification.complexity,
                },
            }
        )

    runtime = {
        "schema_version": "bill-case-brief-runtime-inventory/v1",
        "construction_pool_sha256": construction_pool_sha256,
        "cases": runtime_cases,
    }
    runtime["inventory_sha256"] = hashlib.sha256(canonical_json_bytes(runtime)).hexdigest()
    operator = {
        "schema_version": "bill-case-brief-operator-allocation/v1",
        "construction_pool_sha256": construction_pool_sha256,
        "rosters": operator_rosters,
    }
    operator["allocation_sha256"] = hashlib.sha256(canonical_json_bytes(operator)).hexdigest()
    return operator, runtime


def _repository_path(root: Path, reference: Mapping[str, Any], label: str) -> Path:
    raw_path = reference.get("path")
    if not isinstance(raw_path, str) or not raw_path:
        raise ValueError(f"{label} reference lacks a path")
    path = (root / raw_path).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError(f"{label} path escapes repository")
    expected = reference.get("sha256")
    if not isinstance(expected, str) or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError(f"{label} digest mismatch")
    return path


def regenerate_freeze(
    *,
    source_manifest_path: Path,
    output_dir: Path,
    compare_manifest_path: Path,
    repo_root: Path,
    shuffle_enumeration: bool = False,
) -> dict[str, Any]:
    """Regenerate the family from its portable construction source and compare bytes."""

    from lab.eval_v2.bill_case_brief_freeze import (
        PORTABLE_POOL_MEMBER,
        build_freeze,
        stage_freeze,
    )
    from lab.eval_v2.bill_case_brief_source import BuiltSourceBundle

    root = repo_root.resolve()
    manifest = json.loads(compare_manifest_path.read_bytes())
    if not isinstance(manifest, dict):
        raise ValueError("comparison manifest is not an object")
    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, dict):
        raise ValueError("comparison manifest lacks artifact references")
    portable_path = _repository_path(
        root,
        manifest.get("portable_construction_pool", {}),
        "portable construction pool",
    )
    with zipfile.ZipFile(portable_path) as archive:
        if archive.namelist() != [PORTABLE_POOL_MEMBER]:
            raise ValueError("portable construction pool member set differs")
        pool = json.loads(archive.read(PORTABLE_POOL_MEMBER))
    if not isinstance(pool, dict) or not isinstance(pool.get("candidates"), list):
        raise ValueError("portable construction pool is malformed")
    canonical_candidates = tuple(pool["candidates"])
    candidate_enumeration = (
        tuple(reversed(canonical_candidates)) if shuffle_enumeration else canonical_candidates
    )
    source_manifest = json.loads(source_manifest_path.read_bytes())
    source_input = json.loads(
        _repository_path(root, artifacts["source_input"], "source input").read_bytes()
    )
    bundle = BuiltSourceBundle(
        source_manifest=source_manifest,
        construction_pool=pool,
        records=(),
        bill_identities={
            str(row["identity"]["bill_id"]): row["identity"] for row in canonical_candidates
        },
    )
    build = build_freeze(
        bundle,
        source_input=source_input,
        candidate_enumeration=candidate_enumeration,
    )
    staged = stage_freeze(build, output_dir)
    mismatches: list[str] = []
    for role in sorted(build.payloads):
        canonical = _repository_path(root, artifacts[role], f"artifact {role}")
        if staged[role].read_bytes() != canonical.read_bytes():
            mismatches.append(role)
    if staged["portable_construction_pool"].read_bytes() != portable_path.read_bytes():
        mismatches.append("portable_construction_pool")
    if list(build.case_ids) != manifest.get("case_ids"):
        mismatches.append("case_ids")
    if build.allocation_report["report_sha256"] != manifest.get("allocation_report_sha256"):
        mismatches.append("allocation_report")
    if mismatches:
        raise ValueError(f"deterministic regeneration mismatch: {mismatches}")
    return {
        "schema_version": "bill-case-brief-regeneration-report/v1",
        "valid": True,
        "case_count": len(build.case_ids),
        "shuffle_enumeration": shuffle_enumeration,
        "candidate_enumeration_sha256": hashlib.sha256(
            canonical_json_bytes([str(row["identity"]["bill_id"]) for row in candidate_enumeration])
        ).hexdigest(),
        "matched_roles": sorted(staged),
        "allocation_report_sha256": build.allocation_report["report_sha256"],
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    build = subcommands.add_parser("build")
    build.add_argument("--source-manifest", type=Path, required=True)
    build.add_argument("--output", type=Path, required=True)
    build.add_argument("--compare", type=Path, required=True)
    build.add_argument("--repo-root", type=Path, default=Path.cwd())
    build.add_argument("--shuffle-enumeration", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "build":
        report = regenerate_freeze(
            source_manifest_path=args.source_manifest,
            output_dir=args.output,
            compare_manifest_path=args.compare,
            repo_root=args.repo_root,
            shuffle_enumeration=args.shuffle_enumeration,
        )
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0
    raise AssertionError("unreachable command")


if __name__ == "__main__":
    raise SystemExit(main())
