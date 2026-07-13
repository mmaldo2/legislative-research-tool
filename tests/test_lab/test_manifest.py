"""The RunManifest contract (the writer side of the ablation -> lift_analysis provenance chain)."""

import json
from dataclasses import dataclass

import pytest
from pydantic import ValidationError

from lab.manifest import RunManifest
from lab.qualification.models import ExecutionMode


@dataclass
class _Ctx:
    grading_contract_hash: str
    content_hash: str
    dataset_fingerprint: dict


def test_manifest_roundtrip_and_crash_safe_append(tmp_path):
    m = RunManifest(run_id="r1", params={"n": 6}, rollout_seed=42)
    m.save(tmp_path)  # param block persisted BEFORE any cell (crash-safe)
    # a crash here still leaves an analyzable (empty-cell) manifest
    reloaded = RunManifest.load("r1", tmp_path)
    assert reloaded.cell_files == [] and reloaded.rollout_seed == 42

    m.stamp_hashes(_Ctx("CH", "COH", {"vote_events": 7}), tmp_path)
    (tmp_path / "ablation_r1_a.jsonl").write_text("{}\n")
    m.add_cell(tmp_path / "ablation_r1_a.jsonl", tmp_path)

    final = RunManifest.load("r1", tmp_path)
    assert final.grading_contract_hash == "CH" and final.content_hash == "COH"
    assert final.dataset_fingerprint == {"vote_events": 7}
    assert final.cell_files == ["ablation_r1_a.jsonl"]  # basename only


def test_manifest_load_missing_raises(tmp_path):
    with pytest.raises(FileNotFoundError, match="no manifest"):
        RunManifest.load("absent", tmp_path)


def test_stamp_hashes_idempotent_same_value_restamp(tmp_path):
    """run_matrix re-stamps once per template with the same ctx -- must stay a no-op."""
    m = RunManifest(run_id="r2", params={}, rollout_seed=1)
    ctx = _Ctx("CH", "COH", {"vote_events": 7})
    m.stamp_hashes(ctx, tmp_path)
    m.stamp_hashes(ctx, tmp_path)  # same values: no error
    assert RunManifest.load("r2", tmp_path).grading_contract_hash == "CH"


def test_stamp_hashes_refuses_moved_contract(tmp_path):
    """The v1/v2 --resume footgun: resuming after ANY stamped surface moved must fail fast at
    launch (fresh run_id is the remedy), never mix incomparable cells until analysis."""
    m = RunManifest(run_id="r3", params={}, rollout_seed=1)
    m.stamp_hashes(_Ctx("CH", "COH", {"vote_events": 7}), tmp_path)
    with pytest.raises(RuntimeError, match="grading_contract_hash moved"):
        m.stamp_hashes(_Ctx("CH-MOVED", "COH", {"vote_events": 7}), tmp_path)
    with pytest.raises(RuntimeError, match="dataset_fingerprint moved"):
        m.stamp_hashes(_Ctx("CH", "COH", {"vote_events": 8}), tmp_path)


def test_stamp_hashes_records_module_provenance(tmp_path):
    """module_hashes (lift gold SQL / grounding drafts / solver surface -- all outside both frozen
    hashes) are stamped for provenance; old manifests without the field still load."""
    from lab.manifest import _MODULE_HASH_FILES, module_hashes

    m = RunManifest(run_id="r4", params={}, rollout_seed=1)
    m.stamp_hashes(_Ctx("CH", "COH", {}), tmp_path)
    stamped = RunManifest.load("r4", tmp_path).module_hashes
    assert set(stamped) == set(_MODULE_HASH_FILES) == set(module_hashes())
    assert all(len(v) == 64 for v in stamped.values())
    # back-compat: a pre-round-2R manifest (no module_hashes key) still loads
    raw = RunManifest.path_for("r4", tmp_path).read_text()
    import json as _json

    d = _json.loads(raw)
    d.pop("module_hashes")
    RunManifest.path_for("r5", tmp_path).write_text(_json.dumps({**d, "run_id": "r5"}))
    assert RunManifest.load("r5", tmp_path).module_hashes == {}


def test_manifest_roundtrips_qualification_and_experiment_provenance(tmp_path):
    """Qualification authorization must survive the writer/reader manifest boundary."""
    qualification_hashes = {
        "task:lift.pairwise2_118house@v1": "a" * 64,
        "evaluator:submit-seam@v1": "b" * 64,
    }
    m = RunManifest(
        run_id="qualified-run",
        params={"n": 3},
        rollout_seed=7,
    )
    m.bind_qualification_authority(
        execution_mode=ExecutionMode.PRODUCTION,
        qualification_record_hashes=qualification_hashes,
        experiment_spec_hash="c" * 64,
        resolved_qualification_closure_hash="d" * 64,
        runs_dir=tmp_path,
    )

    loaded = RunManifest.load("qualified-run", tmp_path)
    assert loaded.execution_mode is ExecutionMode.PRODUCTION
    assert dict(loaded.qualification_record_hashes) == qualification_hashes
    assert loaded.experiment_spec_hash == "c" * 64


def test_historical_manifest_omitting_qualification_provenance_has_neutral_defaults(tmp_path):
    """Historical diagnostic replay stays readable without inventing authorization evidence."""
    path = RunManifest.path_for("historical", tmp_path)
    path.write_text(
        '{"run_id":"historical","params":{},"rollout_seed":1}\n',
        encoding="utf-8",
    )

    loaded = RunManifest.load("historical", tmp_path)
    assert loaded.execution_mode is None
    assert loaded.qualification_record_hashes == ()
    assert loaded.experiment_spec_hash is None


@pytest.mark.parametrize(
    "field,value",
    [
        ("experiment_spec_hash", "too-short"),
        ("experiment_spec_hash", "g" * 64),
        ("qualification_record_hashes", {"task:t@v1": "abc"}),
        ("qualification_record_hashes", {"task:t@v1": "Z" * 64}),
    ],
)
def test_manifest_rejects_non_sha256_qualification_provenance(field, value):
    kwargs = {
        "run_id": "bad-provenance",
        "params": {},
        "rollout_seed": 1,
        "execution_mode": "production",
        "qualification_record_hashes": {"task:t@v1": "a" * 64},
        "experiment_spec_hash": "b" * 64,
    }
    kwargs[field] = value

    with pytest.raises(ValidationError, match="full lowercase SHA-256"):
        RunManifest(**kwargs)


def test_manifest_rejects_unknown_execution_mode():
    with pytest.raises(ValidationError):
        RunManifest(
            run_id="bad-mode",
            params={},
            rollout_seed=1,
            execution_mode="certified-ish",
        )


def test_manifest_atomic_save_failure_preserves_prior_file(tmp_path, monkeypatch):
    import lab.manifest as manifest_module

    manifest = RunManifest(
        run_id="atomic-qualified-manifest",
        params={"n": 3},
        rollout_seed=7,
        execution_mode=ExecutionMode.QUALIFICATION_ONLY,
    )
    manifest.save(tmp_path)
    path = RunManifest.path_for(manifest.run_id, tmp_path)
    committed = path.read_bytes()
    manifest.cell_files.append("uncommitted-cell.jsonl")

    def fail_atomic_write(_path, _payload):
        raise OSError("injected manifest replace failure")

    monkeypatch.setattr(manifest_module, "atomic_write", fail_atomic_write)
    with pytest.raises(OSError, match="manifest replace failure"):
        manifest.save(tmp_path)

    assert path.read_bytes() == committed
    assert RunManifest.load(manifest.run_id, tmp_path).cell_files == []


def test_manifest_qualification_authority_is_frozen_after_first_binding(tmp_path):
    manifest = RunManifest(run_id="authority-bound", params={}, rollout_seed=1)
    manifest.bind_qualification_authority(
        execution_mode=ExecutionMode.PRODUCTION,
        qualification_record_hashes={"task:t@v1": "a" * 64},
        experiment_spec_hash="b" * 64,
        resolved_qualification_closure_hash="c" * 64,
        runs_dir=tmp_path,
    )
    manifest.bind_qualification_authority(
        execution_mode=ExecutionMode.PRODUCTION,
        qualification_record_hashes={"task:t@v1": "a" * 64},
        experiment_spec_hash="b" * 64,
        resolved_qualification_closure_hash="c" * 64,
        runs_dir=tmp_path,
    )

    with pytest.raises(RuntimeError, match="authority field.*moved"):
        manifest.bind_qualification_authority(
            execution_mode=ExecutionMode.PRODUCTION,
            qualification_record_hashes={"task:t@v1": "d" * 64},
            experiment_spec_hash="b" * 64,
            resolved_qualification_closure_hash="c" * 64,
            runs_dir=tmp_path,
        )


def test_manifest_direct_authority_mutation_is_rejected_on_save(tmp_path):
    manifest = RunManifest(run_id="direct-mutation", params={}, rollout_seed=1)
    manifest.bind_qualification_authority(
        execution_mode=ExecutionMode.PRODUCTION,
        qualification_record_hashes={"task:t@v1": "a" * 64},
        experiment_spec_hash="b" * 64,
        resolved_qualification_closure_hash="c" * 64,
        runs_dir=tmp_path,
    )
    manifest.experiment_spec_hash = "d" * 64

    with pytest.raises(RuntimeError, match="authority moved"):
        manifest.save(tmp_path)


def test_production_manifest_cannot_save_without_complete_authority_binding(tmp_path):
    manifest = RunManifest(
        run_id="incomplete-production",
        params={},
        rollout_seed=1,
        execution_mode=ExecutionMode.PRODUCTION,
    )
    with pytest.raises(RuntimeError, match="lacks.*qualification authority"):
        manifest.save(tmp_path)


@pytest.mark.parametrize("tamper", ["spec", "missing-binding"])
def test_manifest_load_rejects_tampered_production_authority(tmp_path, tamper):
    manifest = RunManifest(run_id="tampered-load", params={}, rollout_seed=1)
    manifest.bind_qualification_authority(
        execution_mode=ExecutionMode.PRODUCTION,
        qualification_record_hashes={"task:t@v1": "a" * 64},
        experiment_spec_hash="b" * 64,
        resolved_qualification_closure_hash="c" * 64,
        runs_dir=tmp_path,
    )
    path = RunManifest.path_for(manifest.run_id, tmp_path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    if tamper == "spec":
        payload["experiment_spec_hash"] = "d" * 64
    else:
        payload["qualification_authority_binding_hash"] = None
    path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(RuntimeError, match="authority"):
        RunManifest.load(manifest.run_id, tmp_path)


def test_manifest_hash_binds_cells_and_auxiliary_artifacts(tmp_path):
    manifest = RunManifest(
        run_id="hash-bound-files",
        params={},
        rollout_seed=1,
        execution_mode=ExecutionMode.QUALIFICATION_ONLY,
    )
    manifest.save(tmp_path)
    cell = tmp_path / "cell.jsonl"
    sidecar = tmp_path / "teacher_stream_hash-bound-files_0.jsonl"
    cell.write_text('{"row":1}\n', encoding="utf-8")
    sidecar.write_text('{"stream":1}\n', encoding="utf-8")
    manifest.add_cell(cell, tmp_path)
    manifest.add_artifact(sidecar, tmp_path)
    RunManifest.load(manifest.run_id, tmp_path)

    sidecar.write_text('{"stream":2}\n', encoding="utf-8")
    with pytest.raises(RuntimeError, match="artifact hash mismatch"):
        RunManifest.load(manifest.run_id, tmp_path)


def test_classify_agent_error_turns_budget_vs_infra():
    from lab.solvers import _classify_agent_error

    # fair-shot non-completions (KEEP -- count against completion)
    assert (
        _classify_agent_error(
            "Claude Code returned an error result: Reached maximum number of turns"
        )
        == "error_max_turns"
    )
    assert _classify_agent_error("exceeded max budget of $3.5") == "error_max_budget"
    # apparatus failures (infra-EXCLUDED) -- incl. the credit-exhaustion "error result: success"
    assert _classify_agent_error("Claude Code returned an error result: success") == "agent_infra"
    assert _classify_agent_error("Connection reset by peer") == "agent_infra"
    assert _classify_agent_error("401 authentication_error") == "agent_infra"
    assert _classify_agent_error("brand-new SDK failure wording") == "agent_error_unclassified"


def test_u6_population_binding_and_first_row_event_are_irreversible(tmp_path):
    from lab.qualification.canonical import canonical_json_bytes
    from lab.qualification.health import FirstRowEvent
    from tests.test_lab.test_qualification_health import _protocol, _row

    row = _row()
    protocol = _protocol(row)
    expected_path = tmp_path / "expected.json"
    expected_path.write_bytes(protocol.canonical_bytes())
    manifest = RunManifest(
        run_id=protocol.run_id,
        params={},
        rollout_seed=7,
        experiment_spec_hash=protocol.experiment_spec_sha256,
    )
    manifest.bind_expected_population(expected_path, tmp_path)
    assert manifest.expected_population_sha256 is not None
    assert not manifest.cell_files
    assert manifest.first_row_event_file is None

    undeclared = tmp_path / "undeclared.jsonl"
    undeclared.write_bytes(canonical_json_bytes(row) + bytes((10,)))
    with pytest.raises(RuntimeError, match="absent from the frozen expected population"):
        manifest.add_cell(undeclared, tmp_path)

    cell = tmp_path / protocol.declared_files[0]
    cell.write_bytes(canonical_json_bytes(row) + bytes((10,)))
    manifest.add_cell(cell, tmp_path)
    event_path = tmp_path / manifest.first_row_event_file
    event_payload = event_path.read_bytes()
    event = FirstRowEvent.model_validate_json(event_payload)
    assert event.expected_row_sha256 == protocol.first_expected_row_sha256
    assert event.row_sha256 != event.expected_row_sha256

    # Re-checkpointing the same durable first row cannot rewrite the irreversible boundary.
    manifest.add_cell(cell, tmp_path)
    assert event_path.read_bytes() == event_payload
    loaded = RunManifest.load(protocol.run_id, tmp_path)
    assert loaded.first_row_event_sha256 == manifest.first_row_event_sha256

    moved = protocol.model_copy(
        update={"multiplicity_policy": "changed after data"}
    )
    moved_path = tmp_path / "moved.json"
    moved_path.write_bytes(moved.canonical_bytes())
    with pytest.raises(RuntimeError, match="expected population moved"):
        manifest.bind_expected_population(moved_path, tmp_path)


def test_model_matches_alias_snapshot_equivalence():
    from lab.solvers import _model_matches

    # the SAME model: a friendly alias and its dated snapshot are equivalent (the API echoes either
    # across a rollout) -- accept in BOTH directions so the drift guard does not false-positive.
    assert _model_matches("claude-haiku-4-5-20251001", "claude-haiku-4-5")
    assert _model_matches("claude-haiku-4-5", "claude-haiku-4-5-20251001")
    assert _model_matches("claude-haiku-4-5", "claude-haiku-4-5")
    # GENUINE drift: a different model shares no alias prefix -> rejected (guard still fires).
    assert not _model_matches("claude-sonnet-4-6", "claude-haiku-4-5")
    assert not _model_matches("claude-sonnet-5-20260615", "claude-sonnet-4-6")
    assert not _model_matches("claude-haiku-4-6", "claude-haiku-4-5")
    # the `-` separator stops a numeric-extension false match.
    assert not _model_matches("claude-haiku-4-50", "claude-haiku-4-5")


def test_usage_tokens_dict_object_and_none():
    from lab.solvers import _usage_tokens

    assert _usage_tokens(None) == (None, None)
    assert _usage_tokens({"input_tokens": 10, "output_tokens": 3}) == (10, 3)

    class _U:
        input_tokens = 5
        output_tokens = 7

    assert _usage_tokens(_U()) == (5, 7)
    # non-int / partial -> None for the bad field, never raises
    assert _usage_tokens({"input_tokens": "x"}) == (None, None)
