"""Append-only, outcome-blind U8B party-selection successor authority."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from .models import AuthorityModel
from .store import atomic_write

PARENT_BUILDER_COMMIT_SHA = "412f274b9f56fe10a66829cfe39530d5a4a6a3b0"
PARENT_PREREG_PATH = "lab/qualification/specs/u8b_selection_algorithm_prereg.json"
DOC_PATH = "docs/plans/2026-07-18-u8b-party-selection-successor-prereg.md"
MODULE_PATH = "lab/qualification/u8b_party_selection_successor.py"
BUILDER_PATH = "lab/qualification/u8b_checkpoint_selection_finalize.py"
OUTPUT_PATH = "lab/qualification/specs/u8b_party_selection_successor_prereg.json"

FROZEN_PARTY_CONGRESS = "119"
FROZEN_PARTY_CHAMBER = "house"
FROZEN_PARTY_CUTOFF = "2026-06-24"
FROZEN_PARTY_TRANSITION_YEAR = 2026

PRE118_FAILURE_CENSUS_SQL = """WITH eligible AS (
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
), switching_years AS (
 SELECT vr.person_id, EXTRACT(YEAR FROM ve.vote_date)::integer AS vote_year
 FROM vote_records vr JOIN vote_events ve ON ve.id=vr.vote_event_id
 JOIN person_party_spans pps ON pps.person_id=vr.person_id
  AND ve.vote_date>=pps.start_date AND ve.vote_date<pps.end_date
 WHERE ve.chamber='house' AND ve.vote_date IS NOT NULL
 GROUP BY vr.person_id, vr.vote_event_id, ve.vote_date
 HAVING COUNT(DISTINCT pps.party)=1
), transition_members AS (
 SELECT person_id, vote_year FROM switching_years GROUP BY person_id, vote_year
 HAVING COUNT(DISTINCT asof_party)>1
)
SELECT e.person_id, e.vote_event_id, e.vote_date
FROM eligible e JOIN transition_members t ON t.person_id=e.person_id
 AND t.vote_year=EXTRACT(YEAR FROM e.vote_date)::integer
WHERE e.asof_party<>(CASE WHEN e.superseded_current_party='ID' THEN 'I'
 ELSE e.superseded_current_party END)
ORDER BY e.person_id, e.vote_event_id"""

SUCCESSOR_CENSUS_SQL = """WITH snapshot_party AS (
 SELECT person_id, MIN(party) AS snapshot_party
 FROM person_party_spans
 WHERE start_date<=DATE '2026-06-24' AND DATE '2026-06-24'<end_date
 GROUP BY person_id HAVING COUNT(*)=1
), facts AS (
 SELECT vr.person_id, vr.vote_event_id, MIN(pps.party) AS asof_party, ve.vote_date
 FROM vote_records vr JOIN vote_events ve ON ve.id=vr.vote_event_id
 JOIN bills b ON b.id=ve.bill_id JOIN sessions s ON s.id=b.session_id
 JOIN person_party_spans pps ON pps.person_id=vr.person_id
  AND ve.vote_date>=pps.start_date AND ve.vote_date<pps.end_date
 WHERE s.identifier='119' AND ve.chamber='house'
  AND ve.vote_date<=DATE '2026-06-24'
  AND EXTRACT(YEAR FROM ve.vote_date)::integer=2026
 GROUP BY vr.person_id, vr.vote_event_id, ve.vote_date
 HAVING COUNT(*)=1
), transition_members AS (
 SELECT person_id FROM facts GROUP BY person_id
 HAVING COUNT(DISTINCT asof_party)>1
)
SELECT f.person_id, f.vote_event_id, f.vote_date, f.asof_party, s.snapshot_party
FROM facts f JOIN transition_members t USING(person_id)
JOIN snapshot_party s USING(person_id)
ORDER BY f.person_id, f.vote_event_id"""


def task_event_identity(
    template_id: str, target_members: tuple[str, ...], event_id: str
) -> str:
    """Canonical same-task/member/event identity used by the event-overlap veto."""

    return canonical_json_bytes(
        {
            "template_id": template_id,
            "target_members": list(target_members),
            "event_id": event_id,
        }
    ).decode("utf-8")


class StaleArtifact(AuthorityModel):
    path: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    status: Literal["STALE/EXCLUDED/PRE_412F274"] = "STALE/EXCLUDED/PRE_412F274"


class PartySelectionSuccessorPrereg(AuthorityModel):
    schema_version: Literal["u8b-party-selection-successor-prereg/v1"] = (
        "u8b-party-selection-successor-prereg/v1"
    )
    parent_builder_commit_sha: Literal[PARENT_BUILDER_COMMIT_SHA] = PARENT_BUILDER_COMMIT_SHA
    parent_prereg_path: Literal[PARENT_PREREG_PATH] = PARENT_PREREG_PATH
    parent_prereg_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    parent_prereg_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    doc_path: Literal[DOC_PATH] = DOC_PATH
    doc_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    module_path: Literal[MODULE_PATH] = MODULE_PATH
    module_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    builder_path: Literal[BUILDER_PATH] = BUILDER_PATH
    builder_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    failed_invocation_exception: Literal[
        "RuntimeError: no eligible candidate for party_at_vote_switcher_answerable"
    ] = "RuntimeError: no eligible candidate for party_at_vote_switcher_answerable"
    failed_invocation_evidence: Literal["observed_but_not_durably_emitted"] = (
        "observed_but_not_durably_emitted"
    )
    pre118_failure_census_sql_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    failed_pre118_switcher_fact_count: Literal[538] = 538
    failed_pre118_switcher_member_count: Literal[3] = 3
    failed_pre118_training_veto_fact_count: Literal[528] = 528
    failed_pre118_exact_prompt_veto_fact_count: Literal[10] = 10
    failed_pre118_eligible_count: Literal[0] = 0
    stale_generated_artifacts: tuple[StaleArtifact, ...] = (
        StaleArtifact(
            path="lab/qualification/portable/u8b_checkpoint_selection_v1.zip",
            sha256="5e4f70b3e1380560b0d434a0f9da66560f0f164b3c7ad8fd6a0ceeecea4b6658",
        ),
        StaleArtifact(
            path="lab/qualification/specs/u8b_checkpoint_selection_finalized.json",
            sha256="f32389a11eec08367ffcf109b7f5f9ee6b5a8593695a149106efc6327fd31f3e",
        ),
    )
    stale_generated_artifacts_are_authority: Literal[False] = False
    successor_census_sql_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    party_congress: Literal[FROZEN_PARTY_CONGRESS] = FROZEN_PARTY_CONGRESS
    party_chamber: Literal[FROZEN_PARTY_CHAMBER] = FROZEN_PARTY_CHAMBER
    party_snapshot_cutoff: Literal[FROZEN_PARTY_CUTOFF] = FROZEN_PARTY_CUTOFF
    party_transition_year: Literal[FROZEN_PARTY_TRANSITION_YEAR] = (
        FROZEN_PARTY_TRANSITION_YEAR
    )
    successor_bill_linked_event_count: Literal[521] = 521
    successor_bill_linked_vote_record_count: Literal[204327] = 204327
    successor_bill_linked_member_count: Literal[402] = 402
    successor_transition_member_count: Literal[1] = 1
    successor_control_fact_count: Literal[72] = 72
    successor_switcher_fact_count: Literal[92] = 92
    current_party_authority: Literal["unique_party_span_covering_frozen_cutoff"] = (
        "unique_party_span_covering_frozen_cutoff"
    )
    people_party_is_authority: Literal[False] = False
    switcher_predicate: Literal["asof_party_differs_from_snapshot_party"] = (
        "asof_party_differs_from_snapshot_party"
    )
    control_predicate: Literal["asof_party_equals_snapshot_party"] = (
        "asof_party_equals_snapshot_party"
    )
    raw_vote_and_cutoff_span_evidence_required: Literal[True] = True
    task_specific_target_identity: Literal["template_plus_ordered_members_plus_event"] = (
        "template_plus_ordered_members_plus_event"
    )
    bare_event_id_is_veto_identity: Literal[False] = False
    exact_prompt_semantic_training_vetoes_preserved: Literal[True] = True
    selection_seed_changed: Literal[False] = False
    prompt_rewording_permitted: Literal[False] = False
    repeated_window_or_seed_search_permitted: Literal[False] = False
    exactly_one_postcommit_build_permitted: Literal[True] = True
    read_only_repeatable_read: Literal[True] = True
    model_outcomes_observed: Literal[False] = False
    provider_calls: Literal[0] = 0
    model_calls: Literal[0] = 0
    training_calls: Literal[0] = 0
    actual_cost_usd: Literal["0.00"] = "0.00"
    status: Literal["PREREGISTERED/NO_SUCCESSOR_POOL/NO_OUTCOME"] = (
        "PREREGISTERED/NO_SUCCESSOR_POOL/NO_OUTCOME"
    )
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> PartySelectionSuccessorPrereg:
        if self.failed_pre118_training_veto_fact_count + self.failed_pre118_exact_prompt_veto_fact_count != self.failed_pre118_switcher_fact_count:
            raise ValueError("failed pre-118 veto counts do not close")
        expected = sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
        if self.record_sha256 != expected:
            raise ValueError("party selection successor prereg digest differs")
        return self


def build_party_selection_successor_prereg(repo: Path) -> PartySelectionSuccessorPrereg:
    repo = repo.resolve()
    parent_bytes = (repo / PARENT_PREREG_PATH).read_bytes()
    parent = __import__("json").loads(parent_bytes)
    values = {
        "parent_prereg_sha256": sha256_bytes(parent_bytes),
        "parent_prereg_record_sha256": parent["record_sha256"],
        "doc_sha256": sha256_bytes((repo / DOC_PATH).read_bytes()),
        "module_sha256": sha256_bytes((repo / MODULE_PATH).read_bytes()),
        "builder_sha256": sha256_bytes((repo / BUILDER_PATH).read_bytes()),
        "pre118_failure_census_sql_sha256": sha256_bytes(
            PRE118_FAILURE_CENSUS_SQL.encode("utf-8")
        ),
        "successor_census_sql_sha256": sha256_bytes(SUCCESSOR_CENSUS_SQL.encode("utf-8")),
    }
    draft = PartySelectionSuccessorPrereg.model_construct(**values, record_sha256="0" * 64)
    payload = draft.model_dump(mode="python", exclude={"record_sha256"})
    return PartySelectionSuccessorPrereg(**payload, record_sha256=sha256_digest(payload))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--output", type=Path, default=Path(OUTPUT_PATH))
    args = parser.parse_args()
    record = build_party_selection_successor_prereg(args.repo)
    atomic_write(args.output, canonical_json_bytes(record))
    print(f"wrote {args.output}: {record.record_sha256}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "FROZEN_PARTY_CHAMBER",
    "FROZEN_PARTY_CONGRESS",
    "FROZEN_PARTY_CUTOFF",
    "FROZEN_PARTY_TRANSITION_YEAR",
    "PartySelectionSuccessorPrereg",
    "build_party_selection_successor_prereg",
    "task_event_identity",
]
