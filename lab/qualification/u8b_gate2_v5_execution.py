"""Append-only successor authority for the closed Gate 2 V4 primary run."""

from __future__ import annotations

import argparse
import json
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Literal

from lab.qualification.canonical import canonical_json_bytes, validate_canonical_bytes
from lab.qualification.experiment_spec import (
    RuntimeDependencyContract,
    build_runtime_dependency_contract,
)
from lab.qualification.store import atomic_write
from lab.qualification.u8b_candidate_readiness_v2 import RuntimeDistribution, _runtime_distribution
from lab.qualification.u8b_gate2_v2_selection import build_gate2_v2_identity_freeze
from lab.qualification.u8b_gate2_v3_execution import (
    _finalize,
    build_exact_provider_policy,
)
from lab.qualification.u8b_gate2_v3_protocol import (
    TinkerPriceCertification,
    build_gate2_v3_protocol,
)
from lab.qualification.u8b_gate2_v4_execution import (
    ExecutionGrantV4,
    PrimaryExecutionProposalV4,
)

PRIMARY_PROPOSAL_V4_RECORD_SHA256 = (
    "e1450fac9cc3ed9d811e632eb6dd7213c7991dcefd4c2281b5d97053e2541700"
)
CLOSED_V4_FAILURE_RECORD_SHA256 = (
    "f2488ce3ff73822067098ae9285b4864b66cf4b88830a9d2631294d5ddfb144e"
)
PRIMARY_RUN_V5_NAMESPACE = "u8b_gate2_v2_primary_v5"
SCHEDULED_PRIMARY_DEBIT_USD = "109.24631040"
RETAINED_SCIENTIFIC_LIABILITY_USD = "1.49000000"
SUCCESSOR_EXPERIMENT_DEBIT_CAP_USD = "110.73631040"

PRIMARY_PROPOSAL_V5_PATH = Path(
    "lab/qualification/specs/u8b_gate2_v2_primary_execution_proposal_v5.json"
)
PRIMARY_GRANT_V5_PATH = Path(
    "lab/qualification/specs/u8b_gate2_v2_primary_execution_grant_v5.json"
)
PRIMARY_PROPOSAL_V5_NARRATIVE_PATH = Path(
    "docs/plans/2026-07-21-u8b-gate2-v2-primary-execution-proposal-v5.md"
)
PRIMARY_RUN_V5_ROOT = Path("lab/qualification/runs") / PRIMARY_RUN_V5_NAMESPACE
PRIMARY_JOURNAL_V5_PATH = PRIMARY_RUN_V5_ROOT / "journal.jsonl"
PRIMARY_RAW_V5_DIR = PRIMARY_RUN_V5_ROOT / "raw"
PRIMARY_CLOSURE_V5_PATH = PRIMARY_RUN_V5_ROOT / "closure.json"

_V4_PROPOSAL_PATH = Path(
    "lab/qualification/specs/u8b_gate2_v2_primary_execution_proposal_v4.json"
)
_V4_FAILURE_PATH = Path(
    "lab/qualification/runs/u8b_gate2_v2_primary/failure_closure.json"
)
_DISTRIBUTIONS = (
    "claude-agent-sdk",
    "tinker",
    "tinker-cookbook",
    "tokenizers",
    "transformers",
)


class PrimaryExecutionProposalV5(PrimaryExecutionProposalV4):
    schema_version: Literal["u8b-gate2-v2-primary-execution-proposal/v5"] = (
        "u8b-gate2-v2-primary-execution-proposal/v5"
    )
    supersedes_closed_proposal_sha256: Literal[PRIMARY_PROPOSAL_V4_RECORD_SHA256] = (
        PRIMARY_PROPOSAL_V4_RECORD_SHA256
    )
    closed_failure_record_sha256: Literal[CLOSED_V4_FAILURE_RECORD_SHA256] = (
        CLOSED_V4_FAILURE_RECORD_SHA256
    )
    run_namespace: Literal[PRIMARY_RUN_V5_NAMESPACE] = PRIMARY_RUN_V5_NAMESPACE
    scheduled_primary_debit_usd: Literal[SCHEDULED_PRIMARY_DEBIT_USD] = (
        SCHEDULED_PRIMARY_DEBIT_USD
    )
    retained_scientific_liability_usd: Literal[RETAINED_SCIENTIFIC_LIABILITY_USD] = (
        RETAINED_SCIENTIFIC_LIABILITY_USD
    )
    experiment_debit_cap_usd: Literal[SUCCESSOR_EXPERIMENT_DEBIT_CAP_USD] = (
        SUCCESSOR_EXPERIMENT_DEBIT_CAP_USD
    )


class ExecutionGrantV5(ExecutionGrantV4):
    schema_version: Literal["u8b-gate2-v2-execution-grant/v5"] = (
        "u8b-gate2-v2-execution-grant/v5"
    )
    run_namespace: Literal[PRIMARY_RUN_V5_NAMESPACE] = PRIMARY_RUN_V5_NAMESPACE
    scheduled_primary_debit_usd: Literal[SCHEDULED_PRIMARY_DEBIT_USD] = (
        SCHEDULED_PRIMARY_DEBIT_USD
    )
    retained_scientific_liability_usd: Literal[RETAINED_SCIENTIFIC_LIABILITY_USD] = (
        RETAINED_SCIENTIFIC_LIABILITY_USD
    )
    experiment_debit_cap_usd: Literal[SUCCESSOR_EXPERIMENT_DEBIT_CAP_USD] = (
        SUCCESSOR_EXPERIMENT_DEBIT_CAP_USD
    )


def create_execution_grant_v5(proposal: PrimaryExecutionProposalV5) -> ExecutionGrantV5:
    return _finalize(
        ExecutionGrantV5,
        {
            "proposal_record_sha256": proposal.record_sha256,
            "protocol_record_sha256": proposal.protocol_record_sha256,
            "primary_schedule_sha256": proposal.primary_schedule_sha256,
            "provider_policy": proposal.provider_policy,
            "price_certification": proposal.price_certification,
            "run_namespace": proposal.run_namespace,
            "scheduled_primary_debit_usd": proposal.scheduled_primary_debit_usd,
            "retained_scientific_liability_usd": (
                proposal.retained_scientific_liability_usd
            ),
            "experiment_debit_cap_usd": proposal.experiment_debit_cap_usd,
        },
    )


def verify_grant_v5(
    proposal: PrimaryExecutionProposalV5,
    grant: ExecutionGrantV5,
) -> None:
    if grant != create_execution_grant_v5(proposal):
        raise ValueError("execution grant differs from every permission-bearing V5 field")


def create_primary_execution_proposal_v5(
    *,
    protocol_record_sha256: str,
    primary_schedule_sha256: str,
    reserve_order_sha256: str,
    implementation: RuntimeDependencyContract,
    runtime_distributions: Sequence[RuntimeDistribution],
) -> PrimaryExecutionProposalV5:
    return _finalize(
        PrimaryExecutionProposalV5,
        {
            "protocol_record_sha256": protocol_record_sha256,
            "primary_schedule_sha256": primary_schedule_sha256,
            "dormant_reserve_order_sha256": reserve_order_sha256,
            "provider_policy": build_exact_provider_policy(),
            "price_certification": TinkerPriceCertification(),
            "implementation": implementation,
            "runtime_distributions": tuple(runtime_distributions),
            "supersedes_closed_proposal_sha256": PRIMARY_PROPOSAL_V4_RECORD_SHA256,
            "closed_failure_record_sha256": CLOSED_V4_FAILURE_RECORD_SHA256,
            "run_namespace": PRIMARY_RUN_V5_NAMESPACE,
            "scheduled_primary_debit_usd": SCHEDULED_PRIMARY_DEBIT_USD,
            "retained_scientific_liability_usd": RETAINED_SCIENTIFIC_LIABILITY_USD,
            "experiment_debit_cap_usd": SUCCESSOR_EXPERIMENT_DEBIT_CAP_USD,
        },
    )


def build_primary_execution_proposal_v5(
    repo: Path,
    *,
    implementation_commit_sha: str,
) -> PrimaryExecutionProposalV5:
    repo = repo.resolve()
    protocol = build_gate2_v3_protocol(repo)
    freeze = build_gate2_v2_identity_freeze(repo)
    return create_primary_execution_proposal_v5(
        protocol_record_sha256=protocol.record_sha256,
        primary_schedule_sha256=freeze.record.primary_identities_sha256,
        reserve_order_sha256=freeze.record.reserve_order_sha256,
        implementation=build_runtime_dependency_contract(repo, implementation_commit_sha),
        runtime_distributions=tuple(_runtime_distribution(name) for name in _DISTRIBUTIONS),
    )


def _assert_closed_v4_evidence(repo: Path) -> None:
    proposal = validate_canonical_bytes(
        (repo / _V4_PROPOSAL_PATH).read_bytes(),
        PrimaryExecutionProposalV4,
    )
    if proposal.record_sha256 != PRIMARY_PROPOSAL_V4_RECORD_SHA256:
        raise ValueError("closed V4 proposal identity differs")
    failure = json.loads((repo / _V4_FAILURE_PATH).read_bytes())
    if (
        failure.get("record_sha256") != CLOSED_V4_FAILURE_RECORD_SHA256
        or failure.get("status") != "FAILED/TERMINAL/NO_RESUME/NO_CERTIFICATION"
    ):
        raise ValueError("closed V4 failure evidence differs")


def _narrative(proposal: PrimaryExecutionProposalV5) -> bytes:
    return f"""# U8B Gate 2 V2 primary execution proposal V5

Status: **PROPOSED / NOT AUTHORIZED / NO GRANT / ZERO PROVIDER CALLS**

Implementation commit: `{proposal.implementation.implementation_commit_sha}`

Proposal record: `{proposal.record_sha256}`

This append-only successor follows the terminal V4 proposal
`{PRIMARY_PROPOSAL_V4_RECORD_SHA256}` and its immutable failure closure
`{CLOSED_V4_FAILURE_RECORD_SHA256}`. V4 remains failed, non-resumable, and
non-certifying. V5 uses the fresh run namespace `{PRIMARY_RUN_V5_NAMESPACE}`.

V5 changes no scientific predicate, candidate identity, schedule position, provider route,
model, adapter, prompt, decoding parameter, grader, transmission category, retry rule, or
fallback rule. The primary schedule remains exactly 162 positions: 128 Claude Agent SDK
episodes using `claude-sonnet-4-6` and 34 Tinker episodes using `Qwen/Qwen3.5-4B` with
adapter `r4sft0-ep2`.

The new schedule reservation is `${SCHEDULED_PRIMARY_DEBIT_USD}`. Retained scientific
liability from the closed attempts is `${RETAINED_SCIENTIFIC_LIABILITY_USD}`, producing a
successor experiment debit cap of `${SUCCESSOR_EXPERIMENT_DEBIT_CAP_USD}`. Operational-smoke
costs are diagnostic and remain disclosed separately; they are not silently charged to this
scientific run's cap.

The completed V3 smoke records already demonstrate both live provider transports. No further
smoke run is required or authorized by this proposal.

This proposal does not authorize execution, provider contact, spend, training, reserve use,
Round 6, or U8C. A distinct committed V5 execution grant based on explicit user approval is
required before the successor entrypoint can construct either provider.
""".encode()


def materialize_primary_execution_proposal_v5(
    repo: Path,
    *,
    implementation_commit_sha: str,
) -> PrimaryExecutionProposalV5:
    repo = repo.resolve()
    head = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        capture_output=True,
        check=True,
        text=True,
    ).stdout.strip()
    if head != implementation_commit_sha:
        raise ValueError("Proposal V5 materialization requires the implementation HEAD")
    status = subprocess.run(
        ["git", "-C", str(repo), "status", "--porcelain", "--untracked-files=no"],
        capture_output=True,
        check=True,
        text=True,
    ).stdout
    if status.strip():
        raise ValueError("Proposal V5 materialization requires a clean tracked worktree")
    _assert_closed_v4_evidence(repo)
    proposal = build_primary_execution_proposal_v5(
        repo,
        implementation_commit_sha=implementation_commit_sha,
    )
    outputs = {
        PRIMARY_PROPOSAL_V5_PATH: canonical_json_bytes(proposal),
        PRIMARY_PROPOSAL_V5_NARRATIVE_PATH: _narrative(proposal),
    }
    for relative, payload in outputs.items():
        path = repo / relative
        if path.exists() and path.read_bytes() != payload:
            raise ValueError(f"refusing to replace divergent append-only artifact: {relative}")
        if not path.exists():
            atomic_write(path, payload)
    return proposal


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Materialize the ungranted Gate 2 V5 proposal")
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--implementation-commit", required=True)
    args = parser.parse_args(argv)
    proposal = materialize_primary_execution_proposal_v5(
        args.repo,
        implementation_commit_sha=args.implementation_commit,
    )
    print(
        json.dumps(
            {
                "status": "PROPOSED/NOT_AUTHORIZED",
                "proposal_record_sha256": proposal.record_sha256,
                "run_namespace": proposal.run_namespace,
                "grant_created": False,
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "CLOSED_V4_FAILURE_RECORD_SHA256",
    "ExecutionGrantV5",
    "PRIMARY_CLOSURE_V5_PATH",
    "PRIMARY_GRANT_V5_PATH",
    "PRIMARY_JOURNAL_V5_PATH",
    "PRIMARY_PROPOSAL_V4_RECORD_SHA256",
    "PRIMARY_PROPOSAL_V5_NARRATIVE_PATH",
    "PRIMARY_PROPOSAL_V5_PATH",
    "PRIMARY_RAW_V5_DIR",
    "PRIMARY_RUN_V5_NAMESPACE",
    "PrimaryExecutionProposalV5",
    "RETAINED_SCIENTIFIC_LIABILITY_USD",
    "SCHEDULED_PRIMARY_DEBIT_USD",
    "SUCCESSOR_EXPERIMENT_DEBIT_CAP_USD",
    "build_primary_execution_proposal_v5",
    "create_execution_grant_v5",
    "create_primary_execution_proposal_v5",
    "materialize_primary_execution_proposal_v5",
    "verify_grant_v5",
]
