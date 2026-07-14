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

LICENSE = {
    "claim_id": ROUND6_CLAIM_ID,
    "text": ROUND6_CLAIM_TEXT,
    "inference_population": ROUND6_INFERENCE_POPULATION,
}


def _decision(tmp_path, analysis_path):
    request = SimpleNamespace(
        execution_mode=ExecutionMode.PRODUCTION,
        run_id="claim0",
        output_namespace="claim0",
        experiment_spec_hash="a" * 64,
        input_artifacts=(
            ArtifactRef(
                uri=analysis_path.name,
                sha256=sha256_bytes(analysis_path.read_bytes()),
                size_bytes=len(analysis_path.read_bytes()),
            ),
        ),
    )
    return SimpleNamespace(
        request=request,
        diagnostic_only=False,
        authorization_digest="b" * 64,
    )


def _analysis(tmp_path, **updates):
    payload = {
        "run_id": "claim0",
        "experiment_spec_hash": "a" * 64,
        "execution_mode": "production",
        "schema_version": "round6-licensed-analysis/v1",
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
            "claim_id": "pairwise2-adapter-lift-v1",
        },
    }
    payload.update(updates)
    path = tmp_path / "analysis.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_claim_publisher_requires_separate_admission_and_exact_licensed_analysis(
    tmp_path, monkeypatch
):
    analysis_path = _analysis(tmp_path)
    decision = _decision(tmp_path, analysis_path)
    calls = []

    def enforce(_controller, current, *, purpose):
        calls.append(purpose.value)
        return decision if current is None else current

    monkeypatch.setattr(claim_reporting, "enforce_admission", enforce)
    monkeypatch.setattr(
        claim_reporting,
        "admitted_output_dir",
        lambda _controller, current, *, purpose: tmp_path / "claim0",
    )
    report = claim_reporting.publish_claim(
        analysis_path,
        claim_license=LICENSE,
        admission_controller=SimpleNamespace(workspace_root=tmp_path.resolve()),
        admission_decision=decision,
    )

    assert calls == ["claim_generation", "claim_generation", "claim_generation"]
    assert report["source_analysis_sha256"] == sha256_bytes(analysis_path.read_bytes())
    written = json.loads((tmp_path / "claim0" / "claim_claim0.json").read_text())
    assert written == report


@pytest.mark.parametrize(
    "updates, message",
    [
        ({"claim_eligible": False}, "provenance"),
        ({"run_id": "other"}, "run identities"),
        ({"experiment_spec_hash": "d" * 64}, "experiment specs"),
        ({"claim_license": {**LICENSE, "text": "broader claim"}}, "eligibility provenance"),
    ],
)
def test_claim_publisher_rejects_unlicensed_or_mismatched_analysis(
    tmp_path, monkeypatch, updates, message
):
    analysis_path = _analysis(tmp_path, **updates)
    decision = _decision(tmp_path, analysis_path)
    monkeypatch.setattr(
        claim_reporting,
        "enforce_admission",
        lambda _controller, current, *, purpose: decision if current is None else current,
    )
    monkeypatch.setattr(
        claim_reporting,
        "admitted_output_dir",
        lambda _controller, current, *, purpose: tmp_path / "claim0",
    )
    with pytest.raises(AdmissionDeniedError, match=message):
        claim_reporting.publish_claim(
            analysis_path,
            claim_license=LICENSE,
            admission_controller=SimpleNamespace(workspace_root=tmp_path.resolve()),
            admission_decision=decision,
        )
