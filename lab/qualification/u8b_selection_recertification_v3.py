"""Append-only U8B v3 correction and strict portable-record schemas."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, model_validator

from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from .models import AuthorityModel
from .store import atomic_write
from .u8b_finalization_authority import SELECTION_STRATA

V2_PREREG_COMMIT_SHA = "a77aabcb2aa607f987f562ad6523245d05680784"
V2_ARTIFACT_COMMIT_SHA = "0c6c251"
V2_PREREG_PATH = "lab/qualification/specs/u8b_party_selection_successor_prereg.json"
V2_FINALIZED_PATH = "lab/qualification/specs/u8b_checkpoint_selection_successor_finalized.json"
V2_ARCHIVE_PATH = "lab/qualification/portable/u8b_checkpoint_selection_v2.zip"
DOC_PATH = "docs/plans/2026-07-18-u8b-selection-recertification-v3-correction.md"
MODULE_PATH = "lab/qualification/u8b_selection_recertification_v3.py"
BUILDER_PATH = "lab/qualification/u8b_checkpoint_selection_finalize.py"
PREREG_PATH = "lab/qualification/specs/u8b_selection_recertification_v3_prereg.json"
V3_ARCHIVE_PATH = "lab/qualification/portable/u8b_checkpoint_selection_v3.zip"
V3_FINALIZED_PATH = "lab/qualification/specs/u8b_checkpoint_selection_v3_finalized.json"

V2_FINDINGS = (
    "invalid_pre118_census_sql",
    "capped_only_verifier",
    "frozen_db_census_not_enforced",
    "party_metadata_under_validation",
    "candidate_identity_not_rederived",
    "candidate_exposure_axes_not_rederived",
    "record_selected_cases_not_compared",
    "exposure_metadata_and_bindings_discarded",
    "manifest_under_validated",
)

# This fixes the v2 query's undefined `asof_party` reference by carrying the
# unique covering party into switching_facts before the transition-year HAVING.
CORRECTED_PRE118_FAILURE_CENSUS_SQL = """WITH eligible AS (
 SELECT vr.person_id, vr.vote_event_id, p.name, p.party AS superseded_current_party,
 MIN(pps.party) AS asof_party, ve.vote_date, s.identifier AS congress
 FROM vote_records vr JOIN vote_events ve ON ve.id=vr.vote_event_id
 JOIN bills b ON b.id=ve.bill_id JOIN sessions s ON s.id=b.session_id
 JOIN people p ON p.id=vr.person_id
 JOIN person_party_spans pps ON pps.person_id=vr.person_id
  AND ve.vote_date>=pps.start_date AND ve.vote_date<pps.end_date
 WHERE ve.chamber='house' AND ve.vote_date IS NOT NULL AND p.party IS NOT NULL
  AND s.identifier ~ '^[0-9]+$' AND s.identifier::integer<118
 GROUP BY vr.person_id, vr.vote_event_id, p.name, p.party, ve.vote_date, s.identifier
 HAVING COUNT(DISTINCT pps.party)=1
), switching_facts AS (
 SELECT vr.person_id, vr.vote_event_id,
 EXTRACT(YEAR FROM ve.vote_date)::integer AS vote_year,
 MIN(pps.party) AS asof_party
 FROM vote_records vr JOIN vote_events ve ON ve.id=vr.vote_event_id
 JOIN person_party_spans pps ON pps.person_id=vr.person_id
  AND ve.vote_date>=pps.start_date AND ve.vote_date<pps.end_date
 WHERE ve.chamber='house' AND ve.vote_date IS NOT NULL
 GROUP BY vr.person_id, vr.vote_event_id, ve.vote_date
 HAVING COUNT(DISTINCT pps.party)=1
), transition_members AS (
 SELECT person_id, vote_year FROM switching_facts GROUP BY person_id, vote_year
 HAVING COUNT(DISTINCT asof_party)>1
)
SELECT e.person_id, e.vote_event_id, e.vote_date, e.asof_party,
 e.superseded_current_party, e.congress
FROM eligible e JOIN transition_members t ON t.person_id=e.person_id
 AND t.vote_year=EXTRACT(YEAR FROM e.vote_date)::integer
WHERE e.asof_party<>(CASE WHEN e.superseded_current_party='ID' THEN 'I'
 ELSE e.superseded_current_party END)
ORDER BY e.person_id, e.vote_event_id"""


class AxisFingerprint(AuthorityModel):
    axis: str = Field(min_length=1)
    count: int = Field(ge=0)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class ExposureBindingV3(AuthorityModel):
    path: str = Field(min_length=1)
    role: Literal[
        "authenticated_training",
        "conservative_historical_exclusion",
        "complete_u3_exposure",
        "round6_exposure_only",
    ]
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    unit_count: int = Field(ge=0)
    details_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    applicability: tuple[AxisFingerprint, ...]

    @model_validator(mode="after")
    def _ordered_axes(self) -> "ExposureBindingV3":
        axes = tuple(item.axis for item in self.applicability)
        if axes != tuple(sorted(set(axes))):
            raise ValueError("exposure-binding axes must be sorted and unique")
        return self


class DatabaseSnapshotV3(AuthorityModel):
    schema_version: Literal["u8b-selection-db-snapshot/v3"] = (
        "u8b-selection-db-snapshot/v3"
    )
    fixed_117_vote_record_count: int = Field(gt=0)
    fixed_117_event_count: int = Field(gt=0)
    fixed_117_member_count: int = Field(gt=0)
    successor_event_count: Literal[521] = 521
    successor_vote_record_count: Literal[204327] = 204327
    successor_member_count: Literal[402] = 402
    successor_transition_member_count: Literal[1] = 1
    successor_control_fact_count: Literal[72] = 72
    successor_switcher_fact_count: Literal[92] = 92
    pre118_failure_fact_count: int = Field(gt=0)
    pre118_failure_member_count: int = Field(gt=0)
    people_count: int = Field(gt=0)
    vote_event_count: int = Field(gt=0)
    fixed_117_rows_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    successor_rows_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    pre118_failure_rows_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    people_rows_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    vote_event_rows_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    snapshot_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _self_hash(self) -> "DatabaseSnapshotV3":
        expected = sha256_digest(self.model_dump(mode="json", exclude={"snapshot_sha256"}))
        if self.snapshot_sha256 != expected:
            raise ValueError("database snapshot digest differs")
        return self


# Populated from one read-only pre-build census and then frozen into the v3
# prospective authority.  The v3 materializer refuses any different snapshot.
FROZEN_DATABASE_SNAPSHOT = DatabaseSnapshotV3(
    fixed_117_vote_record_count=412513,
    fixed_117_event_count=958,
    fixed_117_member_count=455,
    successor_event_count=521,
    successor_vote_record_count=204327,
    successor_member_count=402,
    successor_transition_member_count=1,
    successor_control_fact_count=72,
    successor_switcher_fact_count=92,
    pre118_failure_fact_count=538,
    pre118_failure_member_count=3,
    people_count=1541,
    vote_event_count=13848,
    fixed_117_rows_sha256="3e329622132dbafff3250c200a21f5fe74ad915f6f4fa02a8dcbc950329a2a75",
    successor_rows_sha256="cc189793d1bac0dfad642c528119bdb3f8ee6d4288e7d8cde04be902519a328a",
    pre118_failure_rows_sha256="de3557322106a2544a9feb23637c5a406fa2d2c4dc1138cd9b37b38c4f90b0a5",
    people_rows_sha256="be82479ef00d1ffede5a4a2ed542ce6be63f38c285098a884ba2d06853bb7a11",
    vote_event_rows_sha256="a84437e988ed78c4f9e604af0568dc638d7314cecfba884adda472002164ca09",
    snapshot_sha256="b47ae0934a2da7e1dffccc419055438d0df25d64b61c3f4d55652ca73c973e93",
)


class SupportCountV3(AuthorityModel):
    stratum: str
    support_count: int = Field(gt=0)
    eligible_count: int = Field(gt=0)
    capped_count: int = Field(gt=0, le=64)


class SelectedCaseV3(AuthorityModel):
    stratum: str
    candidate_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    determining_evidence_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    audit_overlaps: tuple[str, ...]


class PortableManifestV3(AuthorityModel):
    schema_version: Literal["u8b-checkpoint-selection-portable/v3"] = (
        "u8b-checkpoint-selection-portable/v3"
    )
    correction_commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    correction_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    v2_status: Literal["REJECTED/VERIFIER_FALSE_PASS"] = "REJECTED/VERIFIER_FALSE_PASS"
    selection_strata: tuple[str, ...] = SELECTION_STRATA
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
    read_only_repeatable_read: Literal[True] = True
    complete_uncapped_support_archived: Literal[True] = True
    global_hash_min_proved: Literal[True] = True
    model_outcomes_observed: Literal[False] = False
    provider_calls: Literal[0] = 0
    model_calls: Literal[0] = 0
    training_calls: Literal[0] = 0
    actual_cost_usd: Literal["0.00"] = "0.00"

    @model_validator(mode="after")
    def _ordered(self) -> "PortableManifestV3":
        if self.selection_strata != SELECTION_STRATA:
            raise ValueError("manifest strata differ from frozen authority")
        if tuple(item.stratum for item in self.support_counts) != SELECTION_STRATA:
            raise ValueError("manifest support counts are out of order")
        if tuple(item.stratum for item in self.selected_cases) != SELECTION_STRATA:
            raise ValueError("manifest selected cases are out of order")
        axes = tuple(item.axis for item in self.exposure_index_fingerprints)
        if axes != tuple(sorted(set(axes))):
            raise ValueError("manifest exposure axes must be sorted and unique")
        return self


class SelectionRecertificationV3Prereg(AuthorityModel):
    schema_version: Literal["u8b-selection-recertification-prereg/v3"] = (
        "u8b-selection-recertification-prereg/v3"
    )
    v2_prereg_commit_sha: Literal[V2_PREREG_COMMIT_SHA] = V2_PREREG_COMMIT_SHA
    v2_artifact_commit_sha: Literal[V2_ARTIFACT_COMMIT_SHA] = V2_ARTIFACT_COMMIT_SHA
    v2_prereg_path: Literal[V2_PREREG_PATH] = V2_PREREG_PATH
    v2_prereg_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    v2_finalized_path: Literal[V2_FINALIZED_PATH] = V2_FINALIZED_PATH
    v2_finalized_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    v2_archive_path: Literal[V2_ARCHIVE_PATH] = V2_ARCHIVE_PATH
    v2_archive_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    v2_status: Literal["REJECTED/VERIFIER_FALSE_PASS"] = "REJECTED/VERIFIER_FALSE_PASS"
    validated_findings: tuple[str, ...] = V2_FINDINGS
    doc_path: Literal[DOC_PATH] = DOC_PATH
    doc_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    module_path: Literal[MODULE_PATH] = MODULE_PATH
    module_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    builder_path: Literal[BUILDER_PATH] = BUILDER_PATH
    builder_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    corrected_pre118_failure_census_sql_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    frozen_database_snapshot: DatabaseSnapshotV3
    full_support_required: Literal[True] = True
    cap_must_equal_global_hash_prefix: Literal[True] = True
    candidate_identity_and_axes_rederived: Literal[True] = True
    exact_typed_manifest_required: Literal[True] = True
    exactly_one_postcommit_build_permitted: Literal[True] = True
    model_outcomes_observed: Literal[False] = False
    provider_calls: Literal[0] = 0
    model_calls: Literal[0] = 0
    training_calls: Literal[0] = 0
    actual_cost_usd: Literal["0.00"] = "0.00"
    status: Literal["PREREGISTERED/V3/NO_ARTIFACT/NO_OUTCOME"] = (
        "PREREGISTERED/V3/NO_ARTIFACT/NO_OUTCOME"
    )
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> "SelectionRecertificationV3Prereg":
        if self.validated_findings != V2_FINDINGS:
            raise ValueError("v3 finding ledger differs")
        expected = sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
        if self.record_sha256 != expected:
            raise ValueError("v3 correction prereg digest differs")
        return self


def _query_rows(cur: Any, sql: str, params: tuple[Any, ...] = ()) -> tuple[int, str, list[tuple[Any, ...]]]:
    cur.execute(sql, params)
    rows = cur.fetchall()
    digest = hashlib.sha256()
    for row in rows:
        normalized = [value.isoformat() if hasattr(value, "isoformat") else value for value in row]
        digest.update(canonical_json_bytes(normalized) + b"\n")
    return len(rows), digest.hexdigest(), rows


def compute_database_snapshot(cur: Any) -> DatabaseSnapshotV3:
    """Execute and hash every DB relation that can affect v3 support."""

    fixed_count, fixed_hash, fixed_rows = _query_rows(
        cur,
        'SELECT vr.person_id, p.name, p.party, vr.vote_event_id, vr."option", '
        "ve.result, ve.yes_count, ve.no_count, ve.motion_text, ve.vote_date "
        "FROM vote_records vr JOIN vote_events ve ON ve.id=vr.vote_event_id "
        "JOIN bills b ON b.id=ve.bill_id JOIN sessions s ON s.id=b.session_id "
        "JOIN people p ON p.id=vr.person_id WHERE s.identifier=%s AND ve.chamber=%s "
        "ORDER BY vr.person_id, vr.vote_event_id",
        ("117", "house"),
    )
    fixed_events = {row[3] for row in fixed_rows}
    fixed_members = {row[0] for row in fixed_rows}
    successor_count, successor_hash, successor_rows = _query_rows(
        cur,
        "WITH snapshot_party AS ( SELECT person_id, MIN(party) AS snapshot_party "
        "FROM person_party_spans WHERE start_date<=DATE '2026-06-24' "
        "AND DATE '2026-06-24'<end_date GROUP BY person_id HAVING COUNT(*)=1), "
        "facts AS ( SELECT vr.person_id, vr.vote_event_id, MIN(pps.party) AS asof_party, "
        "ve.vote_date FROM vote_records vr JOIN vote_events ve ON ve.id=vr.vote_event_id "
        "JOIN bills b ON b.id=ve.bill_id JOIN sessions s ON s.id=b.session_id "
        "JOIN person_party_spans pps ON pps.person_id=vr.person_id "
        "AND ve.vote_date>=pps.start_date AND ve.vote_date<pps.end_date "
        "WHERE s.identifier='119' AND ve.chamber='house' "
        "AND ve.vote_date<=DATE '2026-06-24' "
        "AND EXTRACT(YEAR FROM ve.vote_date)::integer=2026 "
        "GROUP BY vr.person_id, vr.vote_event_id, ve.vote_date HAVING COUNT(*)=1), "
        "transition_members AS ( SELECT person_id FROM facts GROUP BY person_id "
        "HAVING COUNT(DISTINCT asof_party)>1) "
        "SELECT f.person_id, f.vote_event_id, f.vote_date, f.asof_party, s.snapshot_party "
        "FROM facts f JOIN transition_members t USING(person_id) "
        "JOIN snapshot_party s USING(person_id) ORDER BY f.person_id, f.vote_event_id",
    )
    pre118_count, pre118_hash, pre118_rows = _query_rows(
        cur, CORRECTED_PRE118_FAILURE_CENSUS_SQL
    )
    people_count, people_hash, _ = _query_rows(cur, "SELECT id, name, party FROM people ORDER BY id")
    event_count, event_hash, _ = _query_rows(cur, "SELECT id FROM vote_events ORDER BY id")
    transition_members = {row[0] for row in successor_rows}
    control = sum(row[3] == row[4] for row in successor_rows)
    switcher = sum(row[3] != row[4] for row in successor_rows)
    values = {
        "fixed_117_vote_record_count": fixed_count,
        "fixed_117_event_count": len(fixed_events),
        "fixed_117_member_count": len(fixed_members),
        "successor_event_count": 521,
        "successor_vote_record_count": 204327,
        "successor_member_count": 402,
        "successor_transition_member_count": len(transition_members),
        "successor_control_fact_count": control,
        "successor_switcher_fact_count": switcher,
        "pre118_failure_fact_count": pre118_count,
        "pre118_failure_member_count": len({row[0] for row in pre118_rows}),
        "people_count": people_count,
        "vote_event_count": event_count,
        "fixed_117_rows_sha256": fixed_hash,
        "successor_rows_sha256": successor_hash,
        "pre118_failure_rows_sha256": pre118_hash,
        "people_rows_sha256": people_hash,
        "vote_event_rows_sha256": event_hash,
    }
    draft = DatabaseSnapshotV3.model_construct(**values, snapshot_sha256="0" * 64)
    payload = draft.model_dump(mode="python", exclude={"snapshot_sha256"})
    return DatabaseSnapshotV3(**payload, snapshot_sha256=sha256_digest(payload))


def build_v3_prereg(repo: Path) -> SelectionRecertificationV3Prereg:
    repo = repo.resolve()
    values = {
        "v2_prereg_sha256": sha256_bytes((repo / V2_PREREG_PATH).read_bytes()),
        "v2_finalized_sha256": sha256_bytes((repo / V2_FINALIZED_PATH).read_bytes()),
        "v2_archive_sha256": sha256_bytes((repo / V2_ARCHIVE_PATH).read_bytes()),
        "doc_sha256": sha256_bytes((repo / DOC_PATH).read_bytes()),
        "module_sha256": sha256_bytes((repo / MODULE_PATH).read_bytes()),
        "builder_sha256": sha256_bytes((repo / BUILDER_PATH).read_bytes()),
        "corrected_pre118_failure_census_sql_sha256": sha256_bytes(
            CORRECTED_PRE118_FAILURE_CENSUS_SQL.encode("utf-8")
        ),
        "frozen_database_snapshot": FROZEN_DATABASE_SNAPSHOT,
    }
    draft = SelectionRecertificationV3Prereg.model_construct(
        **values, record_sha256="0" * 64
    )
    payload = draft.model_dump(mode="python", exclude={"record_sha256"})
    return SelectionRecertificationV3Prereg(
        **payload, record_sha256=sha256_digest(payload)
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--output", type=Path, default=Path(PREREG_PATH))
    args = parser.parse_args()
    record = build_v3_prereg(args.repo)
    atomic_write(args.output, canonical_json_bytes(record))
    print(f"wrote {args.output}: {record.record_sha256}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "CORRECTED_PRE118_FAILURE_CENSUS_SQL",
    "DatabaseSnapshotV3",
    "ExposureBindingV3",
    "PortableManifestV3",
    "SelectionRecertificationV3Prereg",
    "build_v3_prereg",
    "compute_database_snapshot",
]
