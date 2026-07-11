import json
from types import SimpleNamespace

import pytest

from lab.qualification import diagnostic_reporting as reporting
from lab.qualification.admission import AdmissionDeniedError
from lab.qualification.models import ExecutionMode


def _decision(tmp_path, run_id="diagnostic0"):
    request = SimpleNamespace(
        execution_mode=ExecutionMode.QUALIFICATION_ONLY,
        run_id=run_id,
        output_namespace=str(tmp_path / run_id),
    )
    return SimpleNamespace(request=request, diagnostic_only=True)


def test_missing_admission_denies_before_write(tmp_path):
    target = tmp_path / "diagnostic0" / "report.json"
    with pytest.raises(AdmissionDeniedError):
        reporting.require_diagnostic_publication(None, None, run_id="diagnostic0")
    assert not target.exists()


def test_diagnostic_writer_labels_json_and_jsonl(tmp_path, monkeypatch):
    decision = _decision(tmp_path)
    output_dir = tmp_path / "diagnostic0"
    output_dir.mkdir()
    monkeypatch.setattr(
        reporting,
        "enforce_admission",
        lambda _controller, current, *, purpose: decision,
    )
    monkeypatch.setattr(
        reporting,
        "admitted_output_dir",
        lambda _controller, current, *, purpose: output_dir,
    )
    current, admitted = reporting.require_diagnostic_publication(
        object(), decision, run_id="diagnostic0"
    )
    reporting.publish_json(
        admitted / "report.json", {"value": 1}, controller=object(), decision=current
    )
    reporting.publish_jsonl(
        admitted / "rows.jsonl", [{"value": 2}], controller=object(), decision=current
    )
    report = json.loads((admitted / "report.json").read_text())
    row = json.loads((admitted / "rows.jsonl").read_text())
    for payload in (report, row):
        assert payload["execution_mode"] == "qualification_only"
        assert payload["analysis_only"] is True
        assert payload["claim_eligible"] is False
