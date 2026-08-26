"""End-to-end development qualification tests for U8A simulation provenance."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

from lab.qualification.canaries import (
    MUTATION_EXPECTATIONS,
    REQUIRED_MUTATIONS,
    REQUIRED_SCENARIOS,
    SCENARIO_EXPECTATIONS,
    U8CanaryReport,
)
from lab.qualification.canonical import canonical_json_bytes
from lab.qualification.round6_analysis import CanonicalGradedMatrix
from lab.qualification.u8a_development import (
    U8ADevelopmentAdmission,
    U8ADevelopmentReport,
    U8ARepositoryStateError,
    qualify_u8a_development,
    require_clean_bound_repository,
)

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


def _qualify(path: Path):
    implementation_commit = subprocess.run(
        ("git", "rev-parse", "HEAD"),
        cwd=REPOSITORY_ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    return qualify_u8a_development(
        path,
        implementation_commit_sha=implementation_commit,
        repository_root=REPOSITORY_ROOT,
    )


def test_full_34_scenario_and_29_mutation_path_passes(tmp_path: Path) -> None:
    result = _qualify(tmp_path)
    report = result.report

    assert tuple(item.scenario for item in report.scenarios) == REQUIRED_SCENARIOS
    assert len(report.scenarios) == len(SCENARIO_EXPECTATIONS) == 34
    assert all(item.matched for item in report.scenarios)
    assert {
        item.scenario: (item.observed_class, item.observed_reason) for item in report.scenarios
    } == SCENARIO_EXPECTATIONS

    assert tuple(item.mutation for item in report.mutations) == REQUIRED_MUTATIONS
    assert len(report.mutations) == len(MUTATION_EXPECTATIONS) == 29
    assert all(item.control_passed and item.killed for item in report.mutations)
    assert {item.mutation: item.observed_reason for item in report.mutations} == (
        MUTATION_EXPECTATIONS
    )


def test_acknowledgement_persistence_contradiction_must_fire(tmp_path: Path) -> None:
    report = _qualify(tmp_path).report
    outcome = next(
        item
        for item in report.scenarios
        if item.scenario == "winning_acknowledgement_persistence_disagreement"
    )

    assert outcome.observed_class == "reject"
    assert outcome.observed_reason == ("winning_acknowledgement_persistence_disagreement_rejected")
    assert outcome.matched is True


def test_simulated_call_and_external_cost_accounting_are_exact(tmp_path: Path) -> None:
    result = _qualify(tmp_path)

    assert result.report.simulated_call_count == 34 + 2 * 29
    assert result.report.external_provider_calls == 0
    assert result.report.external_cost_usd == 0.0
    assert result.admission.external_provider_calls == 0
    assert result.admission.external_cost_usd == 0.0


def test_two_runs_are_byte_identical_and_reporting_matches_analysis(tmp_path: Path) -> None:
    first = _qualify(tmp_path / "a")
    second = _qualify(tmp_path / "b")

    assert canonical_json_bytes(first.report) == canonical_json_bytes(second.report)
    assert canonical_json_bytes(first.admission) == canonical_json_bytes(second.admission)
    assert first.report.analysis_sha256 == first.analysis.analysis_sha256
    assert first.report.manifest_sha256 == first.loaded.manifest.manifest_sha256
    assert first.admission.report_sha256 == first.report.report_sha256


def test_mutation_survival_and_report_relabelling_fail_closed(tmp_path: Path) -> None:
    report = _qualify(tmp_path).report
    payload = report.model_dump(mode="json")
    payload["mutations"][0]["killed"] = False
    payload.pop("report_sha256")

    with pytest.raises(ValidationError, match="mutation|digest"):
        U8ADevelopmentReport.model_validate(payload)


def test_development_report_cannot_substitute_for_u8_or_round6_evidence(tmp_path: Path) -> None:
    result = _qualify(tmp_path)
    payload = canonical_json_bytes(result.report)

    assert result.report.profile_status == "PRE-FREEZE"
    assert result.report.use_class == "DEVELOPMENT-ONLY"
    assert result.report.claim_status == "NOT CLAIM-ELIGIBLE"
    assert result.report.u8_status == "DRAFT/BLOCKED"
    assert result.report.claim_eligible is False
    assert result.report.round6_execution_authorized is False
    assert result.admission.claim_eligible is False
    assert result.admission.round6_execution_authorized is False

    with pytest.raises(ValidationError):
        U8CanaryReport.model_validate_json(payload)
    with pytest.raises(ValidationError):
        CanonicalGradedMatrix.model_validate_json(payload)


def test_dirty_or_unbound_repository_is_rejected(monkeypatch, tmp_path: Path) -> None:
    class Completed:
        def __init__(self, stdout: str, returncode: int = 0):
            self.stdout = stdout
            self.returncode = returncode
            self.stderr = ""

    responses = iter((Completed("3" * 40 + "\n"), Completed(" M tracked.py\n")))
    monkeypatch.setattr(
        "lab.qualification.u8a_development.subprocess.run",
        lambda *args, **kwargs: next(responses),
    )

    with pytest.raises(U8ARepositoryStateError, match="dirty"):
        require_clean_bound_repository(tmp_path, "3" * 40)


def test_public_qualification_has_no_payload_or_authority_override(tmp_path: Path) -> None:
    with pytest.raises(TypeError, match="dependency_payloads"):
        qualify_u8a_development(
            tmp_path,
            implementation_commit_sha="2" * 40,
            repository_root=tmp_path,
            dependency_payloads={},  # type: ignore[call-arg]
        )
    with pytest.raises(TypeError, match="authority_commit_sha"):
        qualify_u8a_development(
            tmp_path,
            implementation_commit_sha="2" * 40,
            repository_root=tmp_path,
            authority_commit_sha="1" * 40,  # type: ignore[call-arg]
        )


def test_noncanonical_report_bytes_are_rejected(tmp_path: Path) -> None:
    result = _qualify(tmp_path)
    payload = json.dumps(result.report.model_dump(mode="json"), indent=2).encode()

    with pytest.raises(ValueError, match="noncanonical"):
        U8ADevelopmentReport.from_canonical_bytes(payload)


def test_noncanonical_admission_bytes_are_rejected(tmp_path: Path) -> None:
    result = _qualify(tmp_path)
    payload = json.dumps(result.admission.model_dump(mode="json"), indent=2).encode()

    with pytest.raises(ValueError, match="noncanonical"):
        U8ADevelopmentAdmission.from_canonical_bytes(payload)
