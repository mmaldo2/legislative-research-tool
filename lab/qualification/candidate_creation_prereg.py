"""Blocked candidate-creation preregistration and category-specific cost packet."""

from __future__ import annotations

import argparse
import re
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator

from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from .checkpoint_selection_preflight import build_checkpoint_selection_preflight
from .corrected_corpus_preflight import (
    AUTHORITY_COMMIT_SHA,
    AUTHORITY_RECORD_SHA256,
    build_corrected_corpus_preflight,
)
from .models import AuthorityModel
from .store import atomic_write

PREREG_PATH = "docs/plans/2026-07-16-u8b-candidate-creation-prereg.md"
COST_CATEGORY_ORDER = (
    "corpus_shortfall_regeneration",
    "two_epoch_training_run",
    "checkpoint_archive_acquisition_and_retention",
    "checkpoint_selection_inference",
    "endpoint_introspection_and_invalid_path_testing",
    "behavioral_identity_canary_calls",
)
_MONEY = re.compile(r"^(?:0|[1-9][0-9]*)\.[0-9]{8}$")


class CostCategory(AuthorityModel):
    schema_version: Literal["u8b-cost-category/v1"] = "u8b-cost-category/v1"
    category: str
    exact_operation: str
    data_transmitted: str
    expected_response_or_receipt: str
    projected_call_count: int | None
    projected_cost_usd: str | None
    proposed_hard_cap_usd: str | None
    projection_basis: str
    abort_condition: str
    can_change_candidate_selection: bool
    prompt_or_model_interaction: bool
    authorized: Literal[False] = False
    executed: Literal[False] = False

    @field_validator("projected_call_count")
    @classmethod
    def _calls(cls, value: int | None) -> int | None:
        if value is not None and value <= 0:
            raise ValueError("projected call count must be positive or null")
        return value

    @field_validator("projected_cost_usd", "proposed_hard_cap_usd")
    @classmethod
    def _money(cls, value: str | None) -> str | None:
        if value is not None and not _MONEY.fullmatch(value):
            raise ValueError("cost must be an eight-decimal canonical USD string or null")
        return value


class BehavioralCanaryProtocol(AuthorityModel):
    schema_version: Literal["u8b-behavioral-canary-prereg/v1"] = (
        "u8b-behavioral-canary-prereg/v1"
    )
    purpose: Literal["identity_discrimination_only"] = "identity_discrimination_only"
    pool_size: Literal[8] = 8
    controls: tuple[
        Literal["selected_candidate"],
        Literal["base_model"],
        Literal["substituted_checkpoint"],
    ] = ("selected_candidate", "base_model", "substituted_checkpoint")
    repeats: Literal[2] = 2
    projected_calls: Literal[48] = 48
    uses_round6_evaluation_content: Literal[False] = False
    uses_training_or_selection_cases: Literal[False] = False
    capability_optimization_permitted: Literal[False] = False
    can_change_candidate_selection: Literal[False] = False
    frozen_before_round6_evaluation: Literal[True] = True
    separate_from_scientific_outcome_analysis: Literal[True] = True
    discovery_and_replay_calls_must_be_accounted: Literal[True] = True


class CandidateCreationPrereg(AuthorityModel):
    schema_version: Literal["u8b-candidate-creation-prereg/v1"] = (
        "u8b-candidate-creation-prereg/v1"
    )
    authority_commit_sha: Literal[AUTHORITY_COMMIT_SHA] = AUTHORITY_COMMIT_SHA
    authority_record_sha256: Literal[AUTHORITY_RECORD_SHA256] = AUTHORITY_RECORD_SHA256
    prereg_path: Literal[PREREG_PATH] = PREREG_PATH
    prereg_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    corrected_corpus_preflight_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    checkpoint_selection_preflight_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    corrected_corpus_manifest_sha256: None = None
    exact_shortfall_requirements: None = None
    selection_set_sha256: None = None
    blocked_identity_policy: Literal[
        "successor_authority_must_bind_exact_identities_before_execution"
    ] = "successor_authority_must_bind_exact_identities_before_execution"
    fresh_training_runs: Literal[1] = 1
    base_model: Literal["Qwen/Qwen3.5-4B"] = "Qwen/Qwen3.5-4B"
    epochs: Literal[2] = 2
    lora_rank: Literal[32] = 32
    batch_size: Literal[16] = 16
    learning_rate_procedure: Literal["existing_pinned_round5_procedure"] = (
        "existing_pinned_round5_procedure"
    )
    batching: Literal["family_blocked_non_interleaved"] = "family_blocked_non_interleaved"
    checkpoint_count: Literal[2] = 2
    checkpoint_save_steps: None = None
    runtime_dependency_lock_sha256: None = None
    selection_rule: Literal[
        "hard_breach_then_max_exact_all_pass_then_earlier_epoch"
    ] = "hard_breach_then_max_exact_all_pass_then_earlier_epoch"
    lineage_captured_during_training: Literal[True] = True
    round6_data_permitted: Literal[False] = False
    canary_protocol: BehavioralCanaryProtocol = BehavioralCanaryProtocol()
    cost_categories: tuple[CostCategory, ...]
    blockers: tuple[str, ...] = (
        "corrected_corpus_manifest_and_exact_shortfalls_unavailable",
        "exact_checkpoint_save_steps_and_runtime_lock_unfrozen",
        "exact_selection_set_identity_unavailable",
        "archive_price_and_size_have_no_committed_historical_evidence",
    )
    candidate_creation_authorized: Literal[False] = False
    shortfall_generation_authorized: Literal[False] = False
    training_authorized: Literal[False] = False
    archive_acquisition_authorized: Literal[False] = False
    selection_inference_authorized: Literal[False] = False
    canary_calls_authorized: Literal[False] = False
    u8_complete: Literal[False] = False
    u8b_complete: Literal[False] = False
    claim_eligible: Literal[False] = False
    round6_execution_authorized: Literal[False] = False
    u8c_authorized: Literal[False] = False
    u9_started: Literal[False] = False
    status: Literal["DRAFT/BLOCKED"] = "DRAFT/BLOCKED"
    provider_calls: Literal[0] = 0
    actual_cost_usd: Literal["0.00000000"] = "0.00000000"
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> CandidateCreationPrereg:
        if self.cost_categories != _cost_categories():
            raise ValueError("cost category content, order, or coverage differs")
        if self.record_sha256 != sha256_digest(
            self.model_dump(mode="json", exclude={"record_sha256"})
        ):
            raise ValueError("candidate-creation prereg digest differs")
        return self


def _cost_categories() -> tuple[CostCategory, ...]:
    return (
        CostCategory(
            category="corpus_shortfall_regeneration",
            exact_operation=(
                "generate only exact future family/stratum shortfalls under original policies"
            ),
            data_transmitted=(
                "family prompts and tool-visible local legislative context for exact missing rows"
            ),
            expected_response_or_receipt=(
                "authenticated raw trajectories plus per-row trace/stream/cost bindings"
            ),
            projected_call_count=None,
            projected_cost_usd=None,
            proposed_hard_cap_usd=None,
            projection_basis=(
                "blocked: corrected shortfalls unavailable; r5dist0 historical mean was "
                "0.01576000 per attempt"
            ),
            abort_condition=(
                "no exact shortfall authority, policy mismatch, authentication gap, or any "
                "category-specific cap absent/exceeded"
            ),
            can_change_candidate_selection=True,
            prompt_or_model_interaction=True,
        ),
        CostCategory(
            category="two_epoch_training_run",
            exact_operation="one fresh two-epoch rank-32 batch-16 family-blocked LoRA run",
            data_transmitted="exact corrected corpus and frozen training configuration",
            expected_response_or_receipt=(
                "authenticated fresh run, two exact checkpoints, and chained lineage journal"
            ),
            projected_call_count=1,
            projected_cost_usd="50.20691096",
            proposed_hard_cap_usd="60.00000000",
            projection_basis=(
                "committed r5sft0 realized two-epoch historical analog; exact token projection "
                "remains blocked"
            ),
            abort_condition=(
                "exact token projection exceeds cap or any run/config/runtime/path identity "
                "differs"
            ),
            can_change_candidate_selection=True,
            prompt_or_model_interaction=True,
        ),
        CostCategory(
            category="checkpoint_archive_acquisition_and_retention",
            exact_operation=(
                "request selected checkpoint archive and retain exact bytes content-addressed "
                "outside Git"
            ),
            data_transmitted="exact authenticated training-run and checkpoint path",
            expected_response_or_receipt=(
                "archive acquisition response hash, local SHA-256, byte size, and retention key"
            ),
            projected_call_count=2,
            projected_cost_usd=None,
            proposed_hard_cap_usd=None,
            projection_basis="no committed realized archive price or size evidence",
            abort_condition=(
                "charged or oversized operation without separately frozen price/byte cap, or "
                "archive cannot be retained"
            ),
            can_change_candidate_selection=False,
            prompt_or_model_interaction=False,
        ),
        CostCategory(
            category="checkpoint_selection_inference",
            exact_operation="score epoch 1 and epoch 2 on identical frozen 11-case selection set",
            data_transmitted="22 selection prompts with frozen sampling parameters",
            expected_response_or_receipt=(
                "22 canonical transcripts and exact hard-breach/all-pass comparison"
            ),
            projected_call_count=22,
            projected_cost_usd="0.91548820",
            proposed_hard_cap_usd="2.80429600",
            projection_basis=(
                "22 times committed r5gate1 mean 0.0416131; cap uses committed maximum "
                "0.127468"
            ),
            abort_condition=(
                "any extra call, prompt mismatch, hard breach, or category cap exceeded"
            ),
            can_change_candidate_selection=True,
            prompt_or_model_interaction=True,
        ),
        CostCategory(
            category="endpoint_introspection_and_invalid_path_testing",
            exact_operation=(
                "introspect exact sampler then require nonce-derived nonexistent path to fail "
                "loudly"
            ),
            data_transmitted=(
                "exact sampler/path identifiers and at most one minimal sentinel prompt if lazy "
                "failure requires it"
            ),
            expected_response_or_receipt=(
                "base/model-path binding plus NotFound-style failure with no usable or base-like "
                "output"
            ),
            projected_call_count=3,
            projected_cost_usd="0.00000463",
            proposed_hard_cap_usd="0.00100000",
            projection_basis=(
                "REST operations expected non-model; historical one-sentinel loadability call "
                "cost 0.00000463"
            ),
            abort_condition=(
                "path succeeds, output is usable/base-like, more than one sentinel call, or cap "
                "exceeded"
            ),
            can_change_candidate_selection=False,
            prompt_or_model_interaction=True,
        ),
        CostCategory(
            category="behavioral_identity_canary_calls",
            exact_operation=(
                "compare candidate, base, and substituted checkpoint on 8 identity-only canaries "
                "with 2 repeats"
            ),
            data_transmitted="48 frozen disjoint canary prompts with identical sampling parameters",
            expected_response_or_receipt=(
                "accounted transcript-signature vectors that distinguish all three controls"
            ),
            projected_call_count=48,
            projected_cost_usd="1.99742880",
            proposed_hard_cap_usd="6.11846400",
            projection_basis=(
                "48 times committed r5gate1 mean 0.0416131; cap uses committed maximum "
                "0.127468"
            ),
            abort_condition=(
                "overlap, discovery-call omission, failure to discriminate controls, or cap "
                "exceeded"
            ),
            can_change_candidate_selection=False,
            prompt_or_model_interaction=True,
        ),
    )


def build_candidate_creation_prereg(repo: Path) -> CandidateCreationPrereg:
    prereg = repo / PREREG_PATH
    try:
        prereg_bytes = prereg.read_bytes()
    except (FileNotFoundError, IsADirectoryError) as exc:
        raise ValueError("candidate-creation preregistration document is missing") from exc
    corpus = build_corrected_corpus_preflight(repo)
    selection = build_checkpoint_selection_preflight(repo, corpus)
    values = {
        "prereg_sha256": sha256_bytes(prereg_bytes),
        "corrected_corpus_preflight_sha256": corpus.record_sha256,
        "checkpoint_selection_preflight_sha256": selection.record_sha256,
        "cost_categories": _cost_categories(),
    }
    draft = CandidateCreationPrereg.model_construct(**values, record_sha256="0" * 64)
    payload = draft.model_dump(mode="python", exclude={"record_sha256"})
    return CandidateCreationPrereg(**payload, record_sha256=sha256_digest(payload))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    record = build_candidate_creation_prereg(args.repo.resolve())
    atomic_write(args.output, canonical_json_bytes(record))
    print(f"wrote {args.output}: {record.record_sha256}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["COST_CATEGORY_ORDER", "build_candidate_creation_prereg"]
