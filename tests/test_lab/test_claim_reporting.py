import json
from types import SimpleNamespace

import pytest

from lab.qualification import claim_reporting
from lab.qualification.admission import AdmissionDeniedError
from lab.qualification.canonical import sha256_bytes
from lab.qualification.models import ArtifactRef, ExecutionMode

LICENSE = {
    "claim_id": "pairwise2-qualified",
    "text": "The trained arm improved on the qualified pairwise2 population.",
    "inference_population": "qualified pairwise2 items under the frozen specification",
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
        "analysis_only": True,
        "claim_eligible": False,
        "analysis_admission_digest": "c" * 64,
        "claim_license": LICENSE,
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
        ({"claim_eligible": True}, "provenance"),
        ({"run_id": "other"}, "run identities"),
        ({"experiment_spec_hash": "d" * 64}, "experiment specs"),
        ({"claim_license": {**LICENSE, "text": "broader claim"}}, "claim license"),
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
