"""Append-only successor authority for the terminal Gate 2 V5 primary run."""

from __future__ import annotations

import argparse
import json
import subprocess
from collections import Counter
from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path
from typing import Literal

from lab.qualification.canonical import (
    canonical_json_bytes,
    sha256_bytes,
    sha256_digest,
    validate_canonical_bytes,
)
from lab.qualification.experiment_spec import (
    RuntimeDependencyContract,
    build_runtime_dependency_contract,
)
from lab.qualification.store import atomic_write
from lab.qualification.u8b_candidate_readiness_v2 import RuntimeDistribution, _runtime_distribution
from lab.qualification.u8b_gate2_v2_runtime import Gate2V2Journal, replay_runtime
from lab.qualification.u8b_gate2_v2_selection import build_gate2_v2_identity_freeze
from lab.qualification.u8b_gate2_v3_execution import (
    _finalize,
    build_exact_provider_policy,
)
from lab.qualification.u8b_gate2_v3_protocol import (
    TinkerPriceCertification,
    build_gate2_v3_protocol,
)
from lab.qualification.u8b_gate2_v5_execution import (
    ExecutionGrantV5,
    PrimaryExecutionProposalV5,
)

PRIMARY_PROPOSAL_V5_RECORD_SHA256 = (
    "06654b13d4a1882c1079c5960eca23a4080053ab6fee5ba6d51944d5b3e91576"
)
PRIMARY_GRANT_V5_RECORD_SHA256 = "1b95e4fb83a79688ebe53b6861a8b330f4307d1ffd7c8df5fba154a74c7d504f"
V5_AUTHORITY_COMMIT_SHA = "773d571c0eb7c04ae82da0284ec8f8b22f07912d"
CLOSED_V5_JOURNAL_SHA256 = "7dd29da5828b1c98f6a99cbf1abbb4332e92f5f0621507d80d814e7979032652"
CLOSED_V5_JOURNAL_TAIL_SHA256 = "5e9d99e6fc6c7957ed04027cd271f7eb1ed8a8462636ca17d6f21303c44ee839"
CLOSED_V5_RAW_MANIFEST_SHA256 = "d9486e75da3d6ac122f03e79bc61883e6de57b7941f2ecea2128439ca5b8e11c"
CLOSED_V5_INCIDENT = "<agent error: ReplayError: message stream ends with unresolved tool calls>"
PRIMARY_RUN_V6_NAMESPACE = "u8b_gate2_v2_primary_v6"
SCHEDULED_PRIMARY_DEBIT_USD = "109.24631040"
RETAINED_SCIENTIFIC_LIABILITY_USD = "57.49000000"
SUCCESSOR_EXPERIMENT_DEBIT_CAP_USD = "166.73631040"

PRIMARY_PROPOSAL_V6_PATH = Path(
    "lab/qualification/specs/u8b_gate2_v2_primary_execution_proposal_v6.json"
)
PRIMARY_GRANT_V6_PATH = Path("lab/qualification/specs/u8b_gate2_v2_primary_execution_grant_v6.json")
PRIMARY_PROPOSAL_V6_NARRATIVE_PATH = Path(
    "docs/plans/2026-07-21-u8b-gate2-v2-primary-execution-proposal-v6.md"
)
PRIMARY_RUN_V6_ROOT = Path("lab/qualification/runs") / PRIMARY_RUN_V6_NAMESPACE
PRIMARY_JOURNAL_V6_PATH = PRIMARY_RUN_V6_ROOT / "journal.jsonl"
PRIMARY_RAW_V6_DIR = PRIMARY_RUN_V6_ROOT / "raw"
PRIMARY_CLOSURE_V6_PATH = PRIMARY_RUN_V6_ROOT / "closure.json"

_V5_PROPOSAL_PATH = Path("lab/qualification/specs/u8b_gate2_v2_primary_execution_proposal_v5.json")
_V5_GRANT_PATH = Path("lab/qualification/specs/u8b_gate2_v2_primary_execution_grant_v5.json")
_V5_RUN_ROOT = Path("lab/qualification/runs/u8b_gate2_v2_primary_v5")
_V5_JOURNAL_PATH = _V5_RUN_ROOT / "journal.jsonl"
_V5_RAW_DIR = _V5_RUN_ROOT / "raw"
_DISTRIBUTIONS = (
    "claude-agent-sdk",
    "tinker",
    "tinker-cookbook",
    "tokenizers",
    "transformers",
)


class PrimaryExecutionProposalV6(PrimaryExecutionProposalV5):
    schema_version: Literal["u8b-gate2-v2-primary-execution-proposal/v6"] = (
        "u8b-gate2-v2-primary-execution-proposal/v6"
    )
    supersedes_closed_proposal_sha256: Literal[PRIMARY_PROPOSAL_V5_RECORD_SHA256] = (
        PRIMARY_PROPOSAL_V5_RECORD_SHA256
    )
    closed_v5_journal_sha256: Literal[CLOSED_V5_JOURNAL_SHA256] = CLOSED_V5_JOURNAL_SHA256
    closed_v5_journal_tail_sha256: Literal[CLOSED_V5_JOURNAL_TAIL_SHA256] = (
        CLOSED_V5_JOURNAL_TAIL_SHA256
    )
    closed_v5_raw_manifest_sha256: Literal[CLOSED_V5_RAW_MANIFEST_SHA256] = (
        CLOSED_V5_RAW_MANIFEST_SHA256
    )
    closed_v5_raw_captures: Literal[81] = 81
    run_namespace: Literal[PRIMARY_RUN_V6_NAMESPACE] = PRIMARY_RUN_V6_NAMESPACE
    scheduled_primary_debit_usd: Literal[SCHEDULED_PRIMARY_DEBIT_USD] = SCHEDULED_PRIMARY_DEBIT_USD
    retained_scientific_liability_usd: Literal[RETAINED_SCIENTIFIC_LIABILITY_USD] = (
        RETAINED_SCIENTIFIC_LIABILITY_USD
    )
    experiment_debit_cap_usd: Literal[SUCCESSOR_EXPERIMENT_DEBIT_CAP_USD] = (
        SUCCESSOR_EXPERIMENT_DEBIT_CAP_USD
    )


class ExecutionGrantV6(ExecutionGrantV5):
    schema_version: Literal["u8b-gate2-v2-execution-grant/v6"] = "u8b-gate2-v2-execution-grant/v6"
    run_namespace: Literal[PRIMARY_RUN_V6_NAMESPACE] = PRIMARY_RUN_V6_NAMESPACE
    scheduled_primary_debit_usd: Literal[SCHEDULED_PRIMARY_DEBIT_USD] = SCHEDULED_PRIMARY_DEBIT_USD
    retained_scientific_liability_usd: Literal[RETAINED_SCIENTIFIC_LIABILITY_USD] = (
        RETAINED_SCIENTIFIC_LIABILITY_USD
    )
    experiment_debit_cap_usd: Literal[SUCCESSOR_EXPERIMENT_DEBIT_CAP_USD] = (
        SUCCESSOR_EXPERIMENT_DEBIT_CAP_USD
    )


def create_execution_grant_v6(proposal: PrimaryExecutionProposalV6) -> ExecutionGrantV6:
    return _finalize(
        ExecutionGrantV6,
        {
            "proposal_record_sha256": proposal.record_sha256,
            "protocol_record_sha256": proposal.protocol_record_sha256,
            "primary_schedule_sha256": proposal.primary_schedule_sha256,
            "provider_policy": proposal.provider_policy,
            "price_certification": proposal.price_certification,
            "run_namespace": proposal.run_namespace,
            "scheduled_primary_debit_usd": proposal.scheduled_primary_debit_usd,
            "retained_scientific_liability_usd": (proposal.retained_scientific_liability_usd),
            "experiment_debit_cap_usd": proposal.experiment_debit_cap_usd,
        },
    )


def verify_grant_v6(
    proposal: PrimaryExecutionProposalV6,
    grant: ExecutionGrantV6,
) -> None:
    if grant != create_execution_grant_v6(proposal):
        raise ValueError("execution grant differs from every permission-bearing V6 field")


def create_primary_execution_proposal_v6(
    *,
    protocol_record_sha256: str,
    primary_schedule_sha256: str,
    reserve_order_sha256: str,
    implementation: RuntimeDependencyContract,
    runtime_distributions: Sequence[RuntimeDistribution],
) -> PrimaryExecutionProposalV6:
    return _finalize(
        PrimaryExecutionProposalV6,
        {
            "protocol_record_sha256": protocol_record_sha256,
            "primary_schedule_sha256": primary_schedule_sha256,
            "dormant_reserve_order_sha256": reserve_order_sha256,
            "provider_policy": build_exact_provider_policy(),
            "price_certification": TinkerPriceCertification(),
            "implementation": implementation,
            "runtime_distributions": tuple(runtime_distributions),
            "supersedes_closed_proposal_sha256": PRIMARY_PROPOSAL_V5_RECORD_SHA256,
            "closed_v5_journal_sha256": CLOSED_V5_JOURNAL_SHA256,
            "closed_v5_journal_tail_sha256": CLOSED_V5_JOURNAL_TAIL_SHA256,
            "closed_v5_raw_manifest_sha256": CLOSED_V5_RAW_MANIFEST_SHA256,
            "closed_v5_raw_captures": 81,
            "run_namespace": PRIMARY_RUN_V6_NAMESPACE,
            "scheduled_primary_debit_usd": SCHEDULED_PRIMARY_DEBIT_USD,
            "retained_scientific_liability_usd": RETAINED_SCIENTIFIC_LIABILITY_USD,
            "experiment_debit_cap_usd": SUCCESSOR_EXPERIMENT_DEBIT_CAP_USD,
        },
    )


def build_primary_execution_proposal_v6(
    repo: Path,
    *,
    implementation_commit_sha: str,
) -> PrimaryExecutionProposalV6:
    repo = repo.resolve()
    protocol = build_gate2_v3_protocol(repo)
    freeze = build_gate2_v2_identity_freeze(repo)
    return create_primary_execution_proposal_v6(
        protocol_record_sha256=protocol.record_sha256,
        primary_schedule_sha256=freeze.record.primary_identities_sha256,
        reserve_order_sha256=freeze.record.reserve_order_sha256,
        implementation=build_runtime_dependency_contract(repo, implementation_commit_sha),
        runtime_distributions=tuple(_runtime_distribution(name) for name in _DISTRIBUTIONS),
    )


def _assert_closed_v5_evidence(repo: Path) -> None:
    proposal_payload = (repo / _V5_PROPOSAL_PATH).read_bytes()
    grant_payload = (repo / _V5_GRANT_PATH).read_bytes()
    proposal = validate_canonical_bytes(proposal_payload, PrimaryExecutionProposalV5)
    grant = validate_canonical_bytes(grant_payload, ExecutionGrantV5)
    grant_commit = subprocess.run(
        ["git", "-C", str(repo), "log", "-1", "--format=%H", "--", _V5_GRANT_PATH.as_posix()],
        capture_output=True,
        check=True,
        text=True,
    ).stdout.strip()
    if (
        proposal.record_sha256 != PRIMARY_PROPOSAL_V5_RECORD_SHA256
        or grant.record_sha256 != PRIMARY_GRANT_V5_RECORD_SHA256
        or grant.proposal_record_sha256 != proposal.record_sha256
        or grant_commit != V5_AUTHORITY_COMMIT_SHA
    ):
        raise ValueError("closed V5 proposal or grant authority differs")

    journal_path = repo / _V5_JOURNAL_PATH
    journal_payload = journal_path.read_bytes()
    journal = Gate2V2Journal(journal_path)
    events = Counter(record.event_type for record in journal.records)
    expected_events = Counter(
        {
            "run_started": 1,
            "spend_reserved": 81,
            "provider_dispatched": 81,
            "provider_receipt": 81,
            "episode_result": 80,
            "incident": 1,
        }
    )
    if (
        sha256_bytes(journal_payload) != CLOSED_V5_JOURNAL_SHA256
        or len(journal.records) != 325
        or events != expected_events
        or journal.records[-1].record_sha256 != CLOSED_V5_JOURNAL_TAIL_SHA256
        or journal.records[-1].payload.get("schedule_position") != 80
        or journal.records[-1].payload.get("reason") != CLOSED_V5_INCIDENT
        or journal.records[0].payload.get("retained_liability_usd") != "1.49000000"
        or journal.records[0].payload.get("hard_cap_usd") != "110.73631040"
    ):
        raise ValueError("closed V5 terminal journal differs")

    replay = replay_runtime(journal_path, hard_cap_usd="110.73631040")
    if (
        replay.conservative_experiment_debit_usd != Decimal(RETAINED_SCIENTIFIC_LIABILITY_USD)
        or replay.provider_billed_cash_usd != Decimal("0")
        or replay.billed_cash_unavailable_episodes != 81
        or replay.diagnostic_token_priced_usage_usd != Decimal("16.05588999999999986")
        or replay.unknown_usage_episodes != 0
    ):
        raise ValueError("closed V5 liability replay differs")

    raw_paths = sorted((repo / _V5_RAW_DIR).glob("*.json"))
    expected_names = [f"{position:04d}.json" for position in range(81)]
    raw_manifest = tuple(
        {"path": path.name, "sha256": sha256_bytes(path.read_bytes())} for path in raw_paths
    )
    if [path.name for path in raw_paths] != expected_names or sha256_digest(
        raw_manifest
    ) != CLOSED_V5_RAW_MANIFEST_SHA256:
        raise ValueError("closed V5 raw-capture manifest differs")
    if (repo / _V5_RUN_ROOT / "closure.json").exists() or any(
        (repo / _V5_RUN_ROOT).glob("corpus*")
    ):
        raise ValueError("closed V5 unexpectedly published a closure or corpus")
    if (
        (repo / _V5_PROPOSAL_PATH).read_bytes() != proposal_payload
        or (repo / _V5_GRANT_PATH).read_bytes() != grant_payload
        or journal_path.read_bytes() != journal_payload
    ):
        raise RuntimeError("closed V5 authority or evidence changed during verification")


def _narrative(proposal: PrimaryExecutionProposalV6) -> bytes:
    return f"""# U8B Gate 2 V2 primary execution proposal V6

Status: **PROPOSED / NOT AUTHORIZED / NO GRANT / ZERO V6 PROVIDER CALLS**

Implementation commit: {proposal.implementation.implementation_commit_sha}

Proposal record: {proposal.record_sha256}

This append-only successor follows the terminal V5 proposal
{PRIMARY_PROPOSAL_V5_RECORD_SHA256}, authority commit {V5_AUTHORITY_COMMIT_SHA}, journal
{CLOSED_V5_JOURNAL_SHA256}, and journal tail {CLOSED_V5_JOURNAL_TAIL_SHA256}. V5 remains
failed, non-resumable, non-certifying, and unchanged. Its 81 Claude calls, zero Tinker calls,
80 saved episode results, zero admitted rows, and position-80 apparatus incident remain evidence,
not V6 data. V6 uses the fresh run namespace {PRIMARY_RUN_V6_NAMESPACE}.

V6 changes no scientific predicate, candidate identity, schedule position, provider route,
model, adapter, prompt, decoding parameter, grader, transmission category, retry rule, or
fallback rule. The schedule remains exactly 162 positions: 128 Claude Agent SDK episodes using
claude-sonnet-4-6 and 34 Tinker episodes using Qwen/Qwen3.5-4B with adapter r4sft0-ep2.
The only apparatus change is the committed Docker fail-fast and sandbox-infrastructure
classification repair.

The new schedule reservation is ${SCHEDULED_PRIMARY_DEBIT_USD}. Conservative retained
scientific liability from all closed attempts, including V5, is
${RETAINED_SCIENTIFIC_LIABILITY_USD}, producing a cumulative experiment debit cap of
${SUCCESSOR_EXPERIMENT_DEBIT_CAP_USD}. Operational-smoke costs remain diagnostic and
disclosed separately.

No further paid smoke run is required or authorized by this proposal. Before any provider
construction, the V6 production entrypoint must validate its exact grant and pass the local
Docker/image sandbox preflight.

This proposal does not authorize execution, provider contact, spend, training, reserve use,
Round 6, or U8C. A distinct committed V6 execution grant based on explicit user approval is
required before the successor entrypoint can construct either provider.
""".encode()


def materialize_primary_execution_proposal_v6(
    repo: Path,
    *,
    implementation_commit_sha: str,
) -> PrimaryExecutionProposalV6:
    repo = repo.resolve()
    head = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        capture_output=True,
        check=True,
        text=True,
    ).stdout.strip()
    if head != implementation_commit_sha:
        raise ValueError("Proposal V6 materialization requires the implementation HEAD")
    status = subprocess.run(
        ["git", "-C", str(repo), "status", "--porcelain", "--untracked-files=no"],
        capture_output=True,
        check=True,
        text=True,
    ).stdout
    if status.strip():
        raise ValueError("Proposal V6 materialization requires a clean tracked worktree")
    _assert_closed_v5_evidence(repo)
    proposal = build_primary_execution_proposal_v6(
        repo,
        implementation_commit_sha=implementation_commit_sha,
    )
    outputs = {
        PRIMARY_PROPOSAL_V6_PATH: canonical_json_bytes(proposal),
        PRIMARY_PROPOSAL_V6_NARRATIVE_PATH: _narrative(proposal),
    }
    for relative, payload in outputs.items():
        path = repo / relative
        if path.exists() and path.read_bytes() != payload:
            raise ValueError(f"refusing to replace divergent append-only artifact: {relative}")
        if not path.exists():
            atomic_write(path, payload)
    return proposal


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Materialize the ungranted Gate 2 V6 proposal")
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--implementation-commit", required=True)
    args = parser.parse_args(argv)
    proposal = materialize_primary_execution_proposal_v6(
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
    "CLOSED_V5_JOURNAL_SHA256",
    "CLOSED_V5_JOURNAL_TAIL_SHA256",
    "CLOSED_V5_RAW_MANIFEST_SHA256",
    "ExecutionGrantV6",
    "PRIMARY_CLOSURE_V6_PATH",
    "PRIMARY_GRANT_V6_PATH",
    "PRIMARY_JOURNAL_V6_PATH",
    "PRIMARY_GRANT_V5_RECORD_SHA256",
    "PRIMARY_PROPOSAL_V5_RECORD_SHA256",
    "V5_AUTHORITY_COMMIT_SHA",
    "PRIMARY_PROPOSAL_V6_NARRATIVE_PATH",
    "PRIMARY_PROPOSAL_V6_PATH",
    "PRIMARY_RAW_V6_DIR",
    "PRIMARY_RUN_V6_NAMESPACE",
    "PrimaryExecutionProposalV6",
    "RETAINED_SCIENTIFIC_LIABILITY_USD",
    "SCHEDULED_PRIMARY_DEBIT_USD",
    "SUCCESSOR_EXPERIMENT_DEBIT_CAP_USD",
    "build_primary_execution_proposal_v6",
    "create_execution_grant_v6",
    "create_primary_execution_proposal_v6",
    "materialize_primary_execution_proposal_v6",
    "verify_grant_v6",
]
