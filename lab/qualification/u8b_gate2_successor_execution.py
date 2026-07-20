"""Prospective paid-execution authority for the U8B Gate 2 successor schedule.

Import and authority materialization are local-only. Provider access is reachable only
through a committed authority whose implementation and successor freeze both predate it.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest, validate_canonical_bytes
from .experiment_spec import (
    RuntimeDependencyContract,
    authenticate_runtime_dependency_contract,
    build_runtime_dependency_contract,
)
from .models import AuthorityModel
from .store import atomic_write
from .u8b_candidate_readiness_v2 import RuntimeDistribution, _runtime_distribution
from .u8b_gate2_execution import (
    AUTHORITY_PATH as PARENT_AUTHORITY_PATH,
)
from .u8b_gate2_execution import (
    Gate1Evidence,
    Gate2ScheduleItem,
    Gate2TokenizerBinding,
    _assert_no_untracked_runtime_code,
    build_execution_schedule,
    build_tokenizer_binding,
)
from .u8b_gate2_execution import (
    Gate2ExecutionAuthority as ParentExecutionAuthority,
)
from .u8b_gate2_successor import (
    ARCHIVE_PATH as FREEZE_ARCHIVE_PATH,
)
from .u8b_gate2_successor import (
    AUTHORITY_PATH as SUCCESSOR_AUTHORITY_PATH,
)
from .u8b_gate2_successor import (
    FREEZE_PATH as FREEZE_RECORD_PATH,
)
from .u8b_gate2_successor import (
    REPLACEMENT_ID,
    SuccessorAuthority,
    SuccessorFreeze,
    build_successor_selection,
)
from .u8b_selection_algorithm import SelectionCandidate
from .u8b_topup_selection import TemplatePolicy

DOC_PATH = "docs/plans/2026-07-19-u8b-gate2-successor-execution-authority.md"
MODULE_PATH = "lab/qualification/u8b_gate2_successor_execution.py"
RUNTIME_PATH = "lab/qualification/u8b_gate2_successor_runtime.py"
AUTHORITY_PATH = "lab/qualification/specs/u8b_gate2_successor_execution_authority.json"
SOURCE_FREEZE_ARCHIVE_PATH = "lab/qualification/portable/u8b_topup_identity_freeze_v2.zip"
SUCCESSOR_FREEZE_COMMIT = "519940a7d13feb814095cd5897b495da8bd70b56"
PARENT_AUTHORITY_COMMIT = "c76fe4f90b7db5cb6fccfe36ee56195055387bb2"
HARD_CAP_USD = __import__("decimal").Decimal("59.60000000")
CUMULATIVE_HARD_CAP_USD = "60.00000000"
PARENT_RETAINED_LIABILITY_USD = "0.40000000"
AUTHORIZATION_UTTERANCE = "Okay go ahead"
AUTHORIZATION_SCOPE = (
    "execute_once_the_committed_162_identity_successor_schedule_transmitting_frozen_"
    "prompts_legislative_context_tool_observations_model_interactions_and_outputs_to_"
    "anthropic_and_tinker_under_the_cumulative_60_usd_cap"
)
IMPLEMENTATION_PATHS = (
    DOC_PATH,
    MODULE_PATH,
    RUNTIME_PATH,
    "lab/qualification/u8b_gate2_runtime.py",
    "lab/qualification/u8b_gate2_successor.py",
    "lab/solvers.py",
    "lab/openmodel_driver.py",
    "tests/test_lab/test_qualification_u8b_gate2_successor_execution.py",
    "tests/test_lab/test_qualification_u8b_gate2_successor_runtime.py",
    "tests/test_lab/test_agent_sdk_backend.py",
)


def _git(repo: Path, *args: str) -> bytes:
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True)
    if result.returncode:
        raise ValueError(result.stderr.decode(errors="replace").strip())
    return result.stdout


def _commit(repo: Path, ref: str) -> str:
    value = _git(repo, "rev-parse", f"{ref}^{{commit}}").decode().strip()
    if not re.fullmatch(r"[0-9a-f]{40}", value):
        raise ValueError("invalid commit identity")
    return value


def _ancestor(repo: Path, earlier: str, later: str) -> None:
    result = subprocess.run(
        ["git", "-C", str(repo), "merge-base", "--is-ancestor", earlier, later],
        capture_output=True,
    )
    if result.returncode or earlier == later:
        raise ValueError(f"required commit ordering absent: {earlier} -> {later}")


def _at_commit(repo: Path, commit: str, path: str) -> bytes:
    payload = _git(repo, "show", f"{commit}:{path}")
    if (repo / path).read_bytes() != payload:
        raise ValueError(f"{path} differs from committed bytes at {commit}")
    return payload


def _runtime_distributions() -> tuple[RuntimeDistribution, ...]:
    return tuple(
        sorted(
            (
                _runtime_distribution("claude-agent-sdk"),
                _runtime_distribution("tinker"),
                _runtime_distribution("tinker-cookbook"),
                _runtime_distribution("tokenizers"),
                _runtime_distribution("transformers"),
            ),
            key=lambda item: item.name,
        )
    )


def _load_successor_chain(repo: Path) -> tuple[SuccessorAuthority, SuccessorFreeze]:
    freeze_commit = _commit(repo, SUCCESSOR_FREEZE_COMMIT)
    if freeze_commit != SUCCESSOR_FREEZE_COMMIT:
        raise ValueError("successor freeze commit moved")
    successor = validate_canonical_bytes(
        _at_commit(repo, freeze_commit, SUCCESSOR_AUTHORITY_PATH), SuccessorAuthority
    )
    freeze = validate_canonical_bytes(
        _at_commit(repo, freeze_commit, FREEZE_RECORD_PATH), SuccessorFreeze
    )
    archive = _at_commit(repo, freeze_commit, FREEZE_ARCHIVE_PATH)
    if (
        freeze.authority_record_sha256 != successor.record_sha256
        or freeze.archive_sha256 != sha256_bytes(archive)
        or freeze.selected_identities_sha256 != successor.selected_identities_sha256
    ):
        raise ValueError("successor authority/freeze chain differs")
    return successor, freeze


def load_frozen_candidates(
    repo: Path, _gate1: object | None = None
) -> tuple[SelectionCandidate, ...]:
    repo = repo.resolve()
    successor, freeze = _load_successor_chain(repo)
    selection = build_successor_selection(repo)
    if (
        sha256_bytes(selection.payload) != freeze.selected_identities_sha256
        or selection.candidates[0].candidate_id != REPLACEMENT_ID
    ):
        raise ValueError("successor candidate reconstruction differs")
    return selection.candidates


class SuccessorRetryContract(AuthorityModel):
    external_episode_retries: Literal[0] = 0
    parent_exposed_identity_retried: Literal[False] = False
    deterministic_replacement_identities: Literal[1] = 1
    further_replacements_permitted: Literal[False] = False
    seed_search: Literal[False] = False
    tinker_client_retry_logic: Literal["disabled"] = "disabled"
    tinker_provider_send_attempts_per_turn: Literal[1] = 1
    agent_sdk_application_retries: Literal[0] = 0
    subscription_null_aggregate_cost_policy: Literal[
        "valid_per_turn_receipts_debit_full_episode_cap"
    ] = "valid_per_turn_receipts_debit_full_episode_cap"
    raw_episode_fsynced_before_receipt_validation: Literal[True] = True
    apparatus_incident_stops_before_next_identity: Literal[True] = True


class Gate2ExecutionAuthority(AuthorityModel):
    schema_version: Literal["u8b-gate2-successor-execution-authority/v1"] = (
        "u8b-gate2-successor-execution-authority/v1"
    )
    doc_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    module_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    runtime_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    implementation: RuntimeDependencyContract
    parent_authority_commit_sha: Literal[PARENT_AUTHORITY_COMMIT] = PARENT_AUTHORITY_COMMIT
    parent_authority: ParentExecutionAuthority
    successor_freeze_commit_sha: Literal[SUCCESSOR_FREEZE_COMMIT] = SUCCESSOR_FREEZE_COMMIT
    successor_authority: SuccessorAuthority
    successor_freeze: SuccessorFreeze
    gate1: Gate1Evidence
    schedule: tuple[Gate2ScheduleItem, ...]
    schedule_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    policies: tuple[TemplatePolicy, ...]
    tokenizer_binding: Gate2TokenizerBinding
    runtime_distributions: tuple[RuntimeDistribution, ...]
    pairwise_coverage_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    tool_snapshot_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    hard_cap_usd: Literal["59.60000000"] = "59.60000000"
    cumulative_hard_cap_usd: Literal[CUMULATIVE_HARD_CAP_USD] = CUMULATIVE_HARD_CAP_USD
    parent_retained_liability_usd: Literal[PARENT_RETAINED_LIABILITY_USD] = (
        PARENT_RETAINED_LIABILITY_USD
    )
    teacher_episode_cap_usd: Literal["0.40000000"] = "0.40000000"
    retry_contract: SuccessorRetryContract
    user_authorization_utterance: Literal[AUTHORIZATION_UTTERANCE] = AUTHORIZATION_UTTERANCE
    user_authorization_scope: Literal[AUTHORIZATION_SCOPE] = AUTHORIZATION_SCOPE
    training_authorized: Literal[False] = False
    round6_authorized: Literal[False] = False
    u8c_authorized: Literal[False] = False
    provider_calls_before_authority_commit: Literal[0] = 0
    status: Literal["AUTHORIZED/NO_SUCCESSOR_PROVIDER_CALLS"] = (
        "AUTHORIZED/NO_SUCCESSOR_PROVIDER_CALLS"
    )
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> Gate2ExecutionAuthority:
        if (
            len(self.schedule) != 162
            or self.schedule_sha256 != sha256_digest(self.schedule)
            or self.schedule[0].candidate_id != REPLACEMENT_ID
            or self.gate1 != self.parent_authority.gate1
            or self.policies != self.parent_authority.policies
            or self.tokenizer_binding != self.parent_authority.tokenizer_binding
            or self.pairwise_coverage_sha256 != self.parent_authority.pairwise_coverage_sha256
            or self.tool_snapshot_sha256 != self.parent_authority.tool_snapshot_sha256
        ):
            raise ValueError("successor execution inheritance differs")
        expected = sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
        if self.record_sha256 != expected:
            raise ValueError("successor execution authority digest differs")
        return self


def _implementation_commit(repo: Path) -> str:
    commit = _commit(
        repo, _git(repo, "log", "-1", "--format=%H", "--", *IMPLEMENTATION_PATHS).decode().strip()
    )
    for path in IMPLEMENTATION_PATHS:
        _at_commit(repo, commit, path)
    _ancestor(repo, SUCCESSOR_FREEZE_COMMIT, commit)
    return commit


def build_execution_authority(repo: Path) -> Gate2ExecutionAuthority:
    repo = repo.resolve()
    successor, freeze = _load_successor_chain(repo)
    candidates = load_frozen_candidates(repo)
    schedule = build_execution_schedule(candidates)
    parent = validate_canonical_bytes(
        _at_commit(repo, PARENT_AUTHORITY_COMMIT, PARENT_AUTHORITY_PATH),
        ParentExecutionAuthority,
    )
    commit = _implementation_commit(repo)
    values = {
        "doc_sha256": sha256_bytes((repo / DOC_PATH).read_bytes()),
        "module_sha256": sha256_bytes((repo / MODULE_PATH).read_bytes()),
        "runtime_sha256": sha256_bytes((repo / RUNTIME_PATH).read_bytes()),
        "implementation": build_runtime_dependency_contract(repo, commit),
        "parent_authority": parent,
        "successor_authority": successor,
        "successor_freeze": freeze,
        "gate1": parent.gate1,
        "schedule": schedule,
        "schedule_sha256": sha256_digest(schedule),
        "policies": parent.policies,
        "tokenizer_binding": parent.tokenizer_binding,
        "runtime_distributions": _runtime_distributions(),
        "pairwise_coverage_sha256": parent.pairwise_coverage_sha256,
        "tool_snapshot_sha256": parent.tool_snapshot_sha256,
        "retry_contract": SuccessorRetryContract(),
    }
    draft = Gate2ExecutionAuthority.model_construct(**values, record_sha256="0" * 64)
    payload = draft.model_dump(mode="python", exclude={"record_sha256"})
    return Gate2ExecutionAuthority(**payload, record_sha256=sha256_digest(payload))


def write_execution_authority(repo: Path) -> Gate2ExecutionAuthority:
    from .u8b_gate2_execution import TEACHER_EPISODE_CAP_USD
    from .u8b_gate2_feasibility import require_teacher_budget_feasibility

    repo = repo.resolve()
    require_teacher_budget_feasibility(repo, TEACHER_EPISODE_CAP_USD)
    authority = build_execution_authority(repo)
    payload = canonical_json_bytes(authority)
    destination = repo / AUTHORITY_PATH
    if destination.exists() and destination.read_bytes() != payload:
        raise ValueError("refusing to replace divergent successor execution authority")
    atomic_write(destination, payload)
    return authority


def _authority_commit(repo: Path, authority: Gate2ExecutionAuthority) -> str:
    commit = _commit(
        repo, _git(repo, "log", "-1", "--format=%H", "--", AUTHORITY_PATH).decode().strip()
    )
    if (
        validate_canonical_bytes(_at_commit(repo, commit, AUTHORITY_PATH), Gate2ExecutionAuthority)
        != authority
    ):
        raise ValueError("committed successor execution authority differs")
    _ancestor(repo, authority.implementation.implementation_commit_sha, commit)
    return commit


def load_execution_authority(repo: Path) -> tuple[Gate2ExecutionAuthority, str]:
    repo = repo.resolve()
    authority = validate_canonical_bytes(
        (repo / AUTHORITY_PATH).read_bytes(), Gate2ExecutionAuthority
    )
    if authority != build_execution_authority(repo):
        raise ValueError("stored successor execution authority does not rebuild")
    return authority, _authority_commit(repo, authority)


class Gate2ProviderGuard:
    def __init__(self, repo: Path) -> None:
        self.repo = repo.resolve()
        self.authority, self.authority_commit_sha = load_execution_authority(self.repo)

    def revalidate_before_provider(self, *, local_only: bool = False) -> None:
        authority = validate_canonical_bytes(
            _at_commit(self.repo, self.authority_commit_sha, AUTHORITY_PATH),
            Gate2ExecutionAuthority,
        )
        if authority != self.authority or _commit(self.repo, "HEAD") != self.authority_commit_sha:
            raise RuntimeError("successor execution authority moved")
        authenticate_runtime_dependency_contract(self.repo, authority.implementation)
        if _runtime_distributions() != authority.runtime_distributions:
            raise RuntimeError("successor provider runtime moved")
        if build_tokenizer_binding() != authority.tokenizer_binding:
            raise RuntimeError("successor tokenizer binding moved")
        if local_only:
            return
        status = _git(self.repo, "status", "--porcelain", "--untracked-files=no").strip()
        if status:
            raise RuntimeError("successor paid execution requires a clean tracked worktree")
        _assert_no_untracked_runtime_code(self.repo)


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write-authority", action="store_true", required=True)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    args = parser.parse_args(argv)
    print(canonical_json_bytes(write_execution_authority(args.repo)).decode())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
