"""Fail-closed preflight for deterministic Round-5 corpus reconstruction."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
from typing import Literal, NamedTuple

from pydantic import Field, model_validator

from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from .models import AuthorityModel
from .store import atomic_write
from .u8b_authority_correction import AUTHORITY_COMMIT_SHA, AUTHORITY_RECORD_SHA256

METHOD_PATH = "docs/plans/2026-07-16-u8b-corrected-corpus-reconstruction-method.md"


class SourceSpec(NamedTuple):
    source_id: str
    family: str
    classification: Literal["clean", "apparatus_invalid", "burned_policy_lie"]
    generating_policy: str
    trace_path: str
    trace_rows: int
    trace_sha256: str
    stream_path: str
    stream_rows: int
    stream_sha256: str


SOURCE_SPECS = (
    SourceSpec(
        "r5teach0-covoting",
        "covoting",
        "clean",
        "claude-sonnet-4-6|seed=4520|two-repetition-intended-run",
        "lab/runs/teacher_r5teach0_covoting_118house.jsonl",
        448,
        "81970d0bfdf1d55a0f155f208b16bde19fe7bf88bfa072116f570fb689d0669b",
        "lab/runs/teacher_stream_r5teach0_covoting_118house.jsonl",
        448,
        "6c9a11684684901e2645b1e9e1d983e39881ce4d87b4ab910cd586e51dfc8d05",
    ),
    SourceSpec(
        "r5teach0-pairwise2-invalid",
        "pairwise2",
        "apparatus_invalid",
        "claude-sonnet-4-6|seed=4520|invalid-apparatus-run",
        "lab/runs/teacher_r5teach0_pairwise2_118house.jsonl",
        50,
        "3667cab52bed9d662fb6fae853985fc7c9d9cc2ca3e3b82f6b590139d9e7ac8b",
        "lab/runs/teacher_stream_r5teach0_pairwise2_118house.jsonl",
        50,
        "fd5d90ff557c913b95385f65f8e9715cd57e04d283aecef4fc445ee86eaea633",
    ),
    SourceSpec(
        "r5teach1-pairwise2-burned",
        "pairwise2",
        "burned_policy_lie",
        "manifest-said-sonnet-but-adapter-generated|never-eligible",
        "lab/runs/teacher_r5teach1_pairwise2_118house.jsonl",
        163,
        "dd64b489ef4a6c41ee90ddf7e0e5c9757b76eab8a96c7c7796531dd6db6aac9a",
        "lab/runs/teacher_stream_r5teach1_pairwise2_118house.jsonl",
        163,
        "70d6184d53d20c06c22e44251a0bcf6b13a677c53fb3ac9ed27b263b04b5c1c6",
    ),
    SourceSpec(
        "r5teach2-covoting",
        "covoting",
        "clean",
        "claude-sonnet-4-6|seed=4520|replacement-topup-run",
        "lab/runs/teacher_r5teach2_covoting_118house.jsonl",
        224,
        "613267799f630f7016e68ce456aec4e6ea12d3b0d4e2e4d1235d95beb93e3ef4",
        "lab/runs/teacher_stream_r5teach2_covoting_118house.jsonl",
        224,
        "b25a375bf3a8215fd9889cc5707c580250ac5c4b44ff1aa462446dacf96df3d1",
    ),
    SourceSpec(
        "r5teach3-pairwise2",
        "pairwise2",
        "clean",
        "claude-sonnet-4-6|seed=4520|two-repetition-clean-run",
        "lab/runs/teacher_r5teach3_pairwise2_118house.jsonl",
        326,
        "c3d12ee17ce75bbfce4ac161f180516815239ae9da08f333db2a2dd76a8e8f6e",
        "lab/runs/teacher_stream_r5teach3_pairwise2_118house.jsonl",
        326,
        "23af35c92256c2121d631fc36fc09b06859964ba2689e4e77a0a5ac8a9bdf875",
    ),
    SourceSpec(
        "r5dist0-party",
        "party_at_vote",
        "clean",
        "r4sft0-ep2-self-distill|seed=4520|one-repetition-clean-run",
        "lab/runs/teacher_r5dist0_party_at_vote.jsonl",
        500,
        "e7eaa51556ff9172a08bf5d3b6ed53807cefe5010881b5fba09e3a7029c31e60",
        "lab/runs/teacher_stream_r5dist0_party_at_vote.jsonl",
        500,
        "32799c3fa03ce1993feec6d38b2ff7bd73f27165ca40809c4000d3ad4751242b",
    ),
)

CLEAN_REQUIRED_SOURCE_IDS = tuple(
    spec.source_id for spec in SOURCE_SPECS if spec.classification == "clean"
)


def _observe_file(path: Path) -> tuple[int, str]:
    digest = hashlib.sha256()
    rows = 0
    saw_data = False
    last_byte = 10
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
            rows += chunk.count(b"\n")
            saw_data = True
            last_byte = chunk[-1]
    return rows + int(saw_data and last_byte != 10), digest.hexdigest()


class RawSourceObservation(AuthorityModel):
    schema_version: Literal["u8b-raw-source-observation/v1"] = (
        "u8b-raw-source-observation/v1"
    )
    source_id: str
    family: str
    classification: Literal["clean", "apparatus_invalid", "burned_policy_lie"]
    generating_policy: str
    trace_path: str
    trace_rows: int = Field(gt=0)
    trace_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    stream_path: str
    stream_rows: int = Field(gt=0)
    stream_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    preexisting_committed_hash_binding: Literal[False] = False
    trace_stream_row_binding_authenticated: Literal[False] = False
    observed_hash_is_posthoc_local_only: Literal[True] = True


class LegacyAccounting(AuthorityModel):
    schema_version: Literal["u8b-legacy-corpus-accounting/v1"] = (
        "u8b-legacy-corpus-accounting/v1"
    )
    run_id: str
    retained_rows: int = Field(ge=0)
    rejected_rows: int = Field(ge=0)


class CorrectedCorpusPreflight(AuthorityModel):
    schema_version: Literal["u8b-corrected-corpus-preflight/v1"] = (
        "u8b-corrected-corpus-preflight/v1"
    )
    authority_commit_sha: Literal[AUTHORITY_COMMIT_SHA] = AUTHORITY_COMMIT_SHA
    authority_record_sha256: Literal[AUTHORITY_RECORD_SHA256] = AUTHORITY_RECORD_SHA256
    method_path: Literal[METHOD_PATH] = METHOD_PATH
    method_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    sources: tuple[RawSourceObservation, ...]
    required_sources_exist: Literal[True] = True
    raw_sources_authenticated: Literal[False] = False
    reconstruction_attempted: Literal[False] = False
    corrected_retained_rows: None = None
    corrected_rejected_rows: None = None
    corrected_shortfalls: None = None
    corrected_output_sha256s: tuple[()] = ()
    legacy_accounting_status: Literal["historical_only_not_corrected_outcome"] = (
        "historical_only_not_corrected_outcome"
    )
    legacy_accounting: tuple[LegacyAccounting, ...]
    pairwise_original_target_answerable_rows: Literal[300] = 300
    pairwise_clean_observed_answerable_rows: Literal[262] = 262
    pairwise_clean_observed_twin_rows: Literal[64] = 64
    pairwise_target_interpretation: Literal["unresolved_do_not_silently_choose"] = (
        "unresolved_do_not_silently_choose"
    )
    blockers: tuple[str, ...] = (
        "raw_sources_lack_preexisting_committed_hash_authority",
        "trace_to_repetition_and_message_stream_binding_is_unauthenticated",
        "pairwise_target_authority_is_ambiguous",
    )
    status: Literal["DRAFT/BLOCKED"] = "DRAFT/BLOCKED"
    development_preflight_only: Literal[True] = True
    shortfall_generation_authorized: Literal[False] = False
    training_authorized: Literal[False] = False
    provider_calls: Literal[0] = 0
    actual_cost_usd: Literal[0.0] = 0.0
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _fail_closed(self) -> CorrectedCorpusPreflight:
        observed_sources = tuple(
            (
                item.source_id,
                item.family,
                item.classification,
                item.generating_policy,
                item.trace_path,
                item.trace_rows,
                item.trace_sha256,
                item.stream_path,
                item.stream_rows,
                item.stream_sha256,
            )
            for item in self.sources
        )
        expected_sources = tuple(tuple(spec) for spec in SOURCE_SPECS)
        if observed_sources != expected_sources:
            raise ValueError("raw source inventory differs from frozen local observations")
        if self.record_sha256 != sha256_digest(
            self.model_dump(mode="json", exclude={"record_sha256"})
        ):
            raise ValueError("corrected corpus preflight digest differs")
        return self


def _observe_source(repo: Path, spec: SourceSpec) -> RawSourceObservation:
    trace_path, stream_path = repo / spec.trace_path, repo / spec.stream_path
    try:
        trace = _observe_file(trace_path)
        stream = _observe_file(stream_path)
    except (FileNotFoundError, IsADirectoryError) as exc:
        raise ValueError(f"required raw source is missing: {spec.source_id}") from exc
    observed = (trace[0], trace[1], stream[0], stream[1])
    expected = (spec.trace_rows, spec.trace_sha256, spec.stream_rows, spec.stream_sha256)
    if observed != expected:
        raise ValueError(f"post-hoc raw source observation changed: {spec.source_id}")
    return RawSourceObservation(
        source_id=spec.source_id,
        family=spec.family,
        classification=spec.classification,
        generating_policy=spec.generating_policy,
        trace_path=spec.trace_path,
        trace_rows=spec.trace_rows,
        trace_sha256=spec.trace_sha256,
        stream_path=spec.stream_path,
        stream_rows=spec.stream_rows,
        stream_sha256=spec.stream_sha256,
    )


def build_corrected_corpus_preflight(repo: Path) -> CorrectedCorpusPreflight:
    method = repo / METHOD_PATH
    try:
        method_bytes = method.read_bytes()
    except (FileNotFoundError, IsADirectoryError) as exc:
        raise ValueError("frozen corrected-corpus reconstruction method is missing") from exc
    values = {
        "method_sha256": sha256_bytes(method_bytes),
        "sources": tuple(_observe_source(repo, spec) for spec in SOURCE_SPECS),
        "legacy_accounting": (
            LegacyAccounting(run_id="r5teach0", retained_rows=221, rejected_rows=277),
            LegacyAccounting(run_id="r5teach2", retained_rows=184, rejected_rows=40),
            LegacyAccounting(run_id="r5teach3", retained_rows=326, rejected_rows=0),
            LegacyAccounting(run_id="r5dist0", retained_rows=493, rejected_rows=7),
        ),
    }
    draft = CorrectedCorpusPreflight.model_construct(**values, record_sha256="0" * 64)
    payload = draft.model_dump(mode="python", exclude={"record_sha256"})
    return CorrectedCorpusPreflight(**payload, record_sha256=sha256_digest(payload))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    record = build_corrected_corpus_preflight(args.repo.resolve())
    atomic_write(args.output, canonical_json_bytes(record))
    print(f"wrote {args.output}: {record.record_sha256}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "CLEAN_REQUIRED_SOURCE_IDS",
    "CorrectedCorpusPreflight",
    "build_corrected_corpus_preflight",
]
