"""Strict claim-eligibility receipts for Round-6 reporting.

Rows and analyses are evidence inputs, never state transitions.  Publication requires
this exact positive receipt; DRAFT or diagnostic artifacts cannot be laundered into claims.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, field_validator, model_validator

from .experiment_spec import (
    ROUND6_ANALYSIS_ID,
    ROUND6_CLAIM_ID,
    ROUND6_CLAIM_TEXT,
    ROUND6_INFERENCE_POPULATION,
)
from .models import AuthorityModel


class ClaimEligibilityReceipt(AuthorityModel):
    schema_version: Literal["round6-claim-eligibility-receipt/v1"]
    state: Literal["licensed_analysis_pass"]
    u7_contract_qualified: Literal[True]
    u8_external_lineage_passed: Literal[True]
    u9_independent_approvals_passed: Literal[True]
    apparatus_smoke_passed: Literal[True]
    production_admitted: Literal[True]
    exact_population_complete: Literal[True]
    replay_passed: Literal[True]
    health_passed: Literal[True]
    overlap_gate_passed: Literal[True]
    predicate_ordering_passed: Literal[True]
    licensed_analysis_passed: Literal[True]
    blockers: tuple[str, ...] = ()
    incidents: tuple[str, ...] = ()
    analysis_id: Literal["primary-d-vs-b"] = ROUND6_ANALYSIS_ID
    claim_id: Literal["pairwise2-adapter-lift-v1"] = ROUND6_CLAIM_ID

    @field_validator("blockers", "incidents", mode="before")
    @classmethod
    def _json_empty_tuple(cls, value):
        if value == []:
            return ()
        return value

    @model_validator(mode="after")
    def _no_failures(self):
        if self.blockers or self.incidents:
            raise ValueError("claim eligibility requires zero blockers and zero incidents")
        return self


class LicensedAnalysisEnvelope(AuthorityModel):
    schema_version: Literal["round6-licensed-analysis/v1"]
    run_id: str = Field(min_length=1)
    experiment_spec_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    execution_mode: Literal["production"]
    analysis_only: Literal[False]
    claim_eligible: Literal[True]
    analysis_admission_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    claim_license: dict[str, str]
    declared_analysis_id: Literal["primary-d-vs-b"]
    eligibility_receipt: ClaimEligibilityReceipt

    @model_validator(mode="after")
    def _exact_license_binding(self):
        required = {"claim_id", "text", "inference_population"}
        if set(self.claim_license) != required or any(
            not isinstance(value, str) or not value for value in self.claim_license.values()
        ):
            raise ValueError("claim license must contain exactly the three licensed fields")
        if self.claim_license != {
            "claim_id": ROUND6_CLAIM_ID,
            "text": ROUND6_CLAIM_TEXT,
            "inference_population": ROUND6_INFERENCE_POPULATION,
        }:
            raise ValueError("claim license text or inference population exceeds U7 authority")
        if self.eligibility_receipt.claim_id != self.claim_license["claim_id"]:
            raise ValueError("eligibility receipt targets another claim")
        if self.eligibility_receipt.analysis_id != self.declared_analysis_id:
            raise ValueError("eligibility receipt targets another analysis")
        return self


class ClaimEligibilityInputs(AuthorityModel):
    analysis_id: Literal["primary-d-vs-b"] = ROUND6_ANALYSIS_ID
    claim_id: Literal["pairwise2-adapter-lift-v1"] = ROUND6_CLAIM_ID
    treatment_cell: Literal["D"] = "D"
    control_cell: Literal["B"] = "B"
    u7_contract_qualified: Literal[True]
    u8_external_lineage_passed: Literal[True]
    u9_independent_approvals_passed: Literal[True]
    apparatus_smoke_passed: Literal[True]
    production_admitted: Literal[True]
    exact_population_complete: Literal[True]
    replay_passed: Literal[True]
    health_passed: Literal[True]
    overlap_gate_passed: Literal[True]
    predicate_ordering_passed: Literal[True]
    answerable_instance_count: Literal[30]
    primary_one_sided_p_value: float = Field(ge=0.0, le=0.05)
    absolute_lift: float = Field(ge=0.15, le=1.0)
    candidate_accuracy: float = Field(ge=0.8, le=1.0)
    candidate_twin_rollout_fabrications: Literal[0]
    candidate_twin_majority_correct_refusal_instances: Literal[7]
    blockers: tuple[str, ...] = ()
    incidents: tuple[str, ...] = ()

    @field_validator("blockers", "incidents", mode="before")
    @classmethod
    def _json_tuple(cls, value):
        return tuple(value) if isinstance(value, list) else value

    @model_validator(mode="after")
    def _clean_state(self):
        if self.blockers or self.incidents:
            raise ValueError("claim eligibility cannot survive blockers or incidents")
        return self


def issue_claim_eligibility_receipt(inputs: ClaimEligibilityInputs) -> ClaimEligibilityReceipt:
    """Advance only a fully qualified, endpoint-passing analysis to claim eligibility."""

    return ClaimEligibilityReceipt(
        schema_version="round6-claim-eligibility-receipt/v1",
        state="licensed_analysis_pass",
        u7_contract_qualified=inputs.u7_contract_qualified,
        u8_external_lineage_passed=inputs.u8_external_lineage_passed,
        u9_independent_approvals_passed=inputs.u9_independent_approvals_passed,
        apparatus_smoke_passed=inputs.apparatus_smoke_passed,
        production_admitted=inputs.production_admitted,
        exact_population_complete=inputs.exact_population_complete,
        replay_passed=inputs.replay_passed,
        health_passed=inputs.health_passed,
        overlap_gate_passed=inputs.overlap_gate_passed,
        predicate_ordering_passed=inputs.predicate_ordering_passed,
        licensed_analysis_passed=True,
        blockers=(),
        incidents=(),
        analysis_id=inputs.analysis_id,
        claim_id=inputs.claim_id,
    )


__all__ = [
    "ClaimEligibilityInputs",
    "ClaimEligibilityReceipt",
    "LicensedAnalysisEnvelope",
    "issue_claim_eligibility_receipt",
]
