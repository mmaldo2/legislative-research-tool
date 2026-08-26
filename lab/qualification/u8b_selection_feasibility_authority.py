"""Append-only feasibility correction for the U8B checkpoint-selection source window."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from .models import AuthorityModel
from .store import atomic_write
from .u8b_finalization_authority import SELECTION_SEED, U8BFinalizationAuthority

PARENT_AUTHORITY_COMMIT_SHA = "2fc098c0a25d9a28ee31cd133afed2af01da00d3"
PARENT_AUTHORITY_PATH = "lab/qualification/specs/u8b_finalization_authority.json"
DOC_PATH = "docs/plans/2026-07-17-u8b-selection-feasibility-authority-correction.md"
CENSUS_QUERY = """WITH facts AS (
SELECT vr.person_id, vr.vote_event_id, p.party current_party, MIN(pps.party) asof_party
FROM vote_records vr
JOIN vote_events ve ON ve.id=vr.vote_event_id
JOIN bills b ON b.id=ve.bill_id
JOIN sessions s ON s.id=b.session_id
JOIN people p ON p.id=vr.person_id
JOIN person_party_spans pps ON pps.person_id=vr.person_id
  AND ve.vote_date>=pps.start_date AND ve.vote_date<pps.end_date
WHERE s.identifier='117' AND ve.chamber='house'
GROUP BY vr.person_id,vr.vote_event_id,p.party
HAVING COUNT(DISTINCT pps.party)=1)
SELECT COUNT(*) total,
COUNT(*) FILTER (WHERE asof_party=current_party) control,
COUNT(*) FILTER (WHERE asof_party<>current_party) switcher
FROM facts"""


class U8BSelectionFeasibilityAuthority(AuthorityModel):
    schema_version: Literal["u8b-selection-feasibility-authority/v1"] = (
        "u8b-selection-feasibility-authority/v1"
    )
    parent_authority_commit_sha: Literal[PARENT_AUTHORITY_COMMIT_SHA] = (
        PARENT_AUTHORITY_COMMIT_SHA
    )
    parent_authority_path: Literal[PARENT_AUTHORITY_PATH] = PARENT_AUTHORITY_PATH
    parent_authority_file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    parent_authority_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    doc_path: Literal[DOC_PATH] = DOC_PATH
    doc_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    correction_is_append_only: Literal[True] = True
    census_query_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    census_transaction: Literal["read_only_local_database"] = "read_only_local_database"
    observed_117_house_party_facts: Literal[412513] = 412513
    observed_117_house_control_facts: Literal[412513] = 412513
    observed_117_house_switcher_facts: Literal[0] = 0
    fixed_window_families: tuple[str, ...] = (
        "briefing",
        "member_summary",
        "covoting",
        "pairwise2",
    )
    fixed_window_congress: Literal["117"] = "117"
    fixed_window_chamber: Literal["house"] = "house"
    party_window_rule: Literal["all_completed_pre_118_house_windows_then_hash_min"] = (
        "all_completed_pre_118_house_windows_then_hash_min"
    )
    selection_seed: Literal[SELECTION_SEED] = SELECTION_SEED
    selection_seed_changed: Literal[False] = False
    overlap_predicates_changed: Literal[False] = False
    model_outcomes_observed: Literal[False] = False
    selection_pool_generated: Literal[False] = False
    provider_calls: Literal[0] = 0
    actual_cost_usd: Literal["0.00"] = "0.00"
    status: Literal["FROZEN_AUTHORITY/NO_OUTCOME"] = "FROZEN_AUTHORITY/NO_OUTCOME"
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> U8BSelectionFeasibilityAuthority:
        expected = sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
        if self.record_sha256 != expected:
            raise ValueError("U8B selection feasibility authority digest differs")
        return self


def build_u8b_selection_feasibility_authority(
    repo: Path,
) -> U8BSelectionFeasibilityAuthority:
    repo = repo.resolve()
    parent_bytes = (repo / PARENT_AUTHORITY_PATH).read_bytes()
    parent = U8BFinalizationAuthority.model_validate_json(parent_bytes)
    doc_bytes = (repo / DOC_PATH).read_bytes()
    values = {
        "parent_authority_file_sha256": sha256_bytes(parent_bytes),
        "parent_authority_record_sha256": parent.record_sha256,
        "doc_sha256": sha256_bytes(doc_bytes),
        "census_query_sha256": sha256_bytes(CENSUS_QUERY.encode("utf-8")),
    }
    draft = U8BSelectionFeasibilityAuthority.model_construct(**values, record_sha256="0" * 64)
    payload = draft.model_dump(mode="python", exclude={"record_sha256"})
    return U8BSelectionFeasibilityAuthority(**payload, record_sha256=sha256_digest(payload))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    record = build_u8b_selection_feasibility_authority(args.repo)
    atomic_write(args.output, canonical_json_bytes(record))
    print(f"wrote {args.output}: {record.record_sha256}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "U8BSelectionFeasibilityAuthority",
    "build_u8b_selection_feasibility_authority",
]
