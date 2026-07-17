"""Canonical additive readiness record for the zero-provider U8B preflight."""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from .candidate_creation_prereg import CandidateCreationPrereg
from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest, validate_canonical_bytes
from .checkpoint_selection_preflight import CheckpointSelectionPreflight
from .corrected_corpus_preflight import CorrectedCorpusPreflight
from .models import AuthorityModel
from .store import atomic_write
from .u8b_authority_correction import (
    AUTHORITY_COMMIT_SHA,
    AUTHORITY_RECORD_SHA256,
    assert_authority_precedes,
)

IMPLEMENTATION_COMMIT_SHA = "34c9e22c7e95d5e4f515b62e8f4a1782cfeb5b11"
VERIFIER_PATH = "lab/qualification/tinker_native_lineage.py"
VERIFIER_SHA256 = "dc1c35932c867ff540aa2b2dbc7505d21bc5a1df7b461cb06a84a55b41e063b3"

EXPECTED_BINDINGS = (
    (
        "corrected_corpus_preflight",
        "lab/qualification/specs/u8b_corrected_corpus_preflight.json",
        "e0dfb288845dff2b1a50f669fe89c83a37e78949dab41f0179f8e83fb65ef43f",
        "fa9f384f6a1872bf37c23d6872ab5c2b9e027cb3b611493933674fadeaba7ac5",
    ),
    (
        "checkpoint_selection_preflight",
        "lab/qualification/specs/u8b_checkpoint_selection_preflight.json",
        "99e3ad1a682e90f436da86965e30b69aa1051fbad92825410be88ef7f8928393",
        "b15bcd6d7dc8b28eba36aea7febd61fccf5e0976e74beb9d648b5f7c7692eaf0",
    ),
    (
        "candidate_creation_prereg",
        "lab/qualification/specs/u8b_candidate_creation_prereg.json",
        "2209ac46bfcac8f4d30bd183450ab50f975e587dd15f0dba185f537353c2b507",
        "b9289ea2d5104437a51f91fee4084cb70ff35b7845b9ace9936687822003c70f",
    ),
)

BLOCKERS = (
    "raw_sources_lack_preexisting_committed_hash_authority",
    "trace_to_repetition_and_message_stream_binding_is_unauthenticated",
    "pairwise_target_authority_is_ambiguous",
    "corrected_corpus_and_rejection_ledger_unavailable",
    "raw_rejected_row_exposure_is_unauthenticated",
    "no_committed_unexposed_all_family_candidate_pool",
    "corrected_corpus_manifest_and_exact_shortfalls_unavailable",
    "exact_checkpoint_save_steps_and_runtime_lock_unfrozen",
    "exact_selection_set_identity_unavailable",
    "archive_price_and_size_have_no_committed_historical_evidence",
)

_MODEL_TYPES = (
    CorrectedCorpusPreflight,
    CheckpointSelectionPreflight,
    CandidateCreationPrereg,
)


class ArtifactBinding(AuthorityModel):
    schema_version: Literal["u8b-preflight-artifact-binding/v1"] = (
        "u8b-preflight-artifact-binding/v1"
    )
    artifact_id: str
    path: str
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    bytes_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class U8BPreflightReadiness(AuthorityModel):
    schema_version: Literal["u8b-preflight-readiness/v1"] = "u8b-preflight-readiness/v1"
    authority_commit_sha: Literal[AUTHORITY_COMMIT_SHA] = AUTHORITY_COMMIT_SHA
    authority_record_sha256: Literal[AUTHORITY_RECORD_SHA256] = AUTHORITY_RECORD_SHA256
    implementation_commit_sha: Literal[IMPLEMENTATION_COMMIT_SHA] = IMPLEMENTATION_COMMIT_SHA
    authority_strictly_predates_implementation: Literal[True] = True
    artifacts: tuple[ArtifactBinding, ArtifactBinding, ArtifactBinding]
    verifier_path: Literal[VERIFIER_PATH] = VERIFIER_PATH
    verifier_sha256: Literal[VERIFIER_SHA256] = VERIFIER_SHA256
    corrected_tinker_native_verifier_ready: Literal[True] = True
    real_candidate_evidence_verified: Literal[False] = False
    corrected_corpus_retained_rows: None = None
    corrected_corpus_rejected_rows: None = None
    exact_coverage_shortfalls: None = None
    selection_set_size: None = None
    smallest_balanced_selection_design_size: Literal[11] = 11
    selection_disjointness_proven: Literal[False] = False
    blockers: tuple[str, ...] = BLOCKERS
    preflight_status: Literal["COMPLETE/BLOCKED_BEFORE_PROVIDER"] = (
        "COMPLETE/BLOCKED_BEFORE_PROVIDER"
    )
    candidate_created: Literal[False] = False
    u8_status: Literal["DRAFT/BLOCKED"] = "DRAFT/BLOCKED"
    u8_complete: Literal[False] = False
    u8b_complete: Literal[False] = False
    claim_eligible: Literal[False] = False
    round6_execution_authorized: Literal[False] = False
    u8c_freeze_or_execution_authorized: Literal[False] = False
    u9_started: Literal[False] = False
    historical_records_rewritten: Literal[False] = False
    provider_calls: Literal[0] = 0
    external_cost_usd: Literal["0.00"] = "0.00"
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> U8BPreflightReadiness:
        observed = tuple(
            (item.artifact_id, item.path, item.record_sha256, item.bytes_sha256)
            for item in self.artifacts
        )
        if observed != EXPECTED_BINDINGS:
            raise ValueError("preflight artifact bindings differ")
        if self.blockers != BLOCKERS:
            raise ValueError("preflight blocker inventory differs")
        if self.record_sha256 != sha256_digest(
            self.model_dump(mode="json", exclude={"record_sha256"})
        ):
            raise ValueError("preflight readiness digest differs")
        return self


def _committed_bytes(repo: Path, relative_path: str) -> bytes:
    result = subprocess.run(
        ["git", "show", f"{IMPLEMENTATION_COMMIT_SHA}:{relative_path}"],
        cwd=repo,
        check=False,
        capture_output=True,
    )
    if result.returncode != 0:
        raise ValueError(f"implementation artifact is unavailable: {relative_path}")
    return result.stdout


def build_u8b_preflight_readiness(repo: Path) -> U8BPreflightReadiness:
    repo = repo.resolve()
    assert_authority_precedes(repo, AUTHORITY_COMMIT_SHA, IMPLEMENTATION_COMMIT_SHA)
    bindings = []
    for expected, model_type in zip(EXPECTED_BINDINGS, _MODEL_TYPES, strict=True):
        artifact_id, path, record_sha256, bytes_sha256 = expected
        payload = _committed_bytes(repo, path)
        if sha256_bytes(payload) != bytes_sha256:
            raise ValueError(f"committed preflight bytes differ: {artifact_id}")
        record = validate_canonical_bytes(payload, model_type)
        if getattr(record, "record_sha256", None) != record_sha256:
            raise ValueError(f"committed preflight digest differs: {artifact_id}")
        bindings.append(
            ArtifactBinding(
                artifact_id=artifact_id,
                path=path,
                record_sha256=record_sha256,
                bytes_sha256=bytes_sha256,
            )
        )
    if sha256_bytes(_committed_bytes(repo, VERIFIER_PATH)) != VERIFIER_SHA256:
        raise ValueError("committed Tinker-native verifier bytes differ")
    values = {"artifacts": tuple(bindings)}
    draft = U8BPreflightReadiness.model_construct(**values, record_sha256="0" * 64)
    payload = draft.model_dump(mode="python", exclude={"record_sha256"})
    return U8BPreflightReadiness(**payload, record_sha256=sha256_digest(payload))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    record = build_u8b_preflight_readiness(args.repo)
    atomic_write(args.output, canonical_json_bytes(record))
    print(f"wrote {args.output}: {record.record_sha256}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "BLOCKERS",
    "IMPLEMENTATION_COMMIT_SHA",
    "U8BPreflightReadiness",
    "build_u8b_preflight_readiness",
]
