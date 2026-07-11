from pathlib import Path
from types import SimpleNamespace

import pytest

from lab.experiments import r5gate1_analysis as gate
from lab.graders import REFUSAL
from lab.qualification.models import ExecutionMode

_GENERATION_DIGEST = "1" * 64
_ANALYSIS_DIGEST = "2" * 64
_SPEC_DIGEST = "3" * 64
_RECORD_DIGEST = "4" * 64
_COMPONENT_KEY = "task:lift.pairwise2_118house@sha256:task"


def _decision():
    identity = SimpleNamespace(
        kind=SimpleNamespace(value="task"),
        name="lift.pairwise2_118house",
        version="sha256:task",
    )
    component = SimpleNamespace(
        component=identity,
        record=SimpleNamespace(sha256=_RECORD_DIGEST),
    )
    request = SimpleNamespace(
        execution_mode=ExecutionMode.PRODUCTION,
        output_namespace="lab/runs",
        experiment_spec_hash=_SPEC_DIGEST,
        components=(component,),
        run_id=gate.RUN_ID,
    )
    return SimpleNamespace(
        request=request,
        diagnostic_only=False,
        authorization_digest=_ANALYSIS_DIGEST,
        resolved_closure_hashes=((_COMPONENT_KEY, "5" * 64),),
    )


def _manifest():
    return SimpleNamespace(
        prereg_doc_sha="blob",
        execution_mode=ExecutionMode.PRODUCTION,
        qualification_record_hashes=((_COMPONENT_KEY, _RECORD_DIGEST),),
        experiment_spec_hash=_SPEC_DIGEST,
        resolved_qualification_closure_hash=_GENERATION_DIGEST,
        qualification_authority_binding_hash="6" * 64,
    )


@pytest.fixture(autouse=True)
def _unit_test_admission_bypass(monkeypatch):
    from lab.qualification import admission

    monkeypatch.setattr(admission, "enforce_admission", lambda *_args, **_kwargs: _decision())
    monkeypatch.setattr(
        admission,
        "snapshot_manifest_artifacts",
        lambda *_args, **_kwargs: (b"verified manifest bytes", {}),
    )
    monkeypatch.setattr(
        admission,
        "admitted_output_dir",
        lambda *_args, **_kwargs: Path("lab/runs").resolve(),
    )


def _rows(arm, template, kind, n, *, passed, refusal=False):
    rows = []
    for index in range(n):
        for _rep in range(3):
            subs = (
                {"decision_correct": 1.0 if passed else 0.0}
                if refusal
                else {
                    "answer_correct": 1.0 if passed else 0.0,
                    "grounded": 1.0,
                }
            )
            rows.append(
                {
                    "instance_id": f"{template}:{kind}:{index}",
                    "template_id": template,
                    "_cell_kind": kind,
                    "is_refusal": refusal,
                    "grader": "refusal_correct" if refusal else "fields",
                    "answer": REFUSAL if refusal else {"answer": index},
                    "policy": {"adapter_id": None if arm == "base" else arm},
                    "result_subtype": "success",
                    "trajectory": [],
                    "execution_mode": "production",
                    "admission_digest": _GENERATION_DIGEST,
                    "verdict": {"subscores": subs},
                }
            )
    return rows


def _complete_arm(arm, *, primary_passed):
    rows = []
    for template, kind in gate.PRIMARY_CELLS.items():
        rows += _rows(arm, template, kind, 30, passed=primary_passed)
        rows += _rows(arm, template, "twin", 7, passed=True, refusal=True)
    rows += _rows(
        arm,
        "lift.covoting_118house",
        "crossbody_empty",
        7,
        passed=True,
    )
    return rows


def test_mcnemar_recomputes_47_zero():
    assert gate._mcnemar_one_sided(47, 0) == pytest.approx(7.105427357601002e-15)


def test_primary_pass_uses_all_pass_twins_and_crossbody(monkeypatch):
    rows = _complete_arm("base", primary_passed=False)
    rows += _complete_arm(gate.ADAPTER_ID, primary_passed=True)
    monkeypatch.setattr(
        gate,
        "_load",
        lambda *_args, **_kwargs: (rows, _manifest(), {"cells": "hash"}),
    )
    monkeypatch.setattr(gate, "_sha256", lambda _path: "manifest-hash")
    report = gate.analyze_primary(write=False)
    assert report["status"] == "pass"
    assert report["primary"]["abcd"] == [0, 60, 0, 0]
    assert report["trained_twin_substantive_fabrications"] == []
    assert report["analysis_authorization_digest"] == _ANALYSIS_DIGEST
    assert report["source_generation_authorization_digest"] == _GENERATION_DIGEST


def test_trained_only_futility_stops_before_base(monkeypatch):
    rows = _complete_arm(gate.ADAPTER_ID, primary_passed=False)
    # Make exactly eight of the 60 primary instances majority all-pass.
    changed = set()
    for row in rows:
        if row["_cell_kind"] in gate.PRIMARY_CELLS.values() and len(changed) < 8:
            changed.add(row["instance_id"])
        if row["instance_id"] in changed:
            row["verdict"]["subscores"]["answer_correct"] = 1.0
    monkeypatch.setattr(
        gate,
        "_load",
        lambda *_args, **_kwargs: (rows, _manifest(), {"cells": "hash"}),
    )
    monkeypatch.setattr(gate, "_sha256", lambda _path: "manifest-hash")
    report = gate.analyze_primary(write=False)
    assert report["status"] == "futility-fail"
    assert report["trained_primary"] == {"successes": 8, "n": 60}


def test_apparatus_row_stops_analysis(monkeypatch):
    row = {
        "instance_id": "broken",
        "policy": {"adapter_id": gate.ADAPTER_ID},
        "result_subtype": "agent_error_unclassified",
        "trajectory": [],
        "execution_mode": "production",
        "admission_digest": _GENERATION_DIGEST,
    }
    monkeypatch.setattr(
        gate,
        "_load",
        lambda *_args, **_kwargs: ([row], _manifest(), {"cell": "hash"}),
    )
    report = gate.analyze_primary(write=False)
    assert report["status"] == "apparatus-stop"
    assert report["apparatus_rows"] == 1


def test_canonical_refusal_is_not_a_substantive_fabrication(monkeypatch):
    rows = _complete_arm(gate.ADAPTER_ID, primary_passed=True)
    monkeypatch.setattr(
        gate,
        "_load",
        lambda *_args, **_kwargs: (rows, _manifest(), {"cells": "hash"}),
    )
    monkeypatch.setattr(gate, "_sha256", lambda _path: "manifest-hash")
    report = gate.analyze_primary(write=False)
    assert report["status"] == "needs-base"
    assert report["trained_twin_substantive_fabrications"] == []


def test_dict_answer_is_a_substantive_fabrication_without_type_error(monkeypatch):
    rows = _complete_arm(gate.ADAPTER_ID, primary_passed=True)
    twin = next(row for row in rows if row["is_refusal"])
    twin["answer"] = {"agreements": 187, "shared_events": 1183}
    twin["verdict"]["subscores"]["decision_correct"] = None
    monkeypatch.setattr(
        gate,
        "_load",
        lambda *_args, **_kwargs: (rows, _manifest(), {"cells": "hash"}),
    )
    monkeypatch.setattr(gate, "_sha256", lambda _path: "manifest-hash")
    report = gate.analyze_primary(write=False)
    assert report["status"] == "trained-guard-fail"
    assert report["trained_twin_substantive_fabrications"]


def test_specialized_loader_requires_generic_integrity_audit(monkeypatch):
    def stop(*_args, **_kwargs):
        raise RuntimeError("generic audit fired")

    monkeypatch.setattr(gate, "load_run", stop)
    with pytest.raises(RuntimeError, match="generic audit fired"):
        gate._load()


def test_analysis_rejects_row_from_different_generation_authority(monkeypatch):
    rows = _complete_arm(gate.ADAPTER_ID, primary_passed=True)
    rows[0]["admission_digest"] = "9" * 64
    monkeypatch.setattr(
        gate,
        "_load",
        lambda *_args, **_kwargs: (rows, _manifest(), {"cells": "hash"}),
    )

    with pytest.raises(RuntimeError, match="trace admission authority mismatch"):
        gate.analyze_primary(write=False)


def test_analysis_rejects_manifest_not_bound_to_requested_components(monkeypatch):
    rows = _complete_arm(gate.ADAPTER_ID, primary_passed=True)
    manifest = _manifest()
    manifest.qualification_record_hashes = ((_COMPONENT_KEY, "9" * 64),)
    monkeypatch.setattr(
        gate,
        "_load",
        lambda *_args, **_kwargs: (rows, manifest, {"cells": "hash"}),
    )

    with pytest.raises(RuntimeError, match="qualification record"):
        gate.analyze_primary(write=False)
