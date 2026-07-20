"""Prospective, provider-free protocol contract for U8B Gate 2 V2."""

from __future__ import annotations

import json
from decimal import ROUND_CEILING, ROUND_HALF_EVEN, Decimal, InvalidOperation
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from .canonical import sha256_bytes, sha256_digest
from .models import AuthorityModel

COVOTING_SOURCE = Path("lab/runs/teacher_r5teach0_covoting_118house.jsonl")
PAIRWISE_SOURCE = Path("lab/runs/teacher_r5teach3_pairwise2_118house.jsonl")
TEACHER_SOURCE_SHA256 = {
    COVOTING_SOURCE: "81970d0bfdf1d55a0f155f208b16bde19fe7bf88bfa072116f570fb689d0669b",
    PAIRWISE_SOURCE: "c3d12ee17ce75bbfce4ac161f180516815239ae9da08f333db2a2dd76a8e8f6e",
}

P99_PERCENT = 99
TEACHER_MARGIN = Decimal("1.10")
CENT = Decimal("0.01")
HISTORICAL_COST_QUANTUM = Decimal("0.0000001")
RETAINED_HISTORICAL_LIABILITY_USD = Decimal("0.80000000")
PRIMARY_TEACHER_RESERVATION_USD = Decimal("93.60000000")

TINKER_CONTEXT_LIMIT = 65_536
TINKER_MAX_SAMPLED_TOKENS = 2_048
TINKER_MAX_PREFILL_TOKENS = TINKER_CONTEXT_LIMIT - TINKER_MAX_SAMPLED_TOKENS
TINKER_MAX_TURNS = 20
TINKER_PRIMARY_POSITIONS = 34
TINKER_PREFILL_USD_PER_MILLION_TOKENS = Decimal("0.22000000")
TINKER_SAMPLE_USD_PER_MILLION_TOKENS = Decimal("0.67000000")
TINKER_PER_TURN_MAXIMUM_USD = (
    Decimal(TINKER_MAX_PREFILL_TOKENS) * TINKER_PREFILL_USD_PER_MILLION_TOKENS
    + Decimal(TINKER_MAX_SAMPLED_TOKENS) * TINKER_SAMPLE_USD_PER_MILLION_TOKENS
) / Decimal(1_000_000)
PRIMARY_TINKER_MAXIMUM_USD = (
    Decimal(TINKER_PRIMARY_POSITIONS) * Decimal(TINKER_MAX_TURNS) * TINKER_PER_TURN_MAXIMUM_USD
)
PRIMARY_EXPERIMENT_DEBIT_CAP_USD = (
    RETAINED_HISTORICAL_LIABILITY_USD + PRIMARY_TEACHER_RESERVATION_USD + PRIMARY_TINKER_MAXIMUM_USD
)

ACCOUNTING_BASES = (
    "provider_billed_cash",
    "conservative_experiment_debit",
    "diagnostic_token_priced_usage",
)
MODEL_OWNED_FAILURE_CODES = (
    "wrong_answer",
    "refusal",
    "model_malformation",
    "timeout",
    "error_max_turns",
    "error_max_budget",
    "error_context_overflow",
    "error_max_tool_calls",
)
APPARATUS_FAILURE_CODES = (
    "tool_failure",
    "evaluator_validator_failure",
    "mapper_failure",
    "persistence_failure",
    "identity_failure",
    "receipt_failure",
    "provider_infrastructure",
    "model_drift",
    "unknown_outcome",
)


def _money(value: Decimal) -> str:
    return format(value, "f")


class TeacherFamilyPolicy(AuthorityModel):
    family: str = Field(min_length=1)
    source_path: str = Field(min_length=1)
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    successful_rows: int = Field(ge=1)
    scheduled_positions: int = Field(ge=1)
    quantile_percent: Literal[99] = 99
    quantile_rank: int = Field(ge=1)
    quantile_cost_usd: str
    margin_multiplier: Literal["1.10"] = "1.10"
    episode_budget_usd: str
    successful_rows_over_budget: int = Field(ge=0)

    @model_validator(mode="after")
    def _consistent(self) -> TeacherFamilyPolicy:
        expected_rank = (self.successful_rows * self.quantile_percent + 99) // 100
        if self.quantile_rank != expected_rank:
            raise ValueError("teacher quantile rank differs from nearest-rank P99")
        quantile = _finite_nonnegative(self.quantile_cost_usd, label="teacher quantile")
        budget = _finite_nonnegative(self.episode_budget_usd, label="teacher budget")
        expected_budget = (quantile * TEACHER_MARGIN).quantize(CENT, rounding=ROUND_CEILING)
        if budget != expected_budget:
            raise ValueError("teacher episode budget differs from P99 margin policy")
        if self.successful_rows_over_budget > self.successful_rows:
            raise ValueError("teacher over-budget rows exceed successful rows")
        return self


class TinkerReservationPolicy(AuthorityModel):
    context_limit: Literal[65536] = TINKER_CONTEXT_LIMIT
    maximum_sampled_tokens: Literal[2048] = TINKER_MAX_SAMPLED_TOKENS
    maximum_prefill_tokens: Literal[63488] = TINKER_MAX_PREFILL_TOKENS
    maximum_turns: Literal[20] = TINKER_MAX_TURNS
    primary_positions: Literal[34] = TINKER_PRIMARY_POSITIONS
    prefill_usd_per_million_tokens: Literal["0.22000000"] = "0.22000000"
    sample_usd_per_million_tokens: Literal["0.67000000"] = "0.67000000"
    per_turn_maximum_usd: Literal["0.01533952"] = _money(TINKER_PER_TURN_MAXIMUM_USD)
    primary_maximum_usd: Literal["10.43087360"] = _money(PRIMARY_TINKER_MAXIMUM_USD)


class OutcomeContract(AuthorityModel):
    primary_positions: Literal[162] = 162
    model_owned_failure_codes: tuple[str, ...] = MODEL_OWNED_FAILURE_CODES
    apparatus_failure_codes: tuple[str, ...] = APPARATUS_FAILURE_CODES
    model_owned_failures_count_in_primary: Literal[True] = True
    apparatus_failures_terminate_run: Literal[True] = True

    @model_validator(mode="after")
    def _one_owner(self) -> OutcomeContract:
        if self.model_owned_failure_codes != MODEL_OWNED_FAILURE_CODES:
            raise ValueError("model-owned failure taxonomy differs")
        if self.apparatus_failure_codes != APPARATUS_FAILURE_CODES:
            raise ValueError("apparatus failure taxonomy differs")
        if set(self.model_owned_failure_codes) & set(self.apparatus_failure_codes):
            raise ValueError("terminal outcome owners overlap")
        return self


class CorpusContract(AuthorityModel):
    target_admitted_rows: Literal[162] = 162
    admission_changes_primary_result: Literal[False] = False
    partial_corpus_training_eligible: Literal[False] = False
    reserve_order_frozen_before_primary_outcomes: Literal[True] = True
    reserve_requires_separate_proposal_and_grant: Literal[True] = True


class ClaimContract(AuthorityModel):
    primary_claim: Literal["complete_fixed_schedule_typed_outcomes"] = (
        "complete_fixed_schedule_typed_outcomes"
    )
    corpus_claim: Literal["authenticated_admission_provenance_and_row_count"] = (
        "authenticated_admission_provenance_and_row_count"
    )
    admitted_subset_performance_permitted: Literal[False] = False


class AccountingContract(AuthorityModel):
    bases: tuple[str, str, str] = ACCOUNTING_BASES
    controlling_basis: Literal["conservative_experiment_debit"] = "conservative_experiment_debit"
    provider_billed_cash_may_be_unavailable: Literal[True] = True
    bases_may_substitute: Literal[False] = False

    @model_validator(mode="after")
    def _separate_bases(self) -> AccountingContract:
        if self.bases != ACCOUNTING_BASES or len(set(self.bases)) != len(self.bases):
            raise ValueError("accounting bases must remain distinct and ordered")
        return self


class Gate2V2Protocol(AuthorityModel):
    schema_version: Literal["u8b-gate2-v2-protocol/v1"] = "u8b-gate2-v2-protocol/v1"
    teacher_policies: tuple[TeacherFamilyPolicy, TeacherFamilyPolicy]
    primary_teacher_reservation_usd: Literal["93.60000000"] = _money(
        PRIMARY_TEACHER_RESERVATION_USD
    )
    tinker_policy: TinkerReservationPolicy
    retained_historical_liability_usd: Literal["0.80000000"] = _money(
        RETAINED_HISTORICAL_LIABILITY_USD
    )
    primary_experiment_debit_cap_usd: Literal["104.83087360"] = _money(
        PRIMARY_EXPERIMENT_DEBIT_CAP_USD
    )
    outcome_contract: OutcomeContract
    corpus_contract: CorpusContract
    claim_contract: ClaimContract
    accounting_contract: AccountingContract
    provider_calls: Literal[0] = 0
    execution_authorized: Literal[False] = False
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> Gate2V2Protocol:
        if tuple(policy.family for policy in self.teacher_policies) != (
            "covoting",
            "pairwise",
        ):
            raise ValueError("teacher policies must be covoting then pairwise")
        teacher_total = sum(
            Decimal(policy.episode_budget_usd) * policy.scheduled_positions
            for policy in self.teacher_policies
        )
        if teacher_total != PRIMARY_TEACHER_RESERVATION_USD:
            raise ValueError("primary teacher reservation differs")
        if Decimal(self.tinker_policy.primary_maximum_usd) != PRIMARY_TINKER_MAXIMUM_USD:
            raise ValueError("primary Tinker maximum differs")
        expected_cap = (
            Decimal(self.retained_historical_liability_usd)
            + Decimal(self.primary_teacher_reservation_usd)
            + Decimal(self.tinker_policy.primary_maximum_usd)
        )
        if Decimal(self.primary_experiment_debit_cap_usd) != expected_cap:
            raise ValueError("primary experiment-debit cap differs")
        expected_digest = sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
        if self.record_sha256 != expected_digest:
            raise ValueError("Gate 2 V2 protocol digest differs")
        return self


def _finite_nonnegative(value: object, *, label: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
        raise ValueError(f"{label} is not numeric")
    try:
        parsed = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError(f"{label} is invalid") from exc
    if not parsed.is_finite() or parsed < 0:
        raise ValueError(f"{label} must be finite and nonnegative")
    return parsed


def parse_successful_costs(payload: bytes, *, source_path: str) -> tuple[Decimal, ...]:
    """Extract strict successful-row costs from one pinned JSONL source."""

    if not payload.splitlines():
        raise ValueError(f"{source_path} is empty")
    costs: list[Decimal] = []
    for line_number, line in enumerate(payload.splitlines(), start=1):
        try:
            row = json.loads(line, parse_float=Decimal)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{source_path}:{line_number} is not valid JSON") from exc
        if not isinstance(row, dict):
            raise ValueError(f"{source_path}:{line_number} is not a JSON object")
        if row.get("result_subtype") == "success":
            cost = _finite_nonnegative(
                row.get("cost"), label=f"{source_path}:{line_number} successful-row cost"
            )
            # Historical JSONL was serialized from binary floats. Its intended price precision is
            # seven decimal places; normalize only that representation noise before ordering.
            costs.append(cost.quantize(HISTORICAL_COST_QUANTUM, rounding=ROUND_HALF_EVEN))
    if not costs:
        raise ValueError(f"{source_path} has no successful rows")
    return tuple(costs)


def derive_teacher_budget(
    *,
    family: str,
    source_path: str,
    source_sha256: str,
    successful_costs: tuple[Decimal, ...],
    scheduled_positions: int,
) -> TeacherFamilyPolicy:
    if not successful_costs:
        raise ValueError("teacher budget requires successful costs")
    if scheduled_positions <= 0:
        raise ValueError("teacher budget requires scheduled positions")
    costs = tuple(
        sorted(_finite_nonnegative(value, label="teacher cost") for value in successful_costs)
    )
    rank = (len(costs) * P99_PERCENT + 99) // 100
    quantile = costs[rank - 1]
    budget = (quantile * TEACHER_MARGIN).quantize(CENT, rounding=ROUND_CEILING)
    return TeacherFamilyPolicy(
        family=family,
        source_path=source_path,
        source_sha256=source_sha256,
        successful_rows=len(costs),
        scheduled_positions=scheduled_positions,
        quantile_rank=rank,
        quantile_cost_usd=_money(quantile),
        episode_budget_usd=_money(budget),
        successful_rows_over_budget=sum(value > budget for value in costs),
    )


def _teacher_policy(
    repo: Path, *, family: str, source: Path, scheduled_positions: int
) -> TeacherFamilyPolicy:
    payload = (repo / source).read_bytes()
    digest = sha256_bytes(payload)
    if digest != TEACHER_SOURCE_SHA256[source]:
        raise ValueError(f"{source.as_posix()} differs from pinned V2 teacher evidence")
    return derive_teacher_budget(
        family=family,
        source_path=source.as_posix(),
        source_sha256=digest,
        successful_costs=parse_successful_costs(payload, source_path=source.as_posix()),
        scheduled_positions=scheduled_positions,
    )


def build_gate2_v2_protocol(repo: Path) -> Gate2V2Protocol:
    """Build the deterministic local-only V2 protocol record."""

    repo = repo.resolve()
    values = {
        "teacher_policies": (
            _teacher_policy(
                repo, family="covoting", source=COVOTING_SOURCE, scheduled_positions=80
            ),
            _teacher_policy(
                repo, family="pairwise", source=PAIRWISE_SOURCE, scheduled_positions=48
            ),
        ),
        "tinker_policy": TinkerReservationPolicy(),
        "outcome_contract": OutcomeContract(),
        "corpus_contract": CorpusContract(),
        "claim_contract": ClaimContract(),
        "accounting_contract": AccountingContract(),
    }
    draft = Gate2V2Protocol.model_construct(**values, record_sha256="0" * 64)
    body = draft.model_dump(mode="python", exclude={"record_sha256"})
    return Gate2V2Protocol(**body, record_sha256=sha256_digest(body))


__all__ = [
    "ACCOUNTING_BASES",
    "APPARATUS_FAILURE_CODES",
    "COVOTING_SOURCE",
    "Gate2V2Protocol",
    "MODEL_OWNED_FAILURE_CODES",
    "PAIRWISE_SOURCE",
    "PRIMARY_EXPERIMENT_DEBIT_CAP_USD",
    "PRIMARY_TINKER_MAXIMUM_USD",
    "TEACHER_SOURCE_SHA256",
    "build_gate2_v2_protocol",
    "derive_teacher_budget",
    "parse_successful_costs",
]
