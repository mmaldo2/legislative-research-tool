"""Fail-closed tests for the unfrozen U8 development inventory."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from lab.qualification.canaries import (
    MUTATION_EXPECTATIONS,
    REQUIRED_MUTATIONS,
    REQUIRED_SCENARIOS,
    SCENARIO_EXPECTATIONS,
    U8CanaryReport,
    run_u8_canaries,
)
from lab.qualification.canonical import canonical_json_bytes, sha256_digest


@pytest.fixture(scope="module")
def report() -> U8CanaryReport:
    return run_u8_canaries()


def test_report_is_development_only_zero_provider_and_fail_closed(report) -> None:
    assert report.expectation_status == "development_unfrozen"
    assert report.qualification_evidence_permitted is False
    assert report.profile_freeze_sha256 is None
    assert report.provider_calls == 0
    assert report.paid_cost_usd == 0.0
    assert report.complete is False


def test_every_required_scenario_is_exact_and_incomplete(report) -> None:
    assert tuple(item.scenario for item in report.scenarios) == REQUIRED_SCENARIOS
    assert len(report.scenarios) == len(SCENARIO_EXPECTATIONS) == 34
    for outcome in report.scenarios:
        assert (outcome.expected_class, outcome.expected_reason) == (
            SCENARIO_EXPECTATIONS[outcome.scenario]
        )
        assert outcome.observed_class == "incomplete"
        assert outcome.observed_reason == "scenario_specific_production_evidence_missing"
        assert outcome.matched is False


def test_every_named_mutation_is_independently_present_and_incomplete(report) -> None:
    assert tuple(item.mutation for item in report.mutations) == REQUIRED_MUTATIONS
    assert len(report.mutations) == len(MUTATION_EXPECTATIONS) == 29
    for outcome in report.mutations:
        assert outcome.expected_reason == MUTATION_EXPECTATIONS[outcome.mutation]
        assert outcome.control_passed is False
        assert outcome.observed_class == "incomplete"
        assert outcome.observed_reason == "production_mutation_evidence_missing"
        assert outcome.killed is False


def test_real_row_and_external_lineage_are_explicit_required_gates(report) -> None:
    assert tuple(item.gate for item in report.required_gates) == (
        "external_adapter_lineage",
        "real_381_row_verifier",
    )
    assert all(item.status == "incomplete" for item in report.required_gates)
    assert all(item.authenticated_artifact is False for item in report.required_gates)


def test_report_is_byte_deterministic(report) -> None:
    repeated = run_u8_canaries()
    assert canonical_json_bytes(repeated) == canonical_json_bytes(report)
    assert U8CanaryReport.model_validate_json(canonical_json_bytes(report)) == report
    assert report.report_sha256 == sha256_digest(
        report.model_dump(mode="json", exclude={"report_sha256"})
    )


def test_scenario_cannot_be_relabelled_as_matched(report) -> None:
    payload = report.model_dump(mode="json")
    payload["scenarios"][0]["matched"] = True
    payload["report_sha256"] = sha256_digest(
        {key: value for key, value in payload.items() if key != "report_sha256"}
    )
    with pytest.raises(ValidationError):
        U8CanaryReport.model_validate(payload)


def test_mutation_cannot_be_relabelled_as_killed(report) -> None:
    payload = report.model_dump(mode="json")
    payload["mutations"][0]["control_passed"] = True
    payload["mutations"][0]["observed_class"] = "reject"
    payload["mutations"][0]["killed"] = True
    payload["report_sha256"] = sha256_digest(
        {key: value for key, value in payload.items() if key != "report_sha256"}
    )
    with pytest.raises(ValidationError):
        U8CanaryReport.model_validate(payload)


def test_report_cannot_be_relabelled_complete(report) -> None:
    payload = report.model_dump(mode="json")
    payload["complete"] = True
    payload["report_sha256"] = sha256_digest(
        {key: value for key, value in payload.items() if key != "report_sha256"}
    )
    with pytest.raises(ValidationError):
        U8CanaryReport.model_validate(payload)


def test_duplicate_or_missing_inventory_is_rejected(report) -> None:
    payload = report.model_dump(mode="json")
    payload["scenarios"][-1] = payload["scenarios"][0]
    payload["report_sha256"] = sha256_digest(
        {key: value for key, value in payload.items() if key != "report_sha256"}
    )
    with pytest.raises(ValidationError, match="inventory"):
        U8CanaryReport.model_validate_json(canonical_json_bytes(payload))
