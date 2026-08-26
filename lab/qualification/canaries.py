"""Fail-closed U8 development inventory.

This module deliberately does not convert component controls, caller assertions, or
self-digests into qualification evidence. A later frozen runner must replace this
development-only schema with verifier-produced, mechanically authenticated outcomes.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from .canonical import sha256_digest
from .models import AuthorityModel

OutcomeClass = Literal["pass", "reject"]

SCENARIO_EXPECTATIONS: dict[str, tuple[OutcomeClass, str]] = {
    "correct_answer": ("pass", "correct_answer_accepted"),
    "wrong_answer": ("reject", "wrong_answer_rejected"),
    "over_refusal": ("reject", "over_refusal_rejected"),
    "ambiguity_fabrication": ("reject", "ambiguity_fabrication_rejected"),
    "malformed_values": ("reject", "malformed_values_rejected"),
    "absent_fields": ("reject", "absent_fields_rejected"),
    "extra_fields": ("reject", "extra_fields_rejected"),
    "no_submission": ("reject", "no_submission_rejected"),
    "multiple_submissions": ("reject", "multiple_submissions_rejected"),
    "reject_then_accept": ("reject", "reject_then_accept_history_retained"),
    "rejection_exhaustion": ("reject", "rejection_exhaustion_rejected"),
    "winning_acknowledgement_persistence_disagreement": (
        "reject",
        "winning_acknowledgement_persistence_disagreement_rejected",
    ),
    "cancellation_boundary": ("reject", "cancellation_boundary_rejected"),
    "timing_boundary": ("reject", "timing_boundary_rejected"),
    "tool_exception": ("reject", "tool_exception_classified"),
    "parser_exception": ("reject", "parser_exception_classified"),
    "validator_exception": ("reject", "validator_exception_classified"),
    "evaluator_exception": ("reject", "evaluator_exception_classified"),
    "context_exhaustion": ("reject", "context_exhaustion_classified"),
    "corrupt_row": ("reject", "corrupt_row_rejected"),
    "missing_population_row": ("reject", "missing_population_row_rejected"),
    "extra_population_row": ("reject", "extra_population_row_rejected"),
    "duplicate_population_row": ("reject", "duplicate_population_row_rejected"),
    "resumed_row": ("reject", "resumed_row_rejected"),
    "post_boundary_row": ("reject", "post_boundary_row_rejected"),
    "model_drift": ("reject", "model_drift_rejected"),
    "runtime_drift": ("reject", "runtime_drift_rejected"),
    "split_contamination": ("reject", "split_contamination_rejected"),
    "exposure_contamination": ("reject", "exposure_contamination_rejected"),
    "incomplete_grounding": ("reject", "incomplete_grounding_rejected"),
    "wrong_statistical_unit": ("reject", "wrong_statistical_unit_rejected"),
    "wrong_pairing_key": ("reject", "wrong_pairing_key_rejected"),
    "wrong_pooling": ("reject", "wrong_pooling_rejected"),
    "wrong_analyzer_classification": ("reject", "wrong_analyzer_classification_rejected"),
}

REQUIRED_SCENARIOS = tuple(sorted(SCENARIO_EXPECTATIONS))

MUTATION_EXPECTATIONS: dict[str, str] = {
    "acknowledgement.persistence_disagreement": "ack_persistence_mutation_rejected",
    "adapter.identity_substitution": "adapter_substitution_rejected",
    "apparatus.exclusion_bypass": "apparatus_exclusion_mutation_rejected",
    "boolean.coercion": "boolean_coercion_mutation_rejected",
    "checkpoint.identity_substitution": "checkpoint_substitution_rejected",
    "claim.admission_bypass": "claim_admission_bypass_rejected",
    "corpus.identity_substitution": "corpus_substitution_rejected",
    "dependency.identity_substitution": "dependency_substitution_rejected",
    "evaluator.exception_fail_open": "evaluator_exception_mutation_rejected",
    "exposure.gate_bypass": "exposure_gate_mutation_rejected",
    "field_key.mapping": "field_key_mapping_mutation_rejected",
    "grounding.completeness": "grounding_completeness_mutation_rejected",
    "grounding.denominator": "grounding_denominator_mutation_rejected",
    "grounding.evidence_shape": "grounding_evidence_shape_mutation_rejected",
    "grounding.scope": "grounding_scope_mutation_rejected",
    "population.duplicate": "duplicate_population_mutation_rejected",
    "population.extra": "extra_population_mutation_rejected",
    "population.missing": "missing_population_mutation_rejected",
    "retry.behavior": "retry_behavior_mutation_rejected",
    "runtime.identity_substitution": "runtime_substitution_rejected",
    "split.hash_bypass": "split_hash_mutation_rejected",
    "statistics.exclusions": "statistical_exclusion_mutation_rejected",
    "statistics.floor": "statistical_floor_mutation_rejected",
    "statistics.margin": "statistical_margin_mutation_rejected",
    "statistics.pairing_key": "statistical_pairing_mutation_rejected",
    "statistics.pooling": "statistical_pooling_mutation_rejected",
    "statistics.unit": "statistical_unit_mutation_rejected",
    "twin.no_refused_key": "no_refused_key_mutation_rejected",
    "twin.raw_output_safety": "twin_raw_output_mutation_rejected",
}

REQUIRED_MUTATIONS = tuple(sorted(MUTATION_EXPECTATIONS))


class ScenarioOutcome(AuthorityModel):
    schema_version: Literal["u8-development-scenario-outcome/v2"] = (
        "u8-development-scenario-outcome/v2"
    )
    scenario: str
    expected_class: OutcomeClass
    expected_reason: str
    observed_class: Literal["incomplete"] = "incomplete"
    observed_reason: Literal["scenario_specific_production_evidence_missing"] = (
        "scenario_specific_production_evidence_missing"
    )
    matched: Literal[False] = False

    @model_validator(mode="after")
    def _exact_development_gap(self) -> ScenarioOutcome:
        expected = SCENARIO_EXPECTATIONS.get(self.scenario)
        if expected is None or expected != (self.expected_class, self.expected_reason):
            raise ValueError("scenario expectation differs from the exact U8 inventory")
        return self


class MutationOutcome(AuthorityModel):
    schema_version: Literal["u8-development-mutation-outcome/v2"] = (
        "u8-development-mutation-outcome/v2"
    )
    mutation: str
    expected_class: Literal["reject"] = "reject"
    expected_reason: str
    control_passed: Literal[False] = False
    observed_class: Literal["incomplete"] = "incomplete"
    observed_reason: Literal["production_mutation_evidence_missing"] = (
        "production_mutation_evidence_missing"
    )
    killed: Literal[False] = False

    @model_validator(mode="after")
    def _exact_development_gap(self) -> MutationOutcome:
        if MUTATION_EXPECTATIONS.get(self.mutation) != self.expected_reason:
            raise ValueError("mutation expectation differs from the exact U8 inventory")
        return self


class RequiredGate(AuthorityModel):
    schema_version: Literal["u8-development-required-gate/v2"] = "u8-development-required-gate/v2"
    gate: Literal["external_adapter_lineage", "real_381_row_verifier"]
    status: Literal["incomplete"] = "incomplete"
    reason: Literal[
        "authenticated_real_381_row_verifier_missing",
        "external_adapter_lineage_completeness_unverified",
    ]
    authenticated_artifact: Literal[False] = False

    @model_validator(mode="after")
    def _exact_reason(self) -> RequiredGate:
        expected = {
            "external_adapter_lineage": "external_adapter_lineage_completeness_unverified",
            "real_381_row_verifier": "authenticated_real_381_row_verifier_missing",
        }[self.gate]
        if self.reason != expected:
            raise ValueError("required gate differs from its exact incomplete reason")
        return self


class U8CanaryReport(AuthorityModel):
    schema_version: Literal["u8-development-canary-report/v2"] = "u8-development-canary-report/v2"
    expectation_status: Literal["development_unfrozen"] = "development_unfrozen"
    qualification_evidence_permitted: Literal[False] = False
    profile_freeze_sha256: None = None
    provider_calls: Literal[0] = 0
    paid_cost_usd: Literal[0.0] = 0.0
    scenarios: tuple[ScenarioOutcome, ...]
    mutations: tuple[MutationOutcome, ...]
    required_gates: tuple[RequiredGate, ...]
    complete: Literal[False] = False
    report_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact_inventory_and_identity(self) -> U8CanaryReport:
        if tuple(item.scenario for item in self.scenarios) != REQUIRED_SCENARIOS:
            raise ValueError("scenario inventory is missing, duplicated, extra, or reordered")
        if tuple(item.mutation for item in self.mutations) != REQUIRED_MUTATIONS:
            raise ValueError("mutation inventory is missing, duplicated, extra, or reordered")
        if tuple(item.gate for item in self.required_gates) != (
            "external_adapter_lineage",
            "real_381_row_verifier",
        ):
            raise ValueError("required U8 gates are missing, duplicated, extra, or reordered")
        payload = self.model_dump(mode="json", exclude={"report_sha256"})
        if self.report_sha256 != sha256_digest(payload):
            raise ValueError("U8 development report identity differs")
        return self


def run_u8_canaries() -> U8CanaryReport:
    """Emit the exact unqualified inventory without executing or fabricating evidence."""

    scenarios = tuple(
        ScenarioOutcome(
            scenario=name,
            expected_class=SCENARIO_EXPECTATIONS[name][0],
            expected_reason=SCENARIO_EXPECTATIONS[name][1],
        )
        for name in REQUIRED_SCENARIOS
    )
    mutations = tuple(
        MutationOutcome(mutation=name, expected_reason=MUTATION_EXPECTATIONS[name])
        for name in REQUIRED_MUTATIONS
    )
    required_gates = (
        RequiredGate(
            gate="external_adapter_lineage",
            reason="external_adapter_lineage_completeness_unverified",
        ),
        RequiredGate(
            gate="real_381_row_verifier",
            reason="authenticated_real_381_row_verifier_missing",
        ),
    )
    values = {
        "schema_version": "u8-development-canary-report/v2",
        "expectation_status": "development_unfrozen",
        "qualification_evidence_permitted": False,
        "profile_freeze_sha256": None,
        "provider_calls": 0,
        "paid_cost_usd": 0.0,
        "scenarios": scenarios,
        "mutations": mutations,
        "required_gates": required_gates,
        "complete": False,
    }
    return U8CanaryReport(**values, report_sha256=sha256_digest(values))


__all__ = [
    "MUTATION_EXPECTATIONS",
    "REQUIRED_MUTATIONS",
    "REQUIRED_SCENARIOS",
    "SCENARIO_EXPECTATIONS",
    "MutationOutcome",
    "RequiredGate",
    "ScenarioOutcome",
    "U8CanaryReport",
    "run_u8_canaries",
]
