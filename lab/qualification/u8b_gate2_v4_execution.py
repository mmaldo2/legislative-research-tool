"""Append-only Proposal V4 bound to the complete Gate 2 V2 production composition."""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Literal

from lab.qualification.canonical import canonical_json_bytes
from lab.qualification.experiment_spec import (
    RuntimeDependencyContract,
    build_runtime_dependency_contract,
)
from lab.qualification.store import atomic_write
from lab.qualification.u8b_candidate_readiness_v2 import RuntimeDistribution, _runtime_distribution
from lab.qualification.u8b_gate2_v2_selection import build_gate2_v2_identity_freeze
from lab.qualification.u8b_gate2_v3_execution import (
    PROTOCOL_V3_PATH,
    ExecutionGrantV3,
    PrimaryExecutionProposalV3,
    _finalize,
    _zip,
    build_exact_provider_policy,
)
from lab.qualification.u8b_gate2_v3_protocol import (
    TinkerPriceCertification,
    build_gate2_v3_protocol,
)

SUPERSEDED_PROPOSAL_V3_SHA256 = (
    "4941fd757780229b7c5f529d4f6f070064b318e4de327cff233b8af90c49ad12"
)
PRIMARY_PROPOSAL_V4_PATH = Path(
    "lab/qualification/specs/u8b_gate2_v2_primary_execution_proposal_v4.json"
)
PRIMARY_GRANT_V4_PATH = Path(
    "lab/qualification/specs/u8b_gate2_v2_primary_execution_grant_v4.json"
)
PRIMARY_PROPOSAL_V4_NARRATIVE_PATH = Path(
    "docs/plans/2026-07-20-u8b-gate2-v2-primary-execution-proposal-v4.md"
)
PRIMARY_PROPOSAL_V4_ARCHIVE_PATH = Path(
    "lab/qualification/portable/u8b_gate2_v2_primary_execution_proposal_v4.zip"
)
_DISTRIBUTIONS = (
    "claude-agent-sdk",
    "tinker",
    "tinker-cookbook",
    "tokenizers",
    "transformers",
)


class PrimaryExecutionProposalV4(PrimaryExecutionProposalV3):
    schema_version: Literal["u8b-gate2-v2-primary-execution-proposal/v4"] = (
        "u8b-gate2-v2-primary-execution-proposal/v4"
    )
    supersedes_ungranted_proposal_sha256: Literal[SUPERSEDED_PROPOSAL_V3_SHA256] = (
        SUPERSEDED_PROPOSAL_V3_SHA256
    )


class ExecutionGrantV4(ExecutionGrantV3):
    schema_version: Literal["u8b-gate2-v2-execution-grant/v4"] = (
        "u8b-gate2-v2-execution-grant/v4"
    )


def create_execution_grant_v4(proposal: PrimaryExecutionProposalV4) -> ExecutionGrantV4:
    return _finalize(
        ExecutionGrantV4,
        {
            "proposal_record_sha256": proposal.record_sha256,
            "protocol_record_sha256": proposal.protocol_record_sha256,
            "primary_schedule_sha256": proposal.primary_schedule_sha256,
            "provider_policy": proposal.provider_policy,
            "price_certification": proposal.price_certification,
            "experiment_debit_cap_usd": proposal.experiment_debit_cap_usd,
        },
    )


def create_primary_execution_proposal_v4(
    *,
    protocol_record_sha256: str,
    primary_schedule_sha256: str,
    reserve_order_sha256: str,
    implementation: RuntimeDependencyContract,
    runtime_distributions: Sequence[RuntimeDistribution],
) -> PrimaryExecutionProposalV4:
    return _finalize(
        PrimaryExecutionProposalV4,
        {
            "protocol_record_sha256": protocol_record_sha256,
            "primary_schedule_sha256": primary_schedule_sha256,
            "dormant_reserve_order_sha256": reserve_order_sha256,
            "provider_policy": build_exact_provider_policy(),
            "price_certification": TinkerPriceCertification(),
            "implementation": implementation,
            "runtime_distributions": tuple(runtime_distributions),
        },
    )


def verify_grant_v4(
    proposal: PrimaryExecutionProposalV4,
    grant: ExecutionGrantV4,
) -> None:
    if grant != create_execution_grant_v4(proposal):
        raise ValueError("execution grant differs from every permission-bearing V4 field")


def build_primary_execution_proposal_v4(
    repo: Path,
    *,
    implementation_commit_sha: str,
) -> PrimaryExecutionProposalV4:
    repo = repo.resolve()
    protocol = build_gate2_v3_protocol(repo)
    freeze = build_gate2_v2_identity_freeze(repo)
    return create_primary_execution_proposal_v4(
        protocol_record_sha256=protocol.record_sha256,
        primary_schedule_sha256=freeze.record.primary_identities_sha256,
        reserve_order_sha256=freeze.record.reserve_order_sha256,
        implementation=build_runtime_dependency_contract(repo, implementation_commit_sha),
        runtime_distributions=tuple(_runtime_distribution(name) for name in _DISTRIBUTIONS),
    )


def _narrative(proposal: PrimaryExecutionProposalV4) -> bytes:
    return f"""# U8B Gate 2 V2 primary execution proposal V4

Status: **PROPOSED / NOT AUTHORIZED / ZERO PROVIDER CALLS**

Implementation commit: `{proposal.implementation.implementation_commit_sha}`

Proposal record: `{proposal.record_sha256}`

This append-only V4 supersedes ungranted Proposal V3
`{SUPERSEDED_PROPOSAL_V3_SHA256}`. Earlier proposals remain immutable and ungranted.

V4 preserves V3's exact 162-position schedule, provider routing, models, adapter,
decoding, one-shot policy, transmission scope, and `$110.04631040` conservative debit.
It changes no scientific predicate or candidate identity. It binds the completed live
composition that constructs both providers after the grant, the exact seedless Tinker
sampling port, conservative per-episode accounting, and post-persistence normalization
of provider-native Claude tool-result blocks before deterministic regrading.

The authorized route remains 128 Claude Agent SDK episodes using
`claude-sonnet-4-6` and 34 Tinker episodes using `Qwen/Qwen3.5-4B` with adapter
`r4sft0-ep2`. Tinker remains temperature 0.7, top-p 0.95, seed absent, at most
2,048 sampled tokens and 20 turns, with one provider send per turn and no retries or
fallback. Any apparatus incident permanently terminates the run.

This proposal does not authorize execution, training, reserve use, Round 6, or U8C.
""".encode()


def materialize_primary_execution_proposal_v4(
    repo: Path,
    *,
    implementation_commit_sha: str,
) -> PrimaryExecutionProposalV4:
    repo = repo.resolve()
    head = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        capture_output=True,
        check=True,
    ).stdout.decode().strip()
    if head != implementation_commit_sha:
        raise ValueError("Proposal V4 materialization requires the implementation HEAD")
    status = subprocess.run(
        ["git", "-C", str(repo), "status", "--porcelain", "--untracked-files=no"],
        capture_output=True,
        check=True,
    ).stdout
    if status.strip():
        raise ValueError("Proposal V4 materialization requires a clean tracked worktree")
    protocol = build_gate2_v3_protocol(repo)
    proposal = build_primary_execution_proposal_v4(
        repo,
        implementation_commit_sha=implementation_commit_sha,
    )
    protocol_payload = canonical_json_bytes(protocol)
    proposal_payload = canonical_json_bytes(proposal)
    narrative = _narrative(proposal)
    archive = _zip(
        {
            "protocol_v3.json": protocol_payload,
            "proposal_v4.json": proposal_payload,
            "proposal_v4.md": narrative,
        }
    )
    outputs = {
        PROTOCOL_V3_PATH: protocol_payload,
        PRIMARY_PROPOSAL_V4_PATH: proposal_payload,
        PRIMARY_PROPOSAL_V4_NARRATIVE_PATH: narrative,
        PRIMARY_PROPOSAL_V4_ARCHIVE_PATH: archive,
    }
    for relative, payload in outputs.items():
        path = repo / relative
        if path.exists() and path.read_bytes() != payload:
            raise ValueError(f"refusing to replace divergent append-only artifact: {relative}")
        if not path.exists():
            atomic_write(path, payload)
    return proposal


__all__ = [
    "ExecutionGrantV4",
    "PRIMARY_GRANT_V4_PATH",
    "PRIMARY_PROPOSAL_V4_ARCHIVE_PATH",
    "PRIMARY_PROPOSAL_V4_NARRATIVE_PATH",
    "PRIMARY_PROPOSAL_V4_PATH",
    "PrimaryExecutionProposalV4",
    "build_primary_execution_proposal_v4",
    "create_execution_grant_v4",
    "create_primary_execution_proposal_v4",
    "materialize_primary_execution_proposal_v4",
    "verify_grant_v4",
]
