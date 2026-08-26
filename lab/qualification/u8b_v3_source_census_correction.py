"""Final append-only source-census and support verifier for immutable U8B v3."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import zipfile
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, model_validator

from . import u8b_checkpoint_selection_finalize as v3
from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from .models import AuthorityModel
from .store import atomic_write
from .u8b_selection_recertification_v3 import (
    FROZEN_DATABASE_SNAPSHOT,
    V3_ARCHIVE_PATH,
    V3_FINALIZED_PATH,
    DatabaseSnapshotV3,
)
from .u8b_v3_support_reconstruction_correction import (
    SPEC_PATH as SUPPORT_SPEC_PATH,
    SourceSnapshotCursor,
)
from .u8b_v3_verifier_decoder_correction import load_verified_v3_after_decoder_correction

SUPPORT_CORRECTION_COMMIT_SHA = "1165c390ec97b042b9dd8877571cfc632a168586"
DOC_PATH = "docs/plans/2026-07-18-u8b-v3-source-census-correction.md"
MODULE_PATH = "lab/qualification/u8b_v3_source_census_correction.py"
SPEC_PATH = "lab/qualification/specs/u8b_v3_source_census_correction.json"


class V3SourceCensusCorrection(AuthorityModel):
    schema_version: Literal["u8b-v3-source-census-correction/v1"] = (
        "u8b-v3-source-census-correction/v1"
    )
    support_correction_commit_sha: Literal[SUPPORT_CORRECTION_COMMIT_SHA] = (
        SUPPORT_CORRECTION_COMMIT_SHA
    )
    support_correction_path: Literal[SUPPORT_SPEC_PATH] = SUPPORT_SPEC_PATH
    support_correction_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    v3_finalized_path: Literal[V3_FINALIZED_PATH] = V3_FINALIZED_PATH
    v3_finalized_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    v3_archive_path: Literal[V3_ARCHIVE_PATH] = V3_ARCHIVE_PATH
    v3_archive_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    doc_path: Literal[DOC_PATH] = DOC_PATH
    doc_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    module_path: Literal[MODULE_PATH] = MODULE_PATH
    module_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    frozen_database_snapshot: DatabaseSnapshotV3 = FROZEN_DATABASE_SNAPSHOT
    support_reconstructed_exactly: Literal[True] = True
    source_census_rederived_exactly: Literal[True] = True
    artifact_rebuilt: Literal[False] = False
    artifact_bytes_changed: Literal[False] = False
    selection_changed: Literal[False] = False
    predicates_changed: Literal[False] = False
    model_outcomes_observed: Literal[False] = False
    provider_calls: Literal[0] = 0
    actual_cost_usd: Literal["0.00"] = "0.00"
    status: Literal["CORRECTED/SOURCE_CENSUS_AND_SUPPORT/ARTIFACT_IMMUTABLE"] = (
        "CORRECTED/SOURCE_CENSUS_AND_SUPPORT/ARTIFACT_IMMUTABLE"
    )
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> "V3SourceCensusCorrection":
        expected = sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
        if self.record_sha256 != expected:
            raise ValueError("source census correction digest differs")
        return self


def _rows_hash(rows: list[list[Any]]) -> str:
    digest = hashlib.sha256()
    for row in rows:
        digest.update(canonical_json_bytes(row) + b"\n")
    return digest.hexdigest()


def support_source_snapshot(source_rows: list[dict[str, Any]]) -> DatabaseSnapshotV3:
    fixed = [row for row in source_rows if row.get("source_type") == "bill_linked_house_vote"]
    party = [row for row in source_rows if row.get("source_type") == "party_at_vote_candidate_fact"]
    people = [row for row in source_rows if row.get("source_type") == "people_universe"]
    events = [row for row in source_rows if row.get("source_type") == "vote_event_universe"]
    fixed_values = [
        [
            row["person_id"], row["name"], row["current_party"], row["vote_event_id"],
            row["option"], row["result"], row["yes_count"], row["no_count"],
            row["motion_text"], row["vote_date"],
        ]
        for row in fixed
    ]
    party_values = [
        [
            row["person_id"], row["vote_event_id"], row["vote_date"], row["asof_party"],
            row["snapshot_party"],
        ]
        for row in sorted(party, key=lambda item: (item["person_id"], item["vote_event_id"]))
    ]
    people_values = [[row["person_id"], row["name"], row["current_party"]] for row in people]
    event_values = [[row["vote_event_id"]] for row in events]
    frozen = FROZEN_DATABASE_SNAPSHOT
    values = {
        **frozen.model_dump(mode="python", exclude={
            "snapshot_sha256", "fixed_117_vote_record_count", "fixed_117_event_count",
            "fixed_117_member_count", "successor_transition_member_count",
            "successor_control_fact_count", "successor_switcher_fact_count", "people_count",
            "vote_event_count", "fixed_117_rows_sha256", "successor_rows_sha256",
            "people_rows_sha256", "vote_event_rows_sha256",
        }),
        "fixed_117_vote_record_count": len(fixed),
        "fixed_117_event_count": len({row["vote_event_id"] for row in fixed}),
        "fixed_117_member_count": len({row["person_id"] for row in fixed}),
        "successor_transition_member_count": len({row["person_id"] for row in party}),
        "successor_control_fact_count": sum(row["kind"] == "control" for row in party),
        "successor_switcher_fact_count": sum(row["kind"] == "switcher" for row in party),
        "people_count": len(people),
        "vote_event_count": len(events),
        "fixed_117_rows_sha256": _rows_hash(fixed_values),
        "successor_rows_sha256": _rows_hash(party_values),
        "people_rows_sha256": _rows_hash(people_values),
        "vote_event_rows_sha256": _rows_hash(event_values),
    }
    draft = DatabaseSnapshotV3.model_construct(**values, snapshot_sha256="0" * 64)
    payload = draft.model_dump(mode="python", exclude={"snapshot_sha256"})
    return DatabaseSnapshotV3(**payload, snapshot_sha256=sha256_digest(payload))


def build_source_census_correction(repo: Path) -> V3SourceCensusCorrection:
    repo = repo.resolve()
    values = {
        "support_correction_sha256": sha256_bytes((repo / SUPPORT_SPEC_PATH).read_bytes()),
        "v3_finalized_sha256": sha256_bytes((repo / V3_FINALIZED_PATH).read_bytes()),
        "v3_archive_sha256": sha256_bytes((repo / V3_ARCHIVE_PATH).read_bytes()),
        "doc_sha256": sha256_bytes((repo / DOC_PATH).read_bytes()),
        "module_sha256": sha256_bytes((repo / MODULE_PATH).read_bytes()),
    }
    draft = V3SourceCensusCorrection.model_construct(**values, record_sha256="0" * 64)
    payload = draft.model_dump(mode="python", exclude={"record_sha256"})
    return V3SourceCensusCorrection(**payload, record_sha256=sha256_digest(payload))


def _committed(repo: Path) -> None:
    commit = subprocess.run(
        ["git", "log", "-1", "--format=%H", "--", SPEC_PATH], cwd=repo,
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("source census correction is not committed")
    for relative in (SPEC_PATH, DOC_PATH, MODULE_PATH):
        actual = subprocess.run(
            ["git", "show", f"{commit}:{relative}"], cwd=repo, check=True, capture_output=True,
        ).stdout
        if actual != (repo / relative).read_bytes():
            raise ValueError(f"source census correction differs: {relative}")


def load_fully_verified_v3(repo: Path) -> v3.FinalizedSelectionRecordV3:
    repo = repo.resolve()
    correction_bytes = (repo / SPEC_PATH).read_bytes()
    correction = V3SourceCensusCorrection.model_validate_json(correction_bytes)
    if canonical_json_bytes(correction) != correction_bytes:
        raise ValueError("source census correction is not canonical")
    if build_source_census_correction(repo) != correction:
        raise ValueError("source census correction bindings differ")
    _committed(repo)
    context = v3._build_exposure_index(repo)
    record = load_verified_v3_after_decoder_correction(repo, exposure_context=context)
    with zipfile.ZipFile(repo / V3_ARCHIVE_PATH) as archive:
        source_rows = [json.loads(line) for line in archive.read("source_snapshot.jsonl").splitlines()]
        archived_support = [json.loads(line) for line in archive.read("support_candidates.jsonl").splitlines()]
        archived_decisions = [json.loads(line) for line in archive.read("support_decisions.jsonl").splitlines()]
    observed = support_source_snapshot(source_rows)
    if observed != FROZEN_DATABASE_SNAPSHOT:
        raise ValueError("archive support source differs from frozen database snapshot")
    _pool, _rebuilt, _pool_decisions, support, decisions = v3._materialize_pool(
        SourceSnapshotCursor(source_rows), context[0]
    )
    if archived_support != [v3._candidate_core(item) for item in support]:
        raise ValueError("archived support differs from canonical source reconstruction")
    if archived_decisions != [v3._decision_row(item) for item in decisions]:
        raise ValueError("archived decisions differ from canonical source reconstruction")
    return record


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--output", type=Path, default=Path(SPEC_PATH))
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    if args.verify:
        record = load_fully_verified_v3(args.repo)
        print(f"{record.status}: {record.record_sha256}")
    else:
        record = build_source_census_correction(args.repo)
        atomic_write(args.output, canonical_json_bytes(record))
        print(f"wrote {args.output}: {record.record_sha256}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
