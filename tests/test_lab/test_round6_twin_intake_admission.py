from types import SimpleNamespace

import pytest

from lab.experiments import round6_twin_intake as intake
from lab.qualification.models import ExecutionMode


def _decision(tmp_path, **request_updates):
    request = {
        "run_id": intake.RUN_ID,
        "execution_mode": ExecutionMode.QUALIFICATION_ONLY,
        "output_namespace": tmp_path.as_posix(),
    }
    request.update(request_updates)
    return SimpleNamespace(
        request=SimpleNamespace(**request),
        diagnostic_only=True,
        authorization_digest="a" * 64,
    )


def test_intake_context_requires_exact_diagnostic_run(tmp_path, monkeypatch):
    controller = SimpleNamespace(workspace_root=tmp_path)
    monkeypatch.setattr(
        "lab.qualification.admission.enforce_admission",
        lambda _controller, decision, *, purpose: decision,
    )
    monkeypatch.setattr(
        "lab.qualification.admission.admitted_output_dir",
        lambda _controller, _decision, *, purpose: tmp_path,
    )
    output = intake._qualification_context(controller, _decision(tmp_path))
    assert output == tmp_path

    with pytest.raises(RuntimeError, match="run_id"):
        intake._qualification_context(controller, _decision(tmp_path, run_id="other"))
    with pytest.raises(RuntimeError, match="qualification-only"):
        intake._qualification_context(
            controller, _decision(tmp_path, execution_mode=ExecutionMode.PRODUCTION)
        )


def test_intake_refuses_resume_or_partial_namespace(tmp_path):
    (tmp_path / "round6_twin_intake_manifest.json").write_text("{}", encoding="utf-8")

    with pytest.raises(RuntimeError, match="cannot resume"):
        intake._assert_fresh_namespace(tmp_path)


def test_snapshot_rows_are_permanently_diagnostic(tmp_path):
    instance = SimpleNamespace(
        instance_id="i",
        template_id="lift.pairwise2_118house",
        params={},
        prompt="p",
        gold="g",
        grader="exact",
        is_refusal=False,
        refusal_reason=None,
    )
    row = intake._snapshot_row(instance, _decision(tmp_path))

    assert row["execution_mode"] == "qualification_only"
    assert row["analysis_only"] is True
    assert row["claim_eligible"] is False


def test_historical_intake_entrypoint_is_retired():
    with pytest.raises(RuntimeError, match="retrospective diagnostic"):
        intake.main()
