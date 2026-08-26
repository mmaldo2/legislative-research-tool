"""Append-only decoder-only correction for the immutable U8B v3 artifact."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, model_validator

from . import u8b_checkpoint_selection_finalize as v3
from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from .models import AuthorityModel
from .store import atomic_write
from .u8b_selection_algorithm import SelectionCandidate
from .u8b_selection_recertification_v3 import V3_ARCHIVE_PATH, V3_FINALIZED_PATH

V3_PROSPECTIVE_COMMIT_SHA = "faf1484"
DOC_PATH = "docs/plans/2026-07-18-u8b-v3-verifier-decoder-correction.md"
MODULE_PATH = "lab/qualification/u8b_v3_verifier_decoder_correction.py"
SPEC_PATH = "lab/qualification/specs/u8b_v3_verifier_decoder_correction.json"
ORIGINAL_BUILDER_PATH = "lab/qualification/u8b_checkpoint_selection_finalize.py"


class V3VerifierDecoderCorrection(AuthorityModel):
    schema_version: Literal["u8b-v3-verifier-decoder-correction/v1"] = (
        "u8b-v3-verifier-decoder-correction/v1"
    )
    v3_prospective_commit_sha: Literal[V3_PROSPECTIVE_COMMIT_SHA] = (
        V3_PROSPECTIVE_COMMIT_SHA
    )
    v3_finalized_path: Literal[V3_FINALIZED_PATH] = V3_FINALIZED_PATH
    v3_finalized_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    v3_finalized_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    v3_archive_path: Literal[V3_ARCHIVE_PATH] = V3_ARCHIVE_PATH
    v3_archive_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    original_builder_path: Literal[ORIGINAL_BUILDER_PATH] = ORIGINAL_BUILDER_PATH
    original_builder_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    doc_path: Literal[DOC_PATH] = DOC_PATH
    doc_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    module_path: Literal[MODULE_PATH] = MODULE_PATH
    module_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    observed_failure: Literal[
        "strict_python_validation_rejected_json_arrays_for_tuple_fields"
    ] = "strict_python_validation_rejected_json_arrays_for_tuple_fields"
    decoder_before: Literal["SelectionCandidate(**json.loads(line))"] = (
        "SelectionCandidate(**json.loads(line))"
    )
    decoder_after: Literal["SelectionCandidate.model_validate_json(line)"] = (
        "SelectionCandidate.model_validate_json(line)"
    )
    artifact_rebuilt: Literal[False] = False
    artifact_bytes_changed: Literal[False] = False
    selection_changed: Literal[False] = False
    predicates_changed: Literal[False] = False
    exposure_changed: Literal[False] = False
    model_outcomes_observed: Literal[False] = False
    provider_calls: Literal[0] = 0
    model_calls: Literal[0] = 0
    training_calls: Literal[0] = 0
    actual_cost_usd: Literal["0.00"] = "0.00"
    status: Literal["CORRECTED/DECODER_ONLY/ARTIFACT_IMMUTABLE"] = (
        "CORRECTED/DECODER_ONLY/ARTIFACT_IMMUTABLE"
    )
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> "V3VerifierDecoderCorrection":
        expected = sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
        if self.record_sha256 != expected:
            raise ValueError("v3 decoder correction digest differs")
        return self


def decode_support_candidate_json(row: bytes | str | dict[str, Any]) -> SelectionCandidate:
    """Decode through Pydantic's JSON mode so arrays satisfy strict tuple fields."""

    if isinstance(row, dict):
        payload = canonical_json_bytes(
            {**row, "determining_evidence_sha256": sha256_bytes(b"")}
        )
    else:
        parsed = json.loads(row)
        payload = canonical_json_bytes(
            {**parsed, "determining_evidence_sha256": sha256_bytes(b"")}
        )
    return SelectionCandidate.model_validate_json(payload)


def build_decoder_correction(repo: Path) -> V3VerifierDecoderCorrection:
    repo = repo.resolve()
    finalized_bytes = (repo / V3_FINALIZED_PATH).read_bytes()
    finalized = v3.FinalizedSelectionRecordV3.model_validate_json(finalized_bytes)
    values = {
        "v3_finalized_sha256": sha256_bytes(finalized_bytes),
        "v3_finalized_record_sha256": finalized.record_sha256,
        "v3_archive_sha256": sha256_bytes((repo / V3_ARCHIVE_PATH).read_bytes()),
        "original_builder_sha256": sha256_bytes((repo / ORIGINAL_BUILDER_PATH).read_bytes()),
        "doc_sha256": sha256_bytes((repo / DOC_PATH).read_bytes()),
        "module_sha256": sha256_bytes((repo / MODULE_PATH).read_bytes()),
    }
    draft = V3VerifierDecoderCorrection.model_construct(**values, record_sha256="0" * 64)
    payload = draft.model_dump(mode="python", exclude={"record_sha256"})
    return V3VerifierDecoderCorrection(**payload, record_sha256=sha256_digest(payload))


def _correction_commit_sha(repo: Path) -> str:
    result = subprocess.run(
        ["git", "log", "-1", "--format=%H", "--", SPEC_PATH],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )
    commit_sha = result.stdout.strip()
    if not re.fullmatch(r"[0-9a-f]{40}", commit_sha):
        raise ValueError("decoder correction is not committed")
    for relative in (SPEC_PATH, DOC_PATH, MODULE_PATH):
        committed = subprocess.run(
            ["git", "show", f"{commit_sha}:{relative}"],
            cwd=repo,
            check=True,
            capture_output=True,
        ).stdout
        if committed != (repo / relative).read_bytes():
            raise ValueError(f"decoder correction differs from commit: {relative}")
    return commit_sha


def load_verified_v3_after_decoder_correction(
    repo: Path,
    *,
    exposure_context: tuple[Any, dict[str, Any]] | None = None,
) -> v3.FinalizedSelectionRecordV3:
    """Run the immutable v3 verifier with only its support-row decoder corrected."""

    repo = repo.resolve()
    stored = (repo / SPEC_PATH).read_bytes()
    correction = V3VerifierDecoderCorrection.model_validate_json(stored)
    if canonical_json_bytes(correction) != stored:
        raise ValueError("decoder correction is not canonical")
    if build_decoder_correction(repo) != correction:
        raise ValueError("decoder correction artifact bindings differ")
    _correction_commit_sha(repo)
    original = v3._candidate_from_core
    v3._candidate_from_core = decode_support_candidate_json
    try:
        return v3.load_verified_finalized_selection_v3(
            repo, exposure_context=exposure_context
        )
    finally:
        v3._candidate_from_core = original


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--output", type=Path, default=Path(SPEC_PATH))
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    if args.verify:
        record = load_verified_v3_after_decoder_correction(args.repo)
        print(f"{record.status}: {record.record_sha256}")
    else:
        record = build_decoder_correction(args.repo)
        atomic_write(args.output, canonical_json_bytes(record))
        print(f"wrote {args.output}: {record.record_sha256}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "V3VerifierDecoderCorrection",
    "build_decoder_correction",
    "decode_support_candidate_json",
    "load_verified_v3_after_decoder_correction",
]
