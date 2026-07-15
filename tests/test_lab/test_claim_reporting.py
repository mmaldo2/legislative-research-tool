# ruff: noqa: E402

import json
from types import SimpleNamespace

import pytest

pytest.skip(
    "pre-U7r2 claim-release draft; active fail-closed coverage moved to "
    "test_claim_reporting_u7.py",
    allow_module_level=True,
)

from lab.qualification import claim_reporting
from lab.qualification.admission import AdmissionDeniedError, AdmissionPurpose
from lab.qualification.canonical import sha256_bytes, sha256_digest
from lab.qualification.experiment_spec import (
    ROUND6_CLAIM_ID,
    ROUND6_CLAIM_TEXT,
    ROUND6_INFERENCE_POPULATION,
)
from lab.qualification.models import ArtifactRef, ExecutionMode
from lab.qualification.reporting import ClaimEligibilityReceipt

RUN_ID = "claim0"
SPEC = "a" * 64
ENVIRONMENT = "e" * 64
ANALYSIS_DIGEST = "c" * 64
LICENSE = {
    "claim_id": ROUND6_CLAIM_ID,
    "text": ROUND6_CLAIM_TEXT,
    "inference_population": ROUND6_INFERENCE_POPULATION,
}


def _ref(name, character):
    return ArtifactRef(uri=name, sha256=character * 64, size_bytes=1)


def _unique_ref(name):
    return ArtifactRef(uri=name, sha256=sha256_digest(name), size_bytes=1)


def _receipt(**updates):
    payload = {
        "schema_version": "round6-claim-eligibility-receipt/v2",
        "state": "licensed_analysis_pass",
        "run_id": RUN_ID,
        "experiment_spec_hash": SPEC,
        "execution_environment_sha256": ENVIRONMENT,
        "analysis_admission_digest": ANALYSIS_DIGEST,
        "answerable_instance_count": 30,
        "treatment_success_instances": 24,
        "control_success_instances": 18,
        "treatment_only_successes": 6,
        "control_only_successes": 0,
        "primary_one_sided_p_value": 1 / 64,
        "absolute_lift": 0.2,
        "candidate_accuracy": 0.8,
        "candidate_twin_rollout_fabrications": 0,
        "candidate_twin_majority_correct_refusal_instances": 7,
        "evidence": {
            "analyzer_result": _ref("analyzer.json", "1"),
            "experiment_spec": _ref("experiment-spec.json", "9"),
            "schedule": _ref("schedule.json", "a"),
            "execution_environment": _ref("execution-environment.json", "e"),
            "graded_rows": _ref("rows.jsonl", "2"),
            "row_validation": _ref("row-validation.json", "3"),
            "confirmatory_expected_requests": _unique_ref(
                "confirmatory-expected-requests.json"
            ),
            "confirmatory_registry": _unique_ref("confirmatory-registry.json"),
            "confirmatory_ledgers": (_unique_ref("confirmatory-ledger.jsonl"),),
            "confirmatory_artifact_bundle": _unique_ref(
                "confirmatory-artifact-bundle.json"
            ),
            "confirmatory_health_artifact": _unique_ref(
                "confirmatory-health.json"
            ),
            "apparatus_smoke": _ref("apparatus-smoke.json", "8"),
            "apparatus_smoke_prompt": _unique_ref("apparatus-smoke-prompt.txt"),
            "apparatus_smoke_gold": _unique_ref("apparatus-smoke-gold.json"),
            "apparatus_smoke_registry": _unique_ref("apparatus-smoke-registry.json"),
            "apparatus_smoke_ledger": _unique_ref("apparatus-smoke-ledger.jsonl"),
            "apparatus_smoke_raw_trajectories": tuple(
                _unique_ref(f"apparatus-smoke-{cell}-raw.json") for cell in "ABCD"
            ),
            "apparatus_smoke_terminal_outcomes": tuple(
                _unique_ref(f"apparatus-smoke-{cell}-terminal.json") for cell in "ABCD"
            ),
            "replay": _ref("replay.json", "4"),
            "health": _ref("health.json", "5"),
            "u8_lineage": _ref("u8.json", "6"),
            "u9_approval": _ref("u9.json", "7"),
        },
    }
    payload.update(updates)
    return ClaimEligibilityReceipt.model_validate(payload)


def _analysis_payload(receipt=None, **updates):
    payload = {
        "schema_version": "round6-licensed-analysis/v2",
        "run_id": RUN_ID,
        "experiment_spec_hash": SPEC,
        "execution_environment_sha256": ENVIRONMENT,
        "execution_mode": "production",
        "analysis_only": False,
        "claim_eligible": True,
        "analysis_admission_digest": ANALYSIS_DIGEST,
        "claim_license": LICENSE,
        "declared_analysis_id": "primary-d-vs-b",
        "eligibility_receipt": (receipt or _receipt()).model_dump(mode="json"),
    }
    payload.update(updates)
    return payload


def _publish(tmp_path, monkeypatch, payload, *, analysis_digest=ANALYSIS_DIGEST, verifier=None):
    analysis_path = tmp_path / "analysis.json"
    analysis_path.write_text(json.dumps(payload), encoding="utf-8")
    claim_request = SimpleNamespace(
        execution_mode=ExecutionMode.PRODUCTION,
        run_id=RUN_ID,
        output_namespace="claim0",
        experiment_spec_hash=SPEC,
        input_artifacts=(
            ArtifactRef(
                uri=analysis_path.name,
                sha256=sha256_bytes(analysis_path.read_bytes()),
                size_bytes=len(analysis_path.read_bytes()),
            ),
        ),
    )
    claim_decision = SimpleNamespace(
        request=claim_request,
        diagnostic_only=False,
        authorization_digest="b" * 64,
    )
    analysis_decision = SimpleNamespace(
        request=SimpleNamespace(
            purpose=AdmissionPurpose.CONFIRMATORY_ANALYSIS,
            execution_mode=ExecutionMode.PRODUCTION,
            run_id=RUN_ID,
            experiment_spec_hash=SPEC,
        ),
        diagnostic_only=False,
        authorization_digest=analysis_digest,
    )
    claim_controller = SimpleNamespace(workspace_root=tmp_path.resolve())
    analysis_controller = SimpleNamespace(workspace_root=tmp_path.resolve())
    calls = []

    def enforce(_controller, current, *, purpose):
        calls.append(purpose)
        assert _controller is claim_controller
        assert purpose is AdmissionPurpose.CLAIM_GENERATION
        return claim_decision

    monkeypatch.setattr(claim_reporting, "enforce_admission", enforce)
    monkeypatch.setattr(
        claim_reporting,
        "admitted_output_dir",
        lambda _controller, _current, *, purpose: tmp_path / "claim0",
    )
    if verifier is None:
        expected = ClaimEligibilityReceipt.model_validate_json(
            json.dumps(payload["eligibility_receipt"])
        )

        def verifier(receipt, *, admission_controller, admission_decision):
            assert admission_controller is analysis_controller
            assert admission_decision is analysis_decision
            assert receipt == expected
            return expected

    monkeypatch.setattr(claim_reporting, "verify_claim_eligibility_receipt", verifier)
    report = claim_reporting.publish_claim(
        analysis_path,
        claim_license=LICENSE,
        admission_controller=claim_controller,
        admission_decision=claim_decision,
        analysis_admission_controller=analysis_controller,
        analysis_admission_decision=analysis_decision,
    )
    return report, calls, analysis_path


def test_claim_publisher_binds_exact_analysis_admission_and_derived_receipt(tmp_path, monkeypatch):
    receipt = _receipt()
    report, calls, analysis_path = _publish(tmp_path, monkeypatch, _analysis_payload(receipt))

    assert calls == [AdmissionPurpose.CLAIM_GENERATION] * 3
    assert report["source_analysis_sha256"] == sha256_bytes(analysis_path.read_bytes())
    assert report["analysis_admission_digest"] == ANALYSIS_DIGEST
    assert report["eligibility_receipt_sha256"] == sha256_digest(receipt)
    assert json.loads((tmp_path / "claim0" / "claim_claim0.json").read_text()) == report


def test_claim_publisher_rejects_mismatched_analysis_admission_digest(tmp_path, monkeypatch):
    with pytest.raises(AdmissionDeniedError, match="exact analysis admission"):
        _publish(
            tmp_path,
            monkeypatch,
            _analysis_payload(),
            analysis_digest="d" * 64,
        )


def test_hand_constructed_eligibility_object_cannot_bypass_rederivation(tmp_path, monkeypatch):
    forged = _receipt(treatment_success_instances=25)

    def reject(_receipt, *, admission_controller, admission_decision):
        raise AdmissionDeniedError("embedded eligibility receipt was not derived")

    with pytest.raises(
        AdmissionDeniedError, match="not derived|positive exact eligibility provenance"
    ):
        _publish(
            tmp_path,
            monkeypatch,
            _analysis_payload(forged),
            verifier=reject,
        )


@pytest.mark.parametrize(
    "updates, message",
    [
        ({"claim_eligible": False}, "provenance"),
        ({"run_id": "other"}, "provenance"),
        ({"experiment_spec_hash": "d" * 64}, "provenance"),
        ({"claim_license": {**LICENSE, "text": "broader claim"}}, "provenance"),
    ],
)
def test_claim_publisher_rejects_unlicensed_or_mismatched_envelope(
    tmp_path, monkeypatch, updates, message
):
    with pytest.raises(AdmissionDeniedError, match=message):
        _publish(tmp_path, monkeypatch, _analysis_payload(**updates))
