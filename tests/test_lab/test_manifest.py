"""The RunManifest contract (the writer side of the ablation -> lift_analysis provenance chain)."""

from dataclasses import dataclass

import pytest

from lab.manifest import RunManifest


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
