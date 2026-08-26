"""Append-only Proposal V3 and exact Gate 2 V2 execution permissions."""

from __future__ import annotations

import io
import subprocess
import zipfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, model_validator

from lab.experiments.arm_registry import adapter
from lab.experiments.round5_corpus_run import ADAPTER_ID, TEACHER_MODEL
from lab.qualification.canonical import canonical_json_bytes, sha256_digest
from lab.qualification.experiment_spec import (
    RuntimeDependencyContract,
    build_runtime_dependency_contract,
)
from lab.qualification.models import AuthorityModel
from lab.qualification.store import atomic_write
from lab.qualification.u8b_candidate_readiness_v2 import RuntimeDistribution, _runtime_distribution
from lab.qualification.u8b_gate2_v2_execution import TRANSMISSION_CATEGORIES
from lab.qualification.u8b_gate2_v2_selection import build_gate2_v2_identity_freeze
from lab.qualification.u8b_gate2_v3_protocol import (
    PRICE_SOURCE_URL,
    PRICE_VERIFIED_DATE,
    TinkerPriceCertification,
    build_gate2_v3_protocol,
)

PROTOCOL_V3_PATH = Path("lab/qualification/specs/u8b_gate2_v3_protocol.json")
PRIMARY_PROPOSAL_V3_PATH = Path(
    "lab/qualification/specs/u8b_gate2_v2_primary_execution_proposal_v3.json"
)
PRIMARY_GRANT_V3_PATH = Path("lab/qualification/specs/u8b_gate2_v2_primary_execution_grant_v3.json")
PRIMARY_PROPOSAL_V3_NARRATIVE_PATH = Path(
    "docs/plans/2026-07-20-u8b-gate2-v2-primary-execution-proposal-v3.md"
)
PRIMARY_PROPOSAL_V3_ARCHIVE_PATH = Path(
    "lab/qualification/portable/u8b_gate2_v2_primary_execution_proposal_v3.zip"
)
SUPERSEDED_PROPOSAL_V2_SHA256 = "d10efcad925274651fbbc83cf2aa4f07c5fdb1550023f92f39f5dcb259872521"
_DISTRIBUTIONS = (
    "claude-agent-sdk",
    "tinker",
    "tinker-cookbook",
    "tokenizers",
    "transformers",
)
_ZERO = "0" * 64


class ClaudePermission(AuthorityModel):
    route: Literal["anthropic_claude_agent_sdk"] = "anthropic_claude_agent_sdk"
    provider: Literal["Anthropic"] = "Anthropic"
    backend: Literal["claude-agent-sdk"] = "claude-agent-sdk"
    model: Literal["claude-sonnet-4-6"] = TEACHER_MODEL
    positions: Literal[128] = 128
    stratum_counts: dict[str, int] = {
        "covoting_answerable": 6,
        "covoting_crossbody_empty": 74,
        "pairwise2_answerable": 38,
        "pairwise2_refusal": 10,
    }
    maximum_turns: Literal[20] = 20
    timeout_seconds: Literal[600] = 600
    family_episode_budgets_usd: dict[str, str] = {"covoting": "0.69", "pairwise": "0.80"}
    credential_mode: Literal["claude_subscription_api_key_removed"] = (
        "claude_subscription_api_key_removed"
    )
    credential_resolution_timing: Literal["after_grant_and_preflight"] = "after_grant_and_preflight"
    anthropic_api_key_removed_during_query: Literal[True] = True
    inference_geography: Literal["provider_managed_undisclosed_not_client_configurable"] = (
        "provider_managed_undisclosed_not_client_configurable"
    )
    provider_route_fallback_permitted: Literal[False] = False
    model_fallback_permitted: Literal[False] = False


class TinkerPermission(AuthorityModel):
    route: Literal["tinker_sampling"] = "tinker_sampling"
    provider: Literal["Thinking Machines Tinker"] = "Thinking Machines Tinker"
    base_model: Literal["Qwen/Qwen3.5-4B"] = "Qwen/Qwen3.5-4B"
    adapter_id: Literal["r4sft0-ep2"] = ADAPTER_ID
    adapter_path: Literal[
        "tinker://38b42e5c-9969-54a1-9606-1e341cb5565f:train:0/sampler_weights/r4sft0-ep2"
    ] = "tinker://38b42e5c-9969-54a1-9606-1e341cb5565f:train:0/sampler_weights/r4sft0-ep2"
    adapter_registry_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    renderer: Literal["qwen3_5_disable_thinking"] = "qwen3_5_disable_thinking"
    thinking_mode: Literal["disabled"] = "disabled"
    positions: Literal[34] = 34
    stratum_counts: dict[str, int] = {
        "party_at_vote_control": 20,
        "party_at_vote_switcher": 11,
        "party_at_vote_refusal": 3,
    }
    context_limit: Literal[65536] = 65_536
    maximum_sampled_tokens: Literal[2048] = 2_048
    maximum_turns: Literal[20] = 20
    timeout_seconds: Literal[600] = 600
    temperature: Literal["0.7"] = "0.7"
    top_p: Literal["0.95"] = "0.95"
    seed_policy: Literal["provider_seed_absent_no_seed_search"] = (
        "provider_seed_absent_no_seed_search"
    )
    credential_mode: Literal["TINKER_API_KEY_environment"] = "TINKER_API_KEY_environment"
    credential_resolution_timing: Literal["after_grant_and_preflight"] = "after_grant_and_preflight"
    inference_geography: Literal["provider_managed_undisclosed_not_client_configurable"] = (
        "provider_managed_undisclosed_not_client_configurable"
    )
    provider_route_fallback_permitted: Literal[False] = False
    model_fallback_permitted: Literal[False] = False

    @model_validator(mode="after")
    def _adapter(self) -> TinkerPermission:
        registered = adapter(ADAPTER_ID)
        if (
            registered["base_model"] != self.base_model
            or registered["tinker_path"] != self.adapter_path
            or sha256_digest(registered) != self.adapter_registry_sha256
        ):
            raise ValueError("Tinker adapter identity or provenance differs")
        return self


class ExactProviderPolicy(AuthorityModel):
    primary_positions: Literal[162] = 162
    claude: ClaudePermission
    tinker: TinkerPermission
    external_episode_retries: Literal[0] = 0
    tinker_provider_send_attempts_per_turn: Literal[1] = 1
    identity_replacement_permitted: Literal[False] = False
    provider_route_fallback_permitted: Literal[False] = False
    model_fallback_permitted: Literal[False] = False
    transmission_categories: tuple[str, ...] = TRANSMISSION_CATEGORIES

    @model_validator(mode="after")
    def _counts(self) -> ExactProviderPolicy:
        if self.claude.positions + self.tinker.positions != self.primary_positions:
            raise ValueError("provider routing counts differ from 162")
        if self.claude.stratum_counts != {
            "covoting_answerable": 6,
            "covoting_crossbody_empty": 74,
            "pairwise2_answerable": 38,
            "pairwise2_refusal": 10,
        }:
            raise ValueError("Claude stratum routing differs")
        if self.tinker.stratum_counts != {
            "party_at_vote_control": 20,
            "party_at_vote_switcher": 11,
            "party_at_vote_refusal": 3,
        }:
            raise ValueError("Tinker stratum routing differs")
        if self.transmission_categories != TRANSMISSION_CATEGORIES:
            raise ValueError("transmission policy differs")
        return self


def build_exact_provider_policy() -> ExactProviderPolicy:
    registered = adapter(ADAPTER_ID)
    return ExactProviderPolicy(
        claude=ClaudePermission(),
        tinker=TinkerPermission(adapter_registry_sha256=sha256_digest(registered)),
    )


class PrimaryExecutionProposalV3(AuthorityModel):
    schema_version: Literal["u8b-gate2-v2-primary-execution-proposal/v3"] = (
        "u8b-gate2-v2-primary-execution-proposal/v3"
    )
    proposal_kind: Literal["primary"] = "primary"
    supersedes_ungranted_proposal_sha256: Literal[SUPERSEDED_PROPOSAL_V2_SHA256] = (
        SUPERSEDED_PROPOSAL_V2_SHA256
    )
    protocol_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    primary_schedule_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    dormant_reserve_order_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    provider_policy: ExactProviderPolicy
    price_certification: TinkerPriceCertification
    experiment_debit_cap_usd: Literal["110.04631040"] = "110.04631040"
    implementation: RuntimeDependencyContract
    runtime_distributions: tuple[RuntimeDistribution, ...]
    one_shot: Literal[True] = True
    execution_authorized: Literal[False] = False
    grant_present: Literal[False] = False
    provider_calls: Literal[0] = 0
    training_authorized: Literal[False] = False
    round6_authorized: Literal[False] = False
    u8c_authorized: Literal[False] = False
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> PrimaryExecutionProposalV3:
        if tuple(row.name for row in self.runtime_distributions) != _DISTRIBUTIONS:
            raise ValueError("runtime distributions differ")
        expected = sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
        if self.record_sha256 != expected:
            raise ValueError("Proposal V3 digest differs")
        return self


class ExecutionGrantV3(AuthorityModel):
    schema_version: Literal["u8b-gate2-v2-execution-grant/v3"] = "u8b-gate2-v2-execution-grant/v3"
    proposal_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    protocol_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    primary_schedule_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    provider_policy: ExactProviderPolicy
    price_certification: TinkerPriceCertification
    experiment_debit_cap_usd: Literal["110.04631040"] = "110.04631040"
    decision: Literal["approved"] = "approved"
    one_shot: Literal[True] = True
    training_authorized: Literal[False] = False
    round6_authorized: Literal[False] = False
    u8c_authorized: Literal[False] = False
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> ExecutionGrantV3:
        expected = sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
        if self.record_sha256 != expected:
            raise ValueError("Grant V3 digest differs")
        return self


def _finalize(model_type: type[Any], values: dict[str, Any]) -> Any:
    draft = model_type.model_construct(**values, record_sha256=_ZERO)
    return model_type(
        **values,
        record_sha256=sha256_digest(draft.model_dump(mode="json", exclude={"record_sha256"})),
    )


def create_execution_grant_v3(proposal: PrimaryExecutionProposalV3) -> ExecutionGrantV3:
    return _finalize(
        ExecutionGrantV3,
        {
            "proposal_record_sha256": proposal.record_sha256,
            "protocol_record_sha256": proposal.protocol_record_sha256,
            "primary_schedule_sha256": proposal.primary_schedule_sha256,
            "provider_policy": proposal.provider_policy,
            "price_certification": proposal.price_certification,
            "experiment_debit_cap_usd": proposal.experiment_debit_cap_usd,
        },
    )


def create_primary_execution_proposal_v3(
    *,
    protocol_record_sha256: str,
    primary_schedule_sha256: str,
    reserve_order_sha256: str,
    implementation: RuntimeDependencyContract,
    runtime_distributions: Sequence[RuntimeDistribution],
) -> PrimaryExecutionProposalV3:
    return _finalize(
        PrimaryExecutionProposalV3,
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


def verify_grant_v3(proposal: PrimaryExecutionProposalV3, grant: ExecutionGrantV3) -> None:
    if grant != create_execution_grant_v3(proposal):
        raise ValueError("execution grant differs from every permission-bearing V3 field")


def build_primary_execution_proposal_v3(
    repo: Path, *, implementation_commit_sha: str
) -> PrimaryExecutionProposalV3:
    protocol = build_gate2_v3_protocol(repo)
    freeze = build_gate2_v2_identity_freeze(repo)
    return create_primary_execution_proposal_v3(
        protocol_record_sha256=protocol.record_sha256,
        primary_schedule_sha256=freeze.record.primary_identities_sha256,
        reserve_order_sha256=freeze.record.reserve_order_sha256,
        implementation=build_runtime_dependency_contract(repo, implementation_commit_sha),
        runtime_distributions=tuple(_runtime_distribution(name) for name in _DISTRIBUTIONS),
    )


def _narrative(proposal: PrimaryExecutionProposalV3) -> bytes:
    return f"""# U8B Gate 2 V2 primary execution proposal V3

Status: **PROPOSED / NOT AUTHORIZED / ZERO PROVIDER CALLS**

Implementation commit: `{proposal.implementation.implementation_commit_sha}`

Proposal record: `{proposal.record_sha256}`

This append-only V3 supersedes ungranted Proposal V2 `{SUPERSEDED_PROPOSAL_V2_SHA256}`.
V1 and V2 remain immutable and ungranted. No execution grant is present.

## Exact requested execution

- Exactly 162 frozen positions: 80 covoting and 48 pairwise episodes routed through
  Anthropic's Claude Agent SDK using `claude-sonnet-4-6`, plus 34 party-at-vote
  self-distillation episodes routed through Tinker.
- Tinker base model `Qwen/Qwen3.5-4B`, adapter `r4sft0-ep2`, exact path
  `{proposal.provider_policy.tinker.adapter_path}`, renderer
  `qwen3_5_disable_thinking`, thinking disabled.
- Tinker decoding: context 65,536; at most 2,048 sampled tokens; at most 20 turns;
  600-second episode timeout; temperature 0.7; top-p 0.95; no provider seed and no
  seed search. External retries are zero; provider, model, and route fallback are prohibited.
- Claude uses subscription credentials while removing `ANTHROPIC_API_KEY` during the
  query. Tinker reads `TINKER_API_KEY` from the environment. Both resolve credentials
  only after a committed matching grant and complete preflight. Provider inference
  geography is undisclosed, provider-managed, and not client-configurable; no alternate
  route is allowed.

## One-shot and financial consequences

Any apparatus incident permanently terminates this one-shot run, including an incident
at the final position. Already-incurred provider charges are not recoverable. A dispatch
without a durable complete receipt retains its full reservation and the run cannot resume.

The conservative experiment debit is `$110.04631040`: `$93.60000000` Claude reservation
+ `$15.64631040` Tinker reservation + `$0.80000000` retained historical liability. It is
an internal conservative experiment debit, **not a guarantee or ceiling on provider-billed
cash**. The Tinker reservation uses the uncached prefill rate `$0.33/M` and sample rate
`$1.005/M` verified on {PRICE_VERIFIED_DATE} at {PRICE_SOURCE_URL}; cached prefill
`$0.066/M` is disclosed but not used for the cap. The price must be recertified immediately
before provider construction; any drift requires another append-only proposal.

Historical teacher evidence contains 2/448 covoting and 3/326 pairwise successful rows
above the proposed per-family budgets. Applying those historical rates to 80 and 48 future
episodes gives an expected 0.79886 budget-exhausted rows. Under an approximate independent,
stable-rate assumption, the chance of at least one is about 55.14%. This is sensitivity
analysis, not a forecast. Budget exhaustion counts as a model-owned outcome, execution
continues, and the later corpus may be short of 162 admissible rows.

This proposal does not authorize training, reserve use, Round 6, or U8C.
""".encode()


def _zip(members: dict[str, bytes]) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name in sorted(members):
            info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            archive.writestr(info, members[name])
    return output.getvalue()


def materialize_primary_execution_proposal_v3(
    repo: Path, *, implementation_commit_sha: str
) -> PrimaryExecutionProposalV3:
    repo = repo.resolve()
    head = (
        subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, check=True
        )
        .stdout.decode()
        .strip()
    )
    if head != implementation_commit_sha:
        raise ValueError("Proposal V3 materialization requires the implementation HEAD")
    status = subprocess.run(
        ["git", "-C", str(repo), "status", "--porcelain", "--untracked-files=no"],
        capture_output=True,
        check=True,
    ).stdout
    if status.strip():
        raise ValueError("Proposal V3 materialization requires a clean tracked worktree")
    protocol = build_gate2_v3_protocol(repo)
    proposal = build_primary_execution_proposal_v3(
        repo, implementation_commit_sha=implementation_commit_sha
    )
    protocol_payload = canonical_json_bytes(protocol)
    proposal_payload = canonical_json_bytes(proposal)
    narrative = _narrative(proposal)
    archive = _zip(
        {
            "protocol_v3.json": protocol_payload,
            "proposal_v3.json": proposal_payload,
            "proposal_v3.md": narrative,
        }
    )
    outputs = {
        PROTOCOL_V3_PATH: protocol_payload,
        PRIMARY_PROPOSAL_V3_PATH: proposal_payload,
        PRIMARY_PROPOSAL_V3_NARRATIVE_PATH: narrative,
        PRIMARY_PROPOSAL_V3_ARCHIVE_PATH: archive,
    }
    for relative, payload in outputs.items():
        path = repo / relative
        if path.exists() and path.read_bytes() != payload:
            raise ValueError(f"refusing to replace divergent append-only artifact: {relative}")
        if not path.exists():
            atomic_write(path, payload)
    return proposal


__all__ = [
    "ExecutionGrantV3",
    "ExactProviderPolicy",
    "PRIMARY_GRANT_V3_PATH",
    "PRIMARY_PROPOSAL_V3_ARCHIVE_PATH",
    "PRIMARY_PROPOSAL_V3_NARRATIVE_PATH",
    "PRIMARY_PROPOSAL_V3_PATH",
    "PROTOCOL_V3_PATH",
    "PrimaryExecutionProposalV3",
    "build_exact_provider_policy",
    "build_primary_execution_proposal_v3",
    "create_execution_grant_v3",
    "create_primary_execution_proposal_v3",
    "materialize_primary_execution_proposal_v3",
    "verify_grant_v3",
]
