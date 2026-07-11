from io import StringIO
from types import SimpleNamespace

import pytest

from lab import harness
from lab.qualification.admission import AdmissionDeniedError


def test_prepare_run_denies_before_database_connection():
    calls = {"db": 0}

    def forbidden_connection():
        calls["db"] += 1
        raise AssertionError("database must not be opened")

    original = harness.get_connection
    harness.get_connection = forbidden_connection
    try:
        with pytest.raises(AdmissionDeniedError, match="admission decision"):
            harness.prepare_run(SimpleNamespace(), 1, 42, set())
    finally:
        harness.get_connection = original

    assert calls == {"db": 0}


def test_solve_grade_write_denies_before_solver_or_trace_write():
    calls = {"solve": 0}

    class Solver:
        name = "forbidden"

        def solve(self, _instance):
            calls["solve"] += 1
            raise AssertionError("solver must not run")

    output = StringIO()
    with pytest.raises(AdmissionDeniedError, match="admission decision"):
        list(harness.solve_grade_write([object()], [Solver()], object(), 42, output))

    assert calls == {"solve": 0}
    assert output.getvalue() == ""


def test_run_denies_before_creating_output_directory(tmp_path, monkeypatch):
    output = tmp_path / "runs"
    monkeypatch.setattr(harness, "RUNS_DIR", output)

    with pytest.raises(AdmissionDeniedError, match="admission decision"):
        harness.run(SimpleNamespace(), [], 1, 42, set())

    assert not output.exists()


def test_run_requires_complete_runtime_envelope_before_database(monkeypatch):
    decision = SimpleNamespace()
    calls = {"runtime": 0, "db": 0}

    monkeypatch.setattr(harness, "_enforce_run_admission", lambda *_args: decision)

    def reject_runtime(*_args, **_kwargs):
        calls["runtime"] += 1
        raise AdmissionDeniedError("runtime envelope rejected")

    def forbidden_db():
        calls["db"] += 1
        raise AssertionError("database must not open before complete launch validation")

    monkeypatch.setattr(
        "lab.qualification.admission.enforce_runtime_components", reject_runtime
    )
    monkeypatch.setattr(harness, "get_connection", forbidden_db)
    solver = SimpleNamespace(kind="deterministic", name="oracle")
    template = SimpleNamespace(template_id="family.test")

    with pytest.raises(AdmissionDeniedError, match="runtime envelope"):
        harness.run(template, [solver], 1, 42, set())

    assert calls == {"runtime": 1, "db": 0}


def test_batch_requires_complete_runtime_envelope_before_database(monkeypatch):
    from lab import batch
    from lab.qualification import admission

    decision = SimpleNamespace()
    calls = {"runtime": 0, "db": 0}
    monkeypatch.setattr("sys.argv", ["lab.batch", "--templates", "vote_lookup", "--n", "1"])
    monkeypatch.setattr(admission, "enforce_admission", lambda *_args, **_kwargs: decision)

    def reject_runtime(*_args, **_kwargs):
        calls["runtime"] += 1
        raise AdmissionDeniedError("runtime envelope rejected")

    def forbidden_db():
        calls["db"] += 1
        raise AssertionError("database must not open before complete launch validation")

    monkeypatch.setattr(admission, "enforce_runtime_components", reject_runtime)
    monkeypatch.setattr(batch, "get_connection", forbidden_db)

    with pytest.raises(AdmissionDeniedError, match="runtime envelope"):
        batch.main()

    assert calls == {"runtime": 1, "db": 0}


def test_suspension_during_solve_prevents_any_trace_row(monkeypatch):
    decision = SimpleNamespace(
        request=SimpleNamespace(execution_mode=SimpleNamespace(value="production")),
        authorization_digest="a" * 64,
    )
    calls = 0

    def guard(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        if calls > 1:
            raise AdmissionDeniedError("authority suspended during solve")
        return decision

    class Solver:
        def solve(self, _instance):
            return "answer"

    monkeypatch.setattr(harness, "_enforce_run_admission", guard)
    output = StringIO()
    with pytest.raises(AdmissionDeniedError, match="suspended"):
        list(harness.solve_grade_write([object()], [Solver()], object(), 42, output))
    assert output.getvalue() == ""
