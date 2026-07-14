import json
from types import SimpleNamespace

import pytest

from lab.qualification import claim_reporting
from lab.qualification.admission import AdmissionDeniedError
from lab.qualification.canonical import sha256_bytes
from lab.qualification.experiment_spec import (
    ROUND6_CLAIM_ID,
    ROUND6_CLAIM_TEXT,
    ROUND6_INFERENCE_POPULATION,
)
from lab.qualification.models import ArtifactRef, ExecutionMode
from lab.qualification.reporting import (
    ClaimEligibilityInputs,
    issue_claim_eligibility_receipt,
)

LICENSE = {
    "claim_id": ROUND6_CLAIM_ID,
    "text": ROUND6_CLAIM_TEXT,
    "inference_population": ROUND6_INFERENCE_POPULATION,
}


def _eligible_analysis(**updates):
    payload = {
        "schema_version": "round6-licensed-analysis/v1",
        "run_id": "r6-qualified",
        "experiment_spec_hash": "a" * 64,
        "execution_mode": "production",
        "analysis_only": False,
        "claim_eligible": True,
        "analysis_admission_digest": "c" * 64,
        "claim_license": LICENSE,
        "declared_analysis_id": "primary-d-vs-b",
        "eligibility_receipt": {
            "schema_version": "round6-claim-eligibility-receipt/v1",
            "state": "licensed_analysis_pass",
            "u7_contract_qualified": True,
            "u8_external_lineage_passed": True,
            "u9_independent_approvals_passed": True,
            "apparatus_smoke_passed": True,
            "production_admitted": True,
            "exact_population_complete": True,
            "replay_passed": True,
            "health_passed": True,
            "overlap_gate_passed": True,
            "predicate_ordering_passed": True,
            "licensed_analysis_passed": True,
            "blockers": [],
            "incidents": [],
            "analysis_id": "primary-d-vs-b",
            "claim_id": LICENSE["claim_id"],
        },
    }
    payload.update(updates)
    return payload


def _publish(tmp_path, monkeypatch, payload):
    path = tmp_path / "analysis.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    request = SimpleNamespace(
        execution_mode=ExecutionMode.PRODUCTION,
        run_id="r6-qualified",
        output_namespace="claim-out",
        experiment_spec_hash="a" * 64,
        input_artifacts=(
            ArtifactRef(
                uri=path.name,
                sha256=sha256_bytes(path.read_bytes()),
                size_bytes=len(path.read_bytes()),
            ),
        ),
    )
    decision = SimpleNamespace(
        request=request, diagnostic_only=False, authorization_digest="b" * 64
    )
    monkeypatch.setattr(
        claim_reporting,
        "enforce_admission",
        lambda _controller, current, *, purpose: decision if current is None else current,
    )
    monkeypatch.setattr(
        claim_reporting,
        "admitted_output_dir",
        lambda _controller, _current, *, purpose: tmp_path / "claim-out",
    )
    return claim_reporting.publish_claim(
        path,
        claim_license=LICENSE,
        admission_controller=SimpleNamespace(workspace_root=tmp_path.resolve()),
        admission_decision=decision,
    )


def test_claim_generation_requires_positive_exact_eligibility_receipt(tmp_path, monkeypatch):
    report = _publish(tmp_path, monkeypatch, _eligible_analysis())
    assert report["claim_license"] == LICENSE


def _eligibility_inputs(**updates):
    payload = {
        "u7_contract_qualified": True,
        "u8_external_lineage_passed": True,
        "u9_independent_approvals_passed": True,
        "apparatus_smoke_passed": True,
        "production_admitted": True,
        "exact_population_complete": True,
        "replay_passed": True,
        "health_passed": True,
        "overlap_gate_passed": True,
        "predicate_ordering_passed": True,
        "answerable_instance_count": 30,
        "primary_one_sided_p_value": 0.03125,
        "absolute_lift": 5 / 30,
        "candidate_accuracy": 0.8,
        "candidate_twin_rollout_fabrications": 0,
        "candidate_twin_majority_correct_refusal_instances": 7,
    }
    payload.update(updates)
    return payload


def test_receipt_issuer_requires_all_endpoint_and_governance_gates():
    receipt = issue_claim_eligibility_receipt(ClaimEligibilityInputs(**_eligibility_inputs()))
    assert receipt.state == "licensed_analysis_pass"


@pytest.mark.parametrize(
    "mutation",
    [
        {"u8_external_lineage_passed": False},
        {"u9_independent_approvals_passed": False},
        {"answerable_instance_count": 29},
        {"primary_one_sided_p_value": 0.0500001},
        {"absolute_lift": 0.149},
        {"candidate_accuracy": 0.799},
        {"candidate_twin_rollout_fabrications": 1},
        {"candidate_twin_majority_correct_refusal_instances": 6},
        {"blockers": ["independent_reviewer_approvals_missing"]},
        {"incidents": ["apparatus_failure"]},
    ],
)
def test_receipt_issuer_rejects_rows_without_full_eligibility(mutation):
    with pytest.raises(ValueError):
        ClaimEligibilityInputs(**_eligibility_inputs(**mutation))


@pytest.mark.parametrize(
    "mutation",
    [
        lambda a: a.update(analysis_only=True),
        lambda a: a.update(claim_eligible=False),
        lambda a: a.pop("eligibility_receipt"),
        lambda a: a["eligibility_receipt"].update(
            blockers=["external_adapter_lineage_completeness_unverified"]
        ),
        lambda a: a["eligibility_receipt"].update(
            blockers=["independent_reviewer_approvals_missing"]
        ),
        lambda a: a["eligibility_receipt"].update(u8_external_lineage_passed=False),
        lambda a: a["eligibility_receipt"].update(u9_independent_approvals_passed=False),
        lambda a: a["eligibility_receipt"].update(exact_population_complete=False),
        lambda a: a["eligibility_receipt"].update(replay_passed=False),
        lambda a: a["eligibility_receipt"].update(health_passed=False),
        lambda a: a["eligibility_receipt"].update(incidents=["apparatus_change"]),
        lambda a: a["eligibility_receipt"].update(analysis_id="undeclared"),
        lambda a: a["eligibility_receipt"].update(claim_id="broader-claim"),
    ],
)
def test_claim_generation_rejects_claim_laundering(tmp_path, monkeypatch, mutation):
    analysis = _eligible_analysis()
    mutation(analysis)
    with pytest.raises(AdmissionDeniedError, match="eligib|provenance"):
        _publish(tmp_path, monkeypatch, analysis)
