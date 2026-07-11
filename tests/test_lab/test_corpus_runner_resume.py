import hashlib
import json
from types import SimpleNamespace

import pytest

from lab.manifest import RunManifest
from lab.qualification.models import ExecutionMode
from lab.qualification.resume import (
    assert_production_resume,
    load_appendable_manifest,
    recover_corpus_append,
)
from lab.trace import message_stream_sha256


def _trace_row(instance_id="item-1", *, admission_digest="d" * 64):
    return {
        "instance_id": instance_id,
        "template_id": "family",
        "tier": "A",
        "params": {},
        "prompt": "prompt",
        "gold": "yes",
        "grader": "exact",
        "is_refusal": False,
        "policy": {"name": "agent"},
        "solver_kind": "agent",
        "answer": "yes",
        "trajectory": [],
        "raw": "yes",
        "verdict": {
            "passed": True,
            "score": 1.0,
            "feedback": "ok",
            "subscores": {"answer_correct": 1.0},
        },
        "seed": 42,
        "grading_contract_hash": "g",
        "content_hash": "c",
        "dataset_fingerprint": {},
        "execution_mode": "production",
        "admission_digest": admission_digest,
        "result_subtype": "success",
        "message_stream_sha256": message_stream_sha256([]),
    }


def _sidecar_row(instance_id="item-1", rep=0):
    trace = json.dumps(_trace_row(instance_id)).encode("utf-8")
    return {
        "run_id": "teacher0",
        "template_id": "family",
        "instance_id": instance_id,
        "rep": rep,
        "result_subtype": "success",
        "passed": True,
        "trace_row_sha256": hashlib.sha256(trace).hexdigest(),
        "message_stream_sha256": message_stream_sha256([]),
        "message_stream": [],
    }


def _manifest(**updates):
    values = {
        "run_id": "teacher0",
        "rollout_seed": 42,
        "params": {"plan": [["task", 30, 2]], "model": "m"},
        "execution_mode": ExecutionMode.PRODUCTION,
        "qualification_authority_binding_hash": "a" * 64,
    }
    values.update(updates)
    return SimpleNamespace(**values)


def test_exact_production_resume_is_accepted():
    assert_production_resume(
        _manifest(),
        run_id="teacher0",
        rollout_seed=42,
        frozen_params={"plan": [["task", 30, 2]], "model": "m"},
    )


@pytest.mark.parametrize(
    ("updates", "message"),
    [
        ({"execution_mode": None}, "production authority"),
        ({"qualification_authority_binding_hash": None}, "production authority"),
        ({"run_id": "other"}, "run_id"),
        ({"rollout_seed": 43}, "seed"),
        ({"params": {"plan": [["task", 31, 2]], "model": "m"}}, "plan"),
        ({"params": {"plan": [["task", 30, 2]]}}, "model"),
    ],
)
def test_resume_rejects_neutral_or_moved_execution(updates, message):
    with pytest.raises(RuntimeError, match=message):
        assert_production_resume(
            _manifest(**updates),
            run_id="teacher0",
            rollout_seed=42,
            frozen_params={"plan": [["task", 30, 2]], "model": "m"},
        )


def _checkpointed_corpus(tmp_path):
    manifest = RunManifest(
        run_id="teacher0",
        params={
            "plan": [["task", 30, 2]],
            "model": "m",
            "expected_rollout_keys": {"family": [["item-1", 0]]},
        },
        rollout_seed=42,
    )
    manifest.bind_qualification_authority(
        execution_mode=ExecutionMode.PRODUCTION,
        qualification_record_hashes={"task:t@v": "b" * 64},
        experiment_spec_hash="c" * 64,
        resolved_qualification_closure_hash="d" * 64,
        runs_dir=tmp_path,
    )
    cell = tmp_path / "teacher_teacher0_family.jsonl"
    sidecar = tmp_path / "teacher_stream_teacher0_family.jsonl"
    cell.write_bytes(b"")
    sidecar.write_bytes(b"")
    manifest.add_cell(cell, tmp_path)
    manifest.add_artifact(sidecar, tmp_path)
    return manifest, cell, sidecar


def test_paired_append_after_manifest_checkpoint_is_recovered_without_rerun(tmp_path):
    _manifest, cell, sidecar = _checkpointed_corpus(tmp_path)
    import json

    cell.write_text(json.dumps(_trace_row()) + "\n", encoding="utf-8")
    sidecar.write_text(json.dumps(_sidecar_row()) + "\n", encoding="utf-8")

    resumed = load_appendable_manifest("teacher0", tmp_path)
    recover_corpus_append(resumed, runs_dir=tmp_path, run_id="teacher0")

    strict = RunManifest.load("teacher0", tmp_path)
    assert dict(strict.cell_file_sizes)[cell.name] > 0
    assert dict(strict.artifact_file_sizes)[sidecar.name] > 0


def test_one_sided_paid_append_fails_loudly_instead_of_discarding_or_rerunning(tmp_path):
    _manifest, cell, _sidecar = _checkpointed_corpus(tmp_path)
    import json

    cell.write_text(json.dumps(_trace_row("paid-but-unpaired")) + "\n", encoding="utf-8")

    resumed = load_appendable_manifest("teacher0", tmp_path)
    with pytest.raises(RuntimeError, match="torn corpus append|do not discard or rerun"):
        recover_corpus_append(resumed, runs_dir=tmp_path, run_id="teacher0")


def test_resume_rejects_prefix_edit_even_when_valid_json_is_appended(tmp_path):
    manifest, cell, sidecar = _checkpointed_corpus(tmp_path)
    import json

    cell.write_text(json.dumps(_trace_row()) + "\n", encoding="utf-8")
    sidecar.write_text(json.dumps(_sidecar_row()) + "\n", encoding="utf-8")
    manifest.add_cell(cell, tmp_path)
    manifest.add_artifact(sidecar, tmp_path)
    cell.write_text(
        json.dumps(_trace_row("item-X")) + "\n" + json.dumps(_trace_row("item-2")) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(RuntimeError, match="edited rather than appended"):
        load_appendable_manifest("teacher0", tmp_path)


def test_spend_wal_append_after_manifest_checkpoint_is_recoverable(tmp_path):
    manifest = RunManifest(run_id="paid0", params={}, rollout_seed=42)
    manifest.bind_qualification_authority(
        execution_mode=ExecutionMode.PRODUCTION,
        qualification_record_hashes={"task:t@v": "b" * 64},
        experiment_spec_hash="c" * 64,
        resolved_qualification_closure_hash="d" * 64,
        runs_dir=tmp_path,
    )
    journal = tmp_path / "spend_paid0_qwen_base.jsonl"
    journal.write_bytes(b"")
    manifest.add_artifact(journal, tmp_path)
    journal.write_text('{"event":"reserve"}\n', encoding="utf-8")

    recovered = load_appendable_manifest(
        "paid0", tmp_path, appendable_artifact_prefixes=("spend_",)
    )

    assert recovered.run_id == "paid0"


def test_resume_rejects_evidence_shaped_minimal_rows(tmp_path):
    import json

    _manifest, cell, sidecar = _checkpointed_corpus(tmp_path)
    cell.write_text('{"instance_id":"item-1"}\n', encoding="utf-8")
    sidecar.write_text(json.dumps(_sidecar_row()) + "\n", encoding="utf-8")
    resumed = load_appendable_manifest("teacher0", tmp_path)
    with pytest.raises(RuntimeError, match="trace row is invalid"):
        recover_corpus_append(resumed, runs_dir=tmp_path, run_id="teacher0")


def test_resume_rejects_wrong_admission_provenance(tmp_path):
    import json

    _manifest, cell, sidecar = _checkpointed_corpus(tmp_path)
    cell.write_text(json.dumps(_trace_row(admission_digest="e" * 64)) + "\n", encoding="utf-8")
    sidecar.write_text(json.dumps(_sidecar_row()) + "\n", encoding="utf-8")
    resumed = load_appendable_manifest("teacher0", tmp_path)
    with pytest.raises(RuntimeError, match="provenance moved"):
        recover_corpus_append(resumed, runs_dir=tmp_path, run_id="teacher0")


def test_resume_rejects_semantically_contradictory_sidecar(tmp_path):
    _manifest, cell, sidecar = _checkpointed_corpus(tmp_path)
    cell.write_text(json.dumps(_trace_row()) + "\n", encoding="utf-8")
    contradictory = {**_sidecar_row(), "passed": False}
    sidecar.write_text(json.dumps(contradictory) + "\n", encoding="utf-8")
    resumed = load_appendable_manifest("teacher0", tmp_path)
    with pytest.raises(RuntimeError, match="trace/sidecar semantics disagree"):
        recover_corpus_append(resumed, runs_dir=tmp_path, run_id="teacher0")


def test_resume_rejects_message_stream_not_bound_to_trace(tmp_path):
    _manifest, cell, sidecar = _checkpointed_corpus(tmp_path)
    cell.write_text(json.dumps(_trace_row()) + "\n", encoding="utf-8")
    moved = {
        **_sidecar_row(),
        "message_stream": [{"role": "assistant", "content": "injected"}],
    }
    sidecar.write_text(json.dumps(moved) + "\n", encoding="utf-8")
    resumed = load_appendable_manifest("teacher0", tmp_path)
    with pytest.raises(RuntimeError, match="trace/sidecar semantics disagree"):
        recover_corpus_append(resumed, runs_dir=tmp_path, run_id="teacher0")
