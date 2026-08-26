"""Append-only proposals, grants, and the Gate 2 V2 provider preflight guard."""

from __future__ import annotations

import re
import subprocess
from collections.abc import Callable, Sequence
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Literal

from pydantic import field_validator, model_validator

from lab.qualification.canonical import (
    canonical_json_bytes,
    sha256_bytes,
    sha256_digest,
    validate_canonical_bytes,
)
from lab.qualification.experiment_spec import (
    RuntimeDependencyContract,
    authenticate_runtime_dependency_contract,
    build_runtime_dependency_contract,
)
from lab.qualification.models import AuthorityModel
from lab.qualification.store import atomic_write
from lab.qualification.u8b_candidate_readiness_v2 import (
    RuntimeDistribution,
    _runtime_distribution,
)
from lab.qualification.u8b_gate2_v2_protocol import build_gate2_v2_protocol
from lab.qualification.u8b_gate2_v2_selection import (
    build_gate2_v2_identity_freeze,
    build_gate2_v2_selection,
)

SUPERSEDED_PRIMARY_PROPOSAL_PATH = Path(
    "lab/qualification/specs/u8b_gate2_v2_primary_execution_proposal.json"
)
SUPERSEDED_PRIMARY_PROPOSAL_RECORD_SHA256 = (
    "d787ca8c49c07b6da0b0bfab49137e9e3a66b357f70d38d00ec56e320119a93c"
)
PRIMARY_PROPOSAL_PATH = Path(
    "lab/qualification/specs/u8b_gate2_v2_primary_execution_proposal_v2.json"
)
PRIMARY_GRANT_PATH = Path("lab/qualification/specs/u8b_gate2_v2_primary_execution_grant_v2.json")
RESERVE_PROPOSAL_PATH = Path("lab/qualification/specs/u8b_gate2_v2_reserve_execution_proposal.json")
RESERVE_GRANT_PATH = Path("lab/qualification/specs/u8b_gate2_v2_reserve_execution_grant.json")
PROTOCOL_PATH = Path("lab/qualification/specs/u8b_gate2_v2_protocol.json")
PRIMARY_FREEZE_RECORD_PATH = Path(
    "lab/qualification/specs/u8b_gate2_v2_primary_identity_freeze.json"
)
PRIMARY_FREEZE_ARCHIVE_PATH = Path(
    "lab/qualification/portable/u8b_gate2_v2_primary_identity_freeze.zip"
)
PRIMARY_PROPOSAL_NARRATIVE_PATH = Path(
    "docs/plans/2026-07-20-u8b-gate2-v2-primary-execution-proposal-v2.md"
)

PRIMARY_EXPERIMENT_DEBIT_CAP = "104.83087360"
TRANSMISSION_CATEGORIES = (
    "frozen_prompt",
    "frozen_legislative_context",
    "tool_observations",
    "model_interactions",
    "model_outputs",
    "provider_usage_receipts",
)
_DISTRIBUTION_NAMES = (
    "claude-agent-sdk",
    "tinker",
    "tinker-cookbook",
    "tokenizers",
    "transformers",
)
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
_ZERO_SHA256 = "0" * 64


def _hash(value: str) -> str:
    if not _SHA256_RE.fullmatch(value):
        raise ValueError("identity must be a full lowercase SHA-256")
    return value


def _money(value: str, *, positive: bool = False) -> Decimal:
    try:
        amount = Decimal(value)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("money field is invalid") from exc
    if not amount.is_finite() or amount < 0 or (positive and amount == 0):
        raise ValueError("money field is outside its permitted range")
    return amount


def _record_digest(model: AuthorityModel) -> str:
    return sha256_digest(model.model_dump(mode="json", exclude={"record_sha256"}))


def _distribution_names(values: Sequence[RuntimeDistribution]) -> tuple[str, ...]:
    return tuple(item.name for item in values)


class PrimaryExecutionProposal(AuthorityModel):
    schema_version: Literal["u8b-gate2-v2-primary-execution-proposal/v1"] = (
        "u8b-gate2-v2-primary-execution-proposal/v1"
    )
    proposal_kind: Literal["primary"] = "primary"
    protocol_record_sha256: str
    primary_positions: Literal[162] = 162
    primary_schedule_sha256: str
    dormant_reserve_order_sha256: str
    family_episode_budgets_usd: dict[str, str] = {
        "covoting": "0.69",
        "pairwise": "0.80",
    }
    tinker_context_limit: Literal[65536] = 65_536
    tinker_maximum_sampled_tokens: Literal[2048] = 2_048
    tinker_maximum_prefill_tokens: Literal[63488] = 63_488
    tinker_maximum_turns: Literal[20] = 20
    tinker_primary_positions: Literal[34] = 34
    tinker_prefill_usd_per_million_tokens: Literal["0.22000000"] = "0.22000000"
    tinker_sample_usd_per_million_tokens: Literal["0.67000000"] = "0.67000000"
    tinker_primary_maximum_usd: Literal["10.43087360"] = "10.43087360"
    primary_teacher_reservation_usd: Literal["93.60000000"] = "93.60000000"
    retained_liability_usd: Literal["0.80000000"] = "0.80000000"
    experiment_debit_cap_usd: Literal[PRIMARY_EXPERIMENT_DEBIT_CAP] = PRIMARY_EXPERIMENT_DEBIT_CAP
    implementation: RuntimeDependencyContract
    runtime_distributions: tuple[RuntimeDistribution, ...]
    transmission_categories: tuple[str, ...] = TRANSMISSION_CATEGORIES
    external_episode_retries: Literal[0] = 0
    provider_calls: Literal[0] = 0
    execution_authorized: Literal[False] = False
    grant_present: Literal[False] = False
    training_authorized: Literal[False] = False
    round6_authorized: Literal[False] = False
    u8c_authorized: Literal[False] = False
    record_sha256: str

    @field_validator(
        "protocol_record_sha256",
        "primary_schedule_sha256",
        "dormant_reserve_order_sha256",
        "record_sha256",
    )
    @classmethod
    def _hashes(cls, value: str) -> str:
        return _hash(value)

    @model_validator(mode="after")
    def _exact(self) -> PrimaryExecutionProposal:
        if self.family_episode_budgets_usd != {"covoting": "0.69", "pairwise": "0.80"}:
            raise ValueError("primary family budgets differ")
        if self.transmission_categories != TRANSMISSION_CATEGORIES:
            raise ValueError("primary transmission scope differs")
        if _distribution_names(self.runtime_distributions) != _DISTRIBUTION_NAMES:
            raise ValueError("primary runtime distribution population differs")
        if self.record_sha256 != _record_digest(self):
            raise ValueError("primary execution proposal digest differs")
        return self


class ReserveExecutionProposal(AuthorityModel):
    schema_version: Literal["u8b-gate2-v2-reserve-execution-proposal/v1"] = (
        "u8b-gate2-v2-reserve-execution-proposal/v1"
    )
    proposal_kind: Literal["reserve"] = "reserve"
    claim: Literal["corpus_only"] = "corpus_only"
    protocol_record_sha256: str
    primary_closure_sha256: str
    primary_schedule_sha256: str
    reserve_order_sha256: str
    reserve_prefix_candidate_ids: tuple[str, ...]
    already_consumed_debit_usd: str
    incremental_debit_cap_usd: str
    experiment_debit_cap_usd: str
    implementation: RuntimeDependencyContract
    runtime_distributions: tuple[RuntimeDistribution, ...]
    transmission_categories: tuple[str, ...] = TRANSMISSION_CATEGORIES
    external_episode_retries: Literal[0] = 0
    provider_calls: Literal[0] = 0
    execution_authorized: Literal[False] = False
    grant_present: Literal[False] = False
    training_authorized: Literal[False] = False
    round6_authorized: Literal[False] = False
    u8c_authorized: Literal[False] = False
    record_sha256: str

    @field_validator(
        "protocol_record_sha256",
        "primary_closure_sha256",
        "primary_schedule_sha256",
        "reserve_order_sha256",
        "record_sha256",
    )
    @classmethod
    def _hashes(cls, value: str) -> str:
        return _hash(value)

    @field_validator("reserve_prefix_candidate_ids")
    @classmethod
    def _candidate_hashes(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if not value or len(value) != len(set(value)):
            raise ValueError("reserve prefix must be nonempty and unique")
        return tuple(_hash(item) for item in value)

    @model_validator(mode="after")
    def _exact(self) -> ReserveExecutionProposal:
        already = _money(self.already_consumed_debit_usd)
        incremental = _money(self.incremental_debit_cap_usd, positive=True)
        if _money(self.experiment_debit_cap_usd) != already + incremental:
            raise ValueError("reserve cumulative cap differs")
        if self.transmission_categories != TRANSMISSION_CATEGORIES:
            raise ValueError("reserve transmission scope differs")
        if _distribution_names(self.runtime_distributions) != _DISTRIBUTION_NAMES:
            raise ValueError("reserve runtime distribution population differs")
        if self.record_sha256 != _record_digest(self):
            raise ValueError("reserve execution proposal digest differs")
        return self


ExecutionProposal = PrimaryExecutionProposal | ReserveExecutionProposal


class ExecutionGrant(AuthorityModel):
    schema_version: Literal["u8b-gate2-v2-execution-grant/v1"] = "u8b-gate2-v2-execution-grant/v1"
    proposal_kind: Literal["primary", "reserve"]
    proposal_record_sha256: str
    schedule_sha256: str
    transmission_categories: tuple[str, ...]
    experiment_debit_cap_usd: str
    decision: Literal["approved"] = "approved"
    one_shot: Literal[True] = True
    training_authorized: Literal[False] = False
    round6_authorized: Literal[False] = False
    u8c_authorized: Literal[False] = False
    record_sha256: str

    @field_validator("proposal_record_sha256", "schedule_sha256", "record_sha256")
    @classmethod
    def _hashes(cls, value: str) -> str:
        return _hash(value)

    @model_validator(mode="after")
    def _exact(self) -> ExecutionGrant:
        _money(self.experiment_debit_cap_usd, positive=True)
        if self.transmission_categories != TRANSMISSION_CATEGORIES:
            raise ValueError("grant transmission scope differs")
        if self.record_sha256 != _record_digest(self):
            raise ValueError("execution grant digest differs")
        return self


def _finalize[T](model_type: type[T], values: dict[str, Any]) -> T:
    draft = model_type.model_construct(**values, record_sha256=_ZERO_SHA256)  # type: ignore[attr-defined]
    return model_type(**values, record_sha256=_record_digest(draft))  # type: ignore[call-arg,return-value]


def create_primary_execution_proposal(
    *,
    protocol_record_sha256: str,
    primary_schedule_sha256: str,
    reserve_order_sha256: str,
    implementation: RuntimeDependencyContract,
    runtime_distributions: Sequence[RuntimeDistribution],
) -> PrimaryExecutionProposal:
    return _finalize(
        PrimaryExecutionProposal,
        {
            "protocol_record_sha256": protocol_record_sha256,
            "primary_schedule_sha256": primary_schedule_sha256,
            "dormant_reserve_order_sha256": reserve_order_sha256,
            "implementation": implementation,
            "runtime_distributions": tuple(runtime_distributions),
        },
    )


def create_reserve_execution_proposal(
    *,
    protocol_record_sha256: str,
    primary_closure_sha256: str,
    primary_schedule_sha256: str,
    reserve_order_sha256: str,
    frozen_reserve_candidate_ids: Sequence[str],
    reserve_prefix_candidate_ids: Sequence[str],
    already_consumed_debit_usd: str,
    incremental_debit_cap_usd: str,
    implementation: RuntimeDependencyContract,
    runtime_distributions: Sequence[RuntimeDistribution],
) -> ReserveExecutionProposal:
    prefix = tuple(reserve_prefix_candidate_ids)
    if tuple(frozen_reserve_candidate_ids[: len(prefix)]) != prefix:
        raise ValueError("reserve identities must be an exact frozen-order prefix")
    cumulative = _money(already_consumed_debit_usd) + _money(
        incremental_debit_cap_usd, positive=True
    )
    return _finalize(
        ReserveExecutionProposal,
        {
            "protocol_record_sha256": protocol_record_sha256,
            "primary_closure_sha256": primary_closure_sha256,
            "primary_schedule_sha256": primary_schedule_sha256,
            "reserve_order_sha256": reserve_order_sha256,
            "reserve_prefix_candidate_ids": prefix,
            "already_consumed_debit_usd": already_consumed_debit_usd,
            "incremental_debit_cap_usd": incremental_debit_cap_usd,
            "experiment_debit_cap_usd": format(cumulative, "f"),
            "implementation": implementation,
            "runtime_distributions": tuple(runtime_distributions),
        },
    )


def build_execution_grant(proposal: ExecutionProposal) -> ExecutionGrant:
    schedule = (
        proposal.primary_schedule_sha256
        if proposal.proposal_kind == "primary"
        else proposal.reserve_order_sha256
    )
    return _finalize(
        ExecutionGrant,
        {
            "proposal_kind": proposal.proposal_kind,
            "proposal_record_sha256": proposal.record_sha256,
            "schedule_sha256": schedule,
            "transmission_categories": proposal.transmission_categories,
            "experiment_debit_cap_usd": proposal.experiment_debit_cap_usd,
        },
    )


def verify_grant_matches_proposal(proposal: ExecutionProposal, grant: ExecutionGrant) -> None:
    expected = build_execution_grant(proposal)
    if grant != expected:
        raise ValueError("execution grant differs from the exact proposal")


def _current_distributions() -> tuple[RuntimeDistribution, ...]:
    return tuple(_runtime_distribution(name) for name in _DISTRIBUTION_NAMES)


def build_primary_execution_proposal(
    repo: Path, *, implementation_commit_sha: str
) -> PrimaryExecutionProposal:
    repo = repo.resolve()
    protocol = build_gate2_v2_protocol(repo)
    selection = build_gate2_v2_selection(repo)
    implementation = build_runtime_dependency_contract(repo, implementation_commit_sha)
    return create_primary_execution_proposal(
        protocol_record_sha256=protocol.record_sha256,
        primary_schedule_sha256=selection.primary_sha256,
        reserve_order_sha256=selection.reserve_sha256,
        implementation=implementation,
        runtime_distributions=_current_distributions(),
    )


def _write_append_only(path: Path, payload: bytes) -> None:
    if path.exists():
        if path.read_bytes() != payload:
            raise ValueError(f"refusing to replace divergent append-only artifact: {path}")
        return
    atomic_write(path, payload)


def _proposal_narrative(proposal: PrimaryExecutionProposal) -> bytes:
    categories = "\n".join(f"- `{item}`" for item in proposal.transmission_categories)
    return (
        "# U8B Gate 2 V2 primary execution proposal\n\n"
        "Status: **PROPOSED / NOT AUTHORIZED / ZERO PROVIDER CALLS**\n\n"
        f"Implementation commit: `{proposal.implementation.implementation_commit_sha}`\n\n"
        f"Proposal record: `{proposal.record_sha256}`\n\n"
        "This revision supersedes the earlier ungranted proposal record "
        f"`{SUPERSEDED_PRIMARY_PROPOSAL_RECORD_SHA256}`. The earlier proposal remains "
        "immutable and does not authorize execution.\n\n"
        "This append-only proposal requests a later, separate one-shot grant for the frozen "
        "162-position primary schedule. It does not authorize execution, training, Round 6, "
        "or U8C. The deterministic reserve order remains dormant.\n\n"
        "## Bound limits\n\n"
        "- Covoting teacher episode budget: `$0.69`\n"
        "- Pairwise teacher episode budget: `$0.80`\n"
        "- Teacher reservation total: `$93.60000000`\n"
        "- Tinker maximum prefill: `63,488` tokens\n"
        "- Tinker primary maximum: `$10.43087360`\n"
        "- Retained historical liability: `$0.80000000`\n"
        f"- Conservative experiment-debit cap: `${proposal.experiment_debit_cap_usd}`\n"
        "- External episode retries: `0`\n\n"
        "## Proposed transmission categories\n\n"
        f"{categories}\n\n"
        "An execution grant is intentionally absent. Provider credentials are not part of "
        "this proposal or its portable archive.\n"
    ).encode()


def materialize_primary_execution_proposal(
    repo: Path, *, implementation_commit_sha: str
) -> PrimaryExecutionProposal:
    """Publish deterministic proposal artifacts without creating a grant or provider."""

    repo = repo.resolve()
    if _commit(repo, "HEAD") != implementation_commit_sha:
        raise ValueError("proposal materialization requires the exact implementation HEAD")
    status = _git(repo, "status", "--porcelain", "--untracked-files=no").strip()
    if status:
        raise ValueError("proposal materialization requires a clean tracked worktree")
    protocol = build_gate2_v2_protocol(repo)
    freeze = build_gate2_v2_identity_freeze(repo)
    proposal = build_primary_execution_proposal(
        repo, implementation_commit_sha=implementation_commit_sha
    )
    outputs = {
        PROTOCOL_PATH: canonical_json_bytes(protocol),
        PRIMARY_FREEZE_RECORD_PATH: canonical_json_bytes(freeze.record),
        PRIMARY_PROPOSAL_PATH: canonical_json_bytes(proposal),
        PRIMARY_FREEZE_ARCHIVE_PATH: freeze.archive_payload,
        PRIMARY_PROPOSAL_NARRATIVE_PATH: _proposal_narrative(proposal),
    }
    for relative, payload in outputs.items():
        _write_append_only(repo / relative, payload)
    return proposal


def _git(repo: Path, *args: str) -> bytes:
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True)
    if result.returncode:
        raise ValueError(result.stderr.decode(errors="replace").strip())
    return result.stdout


def _commit(repo: Path, ref: str) -> str:
    commit = _git(repo, "rev-parse", f"{ref}^{{commit}}").decode().strip()
    if not _COMMIT_RE.fullmatch(commit):
        raise ValueError("invalid commit identity")
    return commit


def _strict_ancestor(repo: Path, earlier: str, later: str) -> None:
    result = subprocess.run(
        ["git", "-C", str(repo), "merge-base", "--is-ancestor", earlier, later],
        capture_output=True,
    )
    if result.returncode or earlier == later:
        raise ValueError("required proposal/grant commit ordering is absent")


def _path_commit(repo: Path, path: Path) -> str:
    ref = _git(repo, "log", "-1", "--format=%H", "--", path.as_posix()).decode().strip()
    return _commit(repo, ref)


def _at_commit(repo: Path, commit: str, path: Path) -> bytes:
    payload = _git(repo, "show", f"{commit}:{path.as_posix()}")
    if (repo / path).read_bytes() != payload:
        raise ValueError(f"{path.as_posix()} differs from committed bytes")
    return payload


def _assert_worktree_runtime(repo: Path, contract: RuntimeDependencyContract) -> None:
    for pin in contract.dependencies:
        path = repo / pin.path
        if not path.is_file():
            raise RuntimeError(f"runtime dependency is absent: {pin.path}")
        payload = path.read_bytes()
        if len(payload) != pin.size_bytes or sha256_bytes(payload) != pin.sha256:
            raise RuntimeError(f"runtime dependency moved: {pin.path}")


class Gate2V2ProviderGuard:
    """Revalidates every permission-bearing input before constructing a provider."""

    def __init__(
        self,
        proposal: Any,
        grant: Any | None,
        *,
        preflight: Callable[[], None],
        price_recertifier: Callable[[], Any] | None = None,
    ) -> None:
        self.proposal = proposal
        self.grant = grant
        self._preflight = preflight
        self._price_recertifier = price_recertifier
        self._price_recertified = False

    @classmethod
    def for_testing(
        cls,
        proposal: Any,
        grant: Any | None,
        *,
        preflight: Callable[[], None],
        price_recertifier: Callable[[], Any] | None = None,
    ) -> Gate2V2ProviderGuard:
        if price_recertifier is None and hasattr(proposal, "price_certification"):

            def frozen_test_price() -> Any:
                return proposal.price_certification

            price_recertifier = frozen_test_price
        return cls(
            proposal,
            grant,
            preflight=preflight,
            price_recertifier=price_recertifier,
        )

    @classmethod
    def from_repo(
        cls,
        repo: Path,
        *,
        proposal_path: Path | None = None,
        grant_path: Path | None = None,
    ) -> Gate2V2ProviderGuard:
        repo = repo.resolve()
        if proposal_path is None or grant_path is None:
            from lab.qualification.u8b_gate2_v4_execution import (
                PRIMARY_GRANT_V4_PATH,
                PRIMARY_PROPOSAL_V4_PATH,
            )

            proposal_path = proposal_path or PRIMARY_PROPOSAL_V4_PATH
            grant_path = grant_path or PRIMARY_GRANT_V4_PATH
        from lab.qualification.u8b_gate2_v3_execution import (
            PRIMARY_PROPOSAL_V3_PATH,
            ExecutionGrantV3,
            PrimaryExecutionProposalV3,
        )
        from lab.qualification.u8b_gate2_v4_execution import (
            PRIMARY_PROPOSAL_V4_PATH,
            ExecutionGrantV4,
            PrimaryExecutionProposalV4,
        )
        from lab.qualification.u8b_gate2_v5_execution import (
            PRIMARY_PROPOSAL_V5_PATH,
            ExecutionGrantV5,
            PrimaryExecutionProposalV5,
        )
        from lab.qualification.u8b_gate2_v6_execution import (
            PRIMARY_PROPOSAL_V6_PATH,
            ExecutionGrantV6,
            PrimaryExecutionProposalV6,
        )

        if proposal_path == PRIMARY_PROPOSAL_V6_PATH:
            proposal = validate_canonical_bytes(
                (repo / proposal_path).read_bytes(), PrimaryExecutionProposalV6
            )
            grant = validate_canonical_bytes((repo / grant_path).read_bytes(), ExecutionGrantV6)
            proposal_type = PrimaryExecutionProposalV6
            grant_type = ExecutionGrantV6
        elif proposal_path == PRIMARY_PROPOSAL_V5_PATH:
            proposal = validate_canonical_bytes(
                (repo / proposal_path).read_bytes(), PrimaryExecutionProposalV5
            )
            grant = validate_canonical_bytes((repo / grant_path).read_bytes(), ExecutionGrantV5)
            proposal_type = PrimaryExecutionProposalV5
            grant_type = ExecutionGrantV5
        elif proposal_path == PRIMARY_PROPOSAL_V4_PATH:
            proposal = validate_canonical_bytes(
                (repo / proposal_path).read_bytes(), PrimaryExecutionProposalV4
            )
            grant = validate_canonical_bytes((repo / grant_path).read_bytes(), ExecutionGrantV4)
            proposal_type = PrimaryExecutionProposalV4
            grant_type = ExecutionGrantV4
        elif proposal_path == PRIMARY_PROPOSAL_V3_PATH:
            proposal = validate_canonical_bytes(
                (repo / proposal_path).read_bytes(), PrimaryExecutionProposalV3
            )
            grant = validate_canonical_bytes((repo / grant_path).read_bytes(), ExecutionGrantV3)
            proposal_type = PrimaryExecutionProposalV3
            grant_type = ExecutionGrantV3
        else:
            proposal_type: type[PrimaryExecutionProposal] | type[ReserveExecutionProposal]
            proposal_type = (
                PrimaryExecutionProposal
                if proposal_path == PRIMARY_PROPOSAL_PATH
                else ReserveExecutionProposal
            )
            proposal = validate_canonical_bytes((repo / proposal_path).read_bytes(), proposal_type)
            grant = validate_canonical_bytes((repo / grant_path).read_bytes(), ExecutionGrant)
            grant_type = ExecutionGrant

        def preflight() -> None:
            proposal_commit = _path_commit(repo, proposal_path)
            grant_commit = _path_commit(repo, grant_path)
            committed_proposal = validate_canonical_bytes(
                _at_commit(repo, proposal_commit, proposal_path), proposal_type
            )
            committed_grant = validate_canonical_bytes(
                _at_commit(repo, grant_commit, grant_path), grant_type
            )
            if committed_proposal != proposal or committed_grant != grant:
                raise RuntimeError("committed proposal or grant moved")
            _strict_ancestor(
                repo, proposal.implementation.implementation_commit_sha, proposal_commit
            )
            _strict_ancestor(repo, proposal_commit, grant_commit)
            head = _commit(repo, "HEAD")
            result = subprocess.run(
                ["git", "-C", str(repo), "merge-base", "--is-ancestor", grant_commit, head],
                capture_output=True,
            )
            if result.returncode:
                raise RuntimeError("execution grant is not in current commit ancestry")
            authenticate_runtime_dependency_contract(repo, proposal.implementation)
            _assert_worktree_runtime(repo, proposal.implementation)
            if _current_distributions() != proposal.runtime_distributions:
                raise RuntimeError("provider runtime distributions moved")
            if isinstance(proposal, (PrimaryExecutionProposalV3, PrimaryExecutionProposalV4)):
                from lab.qualification.u8b_gate2_v3_protocol import build_gate2_v3_protocol

                protocol = build_gate2_v3_protocol(repo)
            else:
                protocol = build_gate2_v2_protocol(repo)
            selection = build_gate2_v2_selection(repo)
            if (
                protocol.record_sha256 != proposal.protocol_record_sha256
                or selection.primary_sha256 != proposal.primary_schedule_sha256
            ):
                raise RuntimeError("protocol or primary schedule moved")
            if proposal.proposal_kind == "primary":
                if selection.reserve_sha256 != proposal.dormant_reserve_order_sha256:
                    raise RuntimeError("dormant reserve order moved")
            elif selection.reserve_sha256 != proposal.reserve_order_sha256:
                raise RuntimeError("reserve order moved")
            status = _git(repo, "status", "--porcelain", "--untracked-files=no").strip()
            if status:
                raise RuntimeError("paid execution requires a clean tracked worktree")
            from lab.qualification.u8b_gate2_execution import (
                _assert_no_untracked_runtime_code,
            )

            _assert_no_untracked_runtime_code(repo)

        price_recertifier = None
        if isinstance(proposal, (PrimaryExecutionProposalV3, PrimaryExecutionProposalV4)):
            from lab.qualification.u8b_gate2_v3_protocol import (
                fetch_current_tinker_price_certification,
            )

            price_recertifier = fetch_current_tinker_price_certification
        return cls(  # type: ignore[arg-type]
            proposal,
            grant,
            preflight=preflight,
            price_recertifier=price_recertifier,
        )

    def revalidate_before_provider(self, *, local_only: bool = False) -> None:
        del local_only  # V2 never weakens the guard for local construction.
        if self.grant is None:
            raise RuntimeError("Gate 2 V2 provider access requires an execution grant")
        from lab.qualification.u8b_gate2_v3_execution import (
            ExecutionGrantV3,
            PrimaryExecutionProposalV3,
            verify_grant_v3,
        )
        from lab.qualification.u8b_gate2_v4_execution import (
            ExecutionGrantV4,
            PrimaryExecutionProposalV4,
            verify_grant_v4,
        )
        from lab.qualification.u8b_gate2_v5_execution import (
            ExecutionGrantV5,
            PrimaryExecutionProposalV5,
            verify_grant_v5,
        )
        from lab.qualification.u8b_gate2_v6_execution import (
            ExecutionGrantV6,
            PrimaryExecutionProposalV6,
            verify_grant_v6,
        )

        if isinstance(self.proposal, PrimaryExecutionProposalV6):
            if not isinstance(self.grant, ExecutionGrantV6):
                raise RuntimeError("Gate 2 V6 provider access requires a V6 execution grant")
            verify_grant_v6(self.proposal, self.grant)
            recertified_now = not self._price_recertified
            if recertified_now:
                if self._price_recertifier is None:
                    raise RuntimeError("Gate 2 V6 requires live Tinker price recertification")
                if self._price_recertifier() != self.proposal.price_certification:
                    raise RuntimeError("live Tinker pricing differs from Proposal V6")
        elif isinstance(self.proposal, PrimaryExecutionProposalV5):
            if not isinstance(self.grant, ExecutionGrantV5):
                raise RuntimeError("Gate 2 V5 provider access requires a V5 execution grant")
            verify_grant_v5(self.proposal, self.grant)
            recertified_now = not self._price_recertified
            if recertified_now:
                if self._price_recertifier is None:
                    raise RuntimeError("Gate 2 V5 requires live Tinker price recertification")
                if self._price_recertifier() != self.proposal.price_certification:
                    raise RuntimeError("live Tinker pricing differs from Proposal V5")
        elif isinstance(self.proposal, PrimaryExecutionProposalV4):
            if not isinstance(self.grant, ExecutionGrantV4):
                raise RuntimeError("Gate 2 V4 provider access requires a V4 execution grant")
            verify_grant_v4(self.proposal, self.grant)
            recertified_now = not self._price_recertified
            if recertified_now:
                if self._price_recertifier is None:
                    raise RuntimeError("Gate 2 V4 requires live Tinker price recertification")
                if self._price_recertifier() != self.proposal.price_certification:
                    raise RuntimeError("live Tinker pricing differs from Proposal V4")
        elif isinstance(self.proposal, PrimaryExecutionProposalV3):
            if not isinstance(self.grant, ExecutionGrantV3) or isinstance(
                self.grant, ExecutionGrantV4
            ):
                raise RuntimeError("Gate 2 V3 provider access requires a V3 execution grant")
            verify_grant_v3(self.proposal, self.grant)
            recertified_now = not self._price_recertified
            if recertified_now:
                if self._price_recertifier is None:
                    raise RuntimeError("Gate 2 V3 requires live Tinker price recertification")
                if self._price_recertifier() != self.proposal.price_certification:
                    raise RuntimeError("live Tinker pricing differs from Proposal V3")
        else:
            recertified_now = False
            verify_grant_matches_proposal(self.proposal, self.grant)
        self._preflight()
        if recertified_now:
            self._price_recertified = True

    def construct_provider[T](self, factory: Callable[[], T]) -> T:
        self.revalidate_before_provider()
        return factory()


__all__ = [
    "ExecutionGrant",
    "Gate2V2ProviderGuard",
    "PRIMARY_EXPERIMENT_DEBIT_CAP",
    "PRIMARY_FREEZE_ARCHIVE_PATH",
    "PRIMARY_FREEZE_RECORD_PATH",
    "PRIMARY_GRANT_PATH",
    "PRIMARY_PROPOSAL_PATH",
    "PRIMARY_PROPOSAL_NARRATIVE_PATH",
    "PROTOCOL_PATH",
    "PrimaryExecutionProposal",
    "RESERVE_GRANT_PATH",
    "RESERVE_PROPOSAL_PATH",
    "ReserveExecutionProposal",
    "SUPERSEDED_PRIMARY_PROPOSAL_PATH",
    "SUPERSEDED_PRIMARY_PROPOSAL_RECORD_SHA256",
    "TRANSMISSION_CATEGORIES",
    "build_execution_grant",
    "build_primary_execution_proposal",
    "create_primary_execution_proposal",
    "create_reserve_execution_proposal",
    "materialize_primary_execution_proposal",
    "verify_grant_matches_proposal",
]


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--implementation-commit", required=True)
    parser.add_argument("--write-primary-proposal", action="store_true", required=True)
    args = parser.parse_args(argv)
    proposal = materialize_primary_execution_proposal(
        args.repo, implementation_commit_sha=args.implementation_commit
    )
    print(canonical_json_bytes(proposal).decode())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
