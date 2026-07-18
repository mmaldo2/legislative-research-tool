"""Append-only complete-support verifier for the immutable U8B v3 artifact."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import zipfile
from datetime import date
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, model_validator

from . import u8b_checkpoint_selection_finalize as v3
from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from .models import AuthorityModel
from .store import atomic_write
from .u8b_selection_recertification_v3 import V3_ARCHIVE_PATH, V3_FINALIZED_PATH
from .u8b_v3_verifier_decoder_correction import (
    SPEC_PATH as DECODER_SPEC_PATH,
    load_verified_v3_after_decoder_correction,
)

DECODER_CORRECTION_COMMIT_SHA = "2a53c76d35e3984b984d724f6ad52612a8c94d2a"
DOC_PATH = "docs/plans/2026-07-18-u8b-v3-support-reconstruction-correction.md"
MODULE_PATH = "lab/qualification/u8b_v3_support_reconstruction_correction.py"
SPEC_PATH = "lab/qualification/specs/u8b_v3_support_reconstruction_correction.json"


class V3SupportReconstructionCorrection(AuthorityModel):
    schema_version: Literal["u8b-v3-support-reconstruction-correction/v1"] = (
        "u8b-v3-support-reconstruction-correction/v1"
    )
    decoder_correction_commit_sha: Literal[DECODER_CORRECTION_COMMIT_SHA] = (
        DECODER_CORRECTION_COMMIT_SHA
    )
    decoder_correction_path: Literal[DECODER_SPEC_PATH] = DECODER_SPEC_PATH
    decoder_correction_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    v3_finalized_path: Literal[V3_FINALIZED_PATH] = V3_FINALIZED_PATH
    v3_finalized_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    v3_archive_path: Literal[V3_ARCHIVE_PATH] = V3_ARCHIVE_PATH
    v3_archive_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    doc_path: Literal[DOC_PATH] = DOC_PATH
    doc_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    module_path: Literal[MODULE_PATH] = MODULE_PATH
    module_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    observed_false_pass: Literal[
        "archived_support_was_not_reconstructed_from_bound_source_snapshot"
    ] = "archived_support_was_not_reconstructed_from_bound_source_snapshot"
    exact_support_core_comparison_required: Literal[True] = True
    exact_support_decision_comparison_required: Literal[True] = True
    canonical_fixed_family_construction_rederived: Literal[True] = True
    artifact_rebuilt: Literal[False] = False
    artifact_bytes_changed: Literal[False] = False
    selection_changed: Literal[False] = False
    predicates_changed: Literal[False] = False
    model_outcomes_observed: Literal[False] = False
    provider_calls: Literal[0] = 0
    model_calls: Literal[0] = 0
    training_calls: Literal[0] = 0
    actual_cost_usd: Literal["0.00"] = "0.00"
    status: Literal["CORRECTED/COMPLETE_SUPPORT_RECONSTRUCTION/ARTIFACT_IMMUTABLE"] = (
        "CORRECTED/COMPLETE_SUPPORT_RECONSTRUCTION/ARTIFACT_IMMUTABLE"
    )
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> "V3SupportReconstructionCorrection":
        expected = sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
        if self.record_sha256 != expected:
            raise ValueError("support reconstruction correction digest differs")
        return self


class SourceSnapshotCursor:
    """Read-only cursor facade over the archive's complete canonical source snapshot."""

    def __init__(self, source_rows: list[dict[str, Any]]) -> None:
        self.index = v3._index_source_snapshot(source_rows)
        self.rows: list[tuple[Any, ...]] = []

    def execute(self, query: str, params: Any = None) -> None:
        normalized = " ".join(query.split())
        if "SELECT vr.person_id, p.name, p.party" in normalized:
            self.rows = [
                (
                    row["person_id"], row["name"], row["current_party"],
                    row["vote_event_id"], row["option"], row["result"],
                    row["yes_count"], row["no_count"], row["motion_text"],
                    date.fromisoformat(row["vote_date"]),
                )
                for person in sorted(self.index["fixed"])
                for row in sorted(
                    self.index["fixed"][person], key=lambda item: item["vote_event_id"]
                )
            ]
        elif normalized.startswith("WITH snapshot_party AS"):
            self.rows = [
                (
                    row["person_id"], row["vote_event_id"], row["name"],
                    row["snapshot_party"], row["asof_party"],
                    date.fromisoformat(row["vote_date"]), row["congress"], row["kind"],
                )
                for row in sorted(
                    self.index["party_facts"].values(),
                    key=lambda item: (item["kind"], item["person_id"], item["vote_event_id"]),
                )
            ]
        elif normalized == "SELECT id FROM vote_events":
            self.rows = [(row["vote_event_id"],) for row in self.index["event_rows"]]
        elif normalized == "SELECT id FROM vote_events ORDER BY id":
            self.rows = [
                (row["vote_event_id"],)
                for row in sorted(self.index["event_rows"], key=lambda item: item["vote_event_id"])
            ]
        elif normalized == "SELECT id, name, party FROM people ORDER BY id":
            self.rows = [
                (row["person_id"], row["name"], row["current_party"])
                for row in sorted(self.index["people_rows"], key=lambda item: item["person_id"])
            ]
        elif "SELECT vr.person_id, vr.vote_event_id, ve.vote_date, pps.start_date" in normalized:
            people = set(params or ())
            rows = [
                row
                for values in self.index["party_year"].values()
                for row in values
                if row["person_id"] in people
            ]
            self.rows = [
                (
                    row["person_id"], row["vote_event_id"], date.fromisoformat(row["vote_date"]),
                    date.fromisoformat(row["span_start_date"]),
                    date.fromisoformat(row["span_end_date"]), row["span_party"],
                )
                for row in sorted(
                    rows,
                    key=lambda item: (
                        item["person_id"], item["vote_event_id"], item["span_start_date"],
                        item["span_end_date"], item["span_party"],
                    ),
                )
            ]
        elif normalized.startswith("SELECT person_id, start_date, end_date, party"):
            people = set(params or ())
            rows = [
                row
                for values in self.index["party_snapshot"].values()
                for row in values
                if row["person_id"] in people
            ]
            self.rows = [
                (
                    row["person_id"], date.fromisoformat(row["span_start_date"]),
                    date.fromisoformat(row["span_end_date"]), row["span_party"],
                )
                for row in sorted(
                    rows,
                    key=lambda item: (
                        item["person_id"], item["span_start_date"],
                        item["span_end_date"], item["span_party"],
                    ),
                )
            ]
        else:
            raise ValueError(f"source snapshot cursor received an unknown query: {normalized[:120]}")

    def fetchall(self) -> list[tuple[Any, ...]]:
        return list(self.rows)


def build_support_reconstruction_correction(
    repo: Path,
) -> V3SupportReconstructionCorrection:
    repo = repo.resolve()
    values = {
        "decoder_correction_sha256": sha256_bytes((repo / DECODER_SPEC_PATH).read_bytes()),
        "v3_finalized_sha256": sha256_bytes((repo / V3_FINALIZED_PATH).read_bytes()),
        "v3_archive_sha256": sha256_bytes((repo / V3_ARCHIVE_PATH).read_bytes()),
        "doc_sha256": sha256_bytes((repo / DOC_PATH).read_bytes()),
        "module_sha256": sha256_bytes((repo / MODULE_PATH).read_bytes()),
    }
    draft = V3SupportReconstructionCorrection.model_construct(
        **values, record_sha256="0" * 64
    )
    payload = draft.model_dump(mode="python", exclude={"record_sha256"})
    return V3SupportReconstructionCorrection(
        **payload, record_sha256=sha256_digest(payload)
    )


def _correction_commit_sha(repo: Path) -> str:
    result = subprocess.run(
        ["git", "log", "-1", "--format=%H", "--", SPEC_PATH],
        cwd=repo, check=True, capture_output=True, text=True,
    )
    commit_sha = result.stdout.strip()
    if not re.fullmatch(r"[0-9a-f]{40}", commit_sha):
        raise ValueError("support reconstruction correction is not committed")
    for relative in (SPEC_PATH, DOC_PATH, MODULE_PATH):
        committed = subprocess.run(
            ["git", "show", f"{commit_sha}:{relative}"],
            cwd=repo, check=True, capture_output=True,
        ).stdout
        if committed != (repo / relative).read_bytes():
            raise ValueError(f"support reconstruction correction differs: {relative}")
    return commit_sha


def load_verified_v3_with_reconstructed_support(
    repo: Path,
    *,
    exposure_context: tuple[Any, dict[str, Any]] | None = None,
) -> v3.FinalizedSelectionRecordV3:
    repo = repo.resolve()
    correction_bytes = (repo / SPEC_PATH).read_bytes()
    correction = V3SupportReconstructionCorrection.model_validate_json(correction_bytes)
    if canonical_json_bytes(correction) != correction_bytes:
        raise ValueError("support reconstruction correction is not canonical")
    if build_support_reconstruction_correction(repo) != correction:
        raise ValueError("support reconstruction correction bindings differ")
    _correction_commit_sha(repo)
    context = exposure_context or v3._build_exposure_index(repo)
    record = load_verified_v3_after_decoder_correction(repo, exposure_context=context)
    with zipfile.ZipFile(repo / V3_ARCHIVE_PATH) as archive:
        source_rows = [
            json.loads(line) for line in archive.read("source_snapshot.jsonl").splitlines()
        ]
        archived_support = [
            json.loads(line) for line in archive.read("support_candidates.jsonl").splitlines()
        ]
        archived_decisions = [
            json.loads(line) for line in archive.read("support_decisions.jsonl").splitlines()
        ]
    cursor = SourceSnapshotCursor(source_rows)
    _pool, rebuilt_source, _pool_decisions, expected_support, expected_decisions = (
        v3._materialize_pool(cursor, context[0])
    )
    expected_cores = [v3._candidate_core(item) for item in expected_support]
    if archived_support != expected_cores:
        raise ValueError("archived support differs from source-reconstructed support")
    expected_decision_rows = [v3._decision_row(item) for item in expected_decisions]
    if archived_decisions != expected_decision_rows:
        raise ValueError("archived decisions differ from source-reconstructed decisions")
    if v3.sha256_bytes(v3._jsonl(rebuilt_source)) != record.source_snapshot_sha256:
        raise ValueError("source snapshot is not closed under reconstruction")
    return record


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--output", type=Path, default=Path(SPEC_PATH))
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    if args.verify:
        record = load_verified_v3_with_reconstructed_support(args.repo)
        print(f"{record.status}: {record.record_sha256}")
    else:
        record = build_support_reconstruction_correction(args.repo)
        atomic_write(args.output, canonical_json_bytes(record))
        print(f"wrote {args.output}: {record.record_sha256}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
