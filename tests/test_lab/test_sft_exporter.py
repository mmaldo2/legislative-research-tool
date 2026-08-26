"""Round 4 SFT exporter: the ExportView wall, selection tallies, stream conversion flags,
and the pinned scan scope. Hermetic (the rendering path is exercised by the live dry-run;
these pin the pure logic)."""

import json
from types import SimpleNamespace

import pytest

from lab.experiments.sft_corpus import (
    ExportView,
    _canonical_jsonl,
    _feedback_segments,
    _load_sidecars,
    _publish_corpus_bundle,
    _publish_immutable,
    _validate_sidecar_mapping,
    export_corpus,
    scan_input_segments,
    select_corpus_rows,
    stream_to_messages,
    training_reward_for_row,
)
from lab.harness_frame import MECHANISM_ERROR_TOOL
from lab.manifest import RunManifest
from lab.qualification.canonical import sha256_bytes
from lab.qualification.models import (
    AnswerDisposition,
    ArtifactRef,
    CoverageAssessment,
    CoverageAssessmentStatus,
    CoverageFailureCode,
    EpisodeOutcome,
    ExecutionMode,
    OutcomeKind,
)
from lab.trace import message_stream_sha256


def _row(iid, *, refusal=False, passed=True, ac=1.0, grounded=1.0, subtype="success", traj=None):
    return {
        "instance_id": iid,
        "template_id": "lift.t",
        "is_refusal": refusal,
        "result_subtype": subtype,
        "trajectory": traj or [],
        "params": {"person_id": "P000123", "split": "dev", "train_split": "train"},
        "gold": {"votes_cast": 541, "losing_side": 31},
        "verdict": {
            "passed": passed,
            "subscores": {"answer_correct": ac, "grounded": grounded, "format_valid": 1.0},
        },
    }


class TestExportView:
    def test_walls_gold_bearing_keys_and_passes_the_rest(self):
        v = ExportView(_row("lift.t:1"))
        assert v["template_id"] == "lift.t"
        for k in ("gold", "params", "verdict", "feedback"):
            with pytest.raises(AssertionError, match="forbidden"):
                v[k]
            with pytest.raises(AssertionError, match="forbidden"):
                v.get(k)


class TestSelection:
    def test_tallies_and_reasons(self):
        rows = [
            _row("lift.t:1"),  # kept: training_reward
            _row("lift.t:2", ac=1.0, grounded=0.5),  # wrong_or_ungrounded (strict gate)
            _row("lift.t:3", ac=0.0, grounded=1.0),  # wrong_or_ungrounded
            _row("lift.t:4", subtype="agent_infra"),  # apparatus
            _row(
                "lift.t:5",
                traj=[{"tool": MECHANISM_ERROR_TOOL, "arguments": {}, "result": "x"}],
            ),  # apparatus (mechanism crash)
            _row("lift.t:r1", refusal=True, passed=True, ac=None, grounded=None),  # kept
            _row("lift.t:r2", refusal=True, passed=False, ac=None, grounded=None),  # failed
        ]
        selected, tallies, needles = select_corpus_rows(rows)
        assert tallies == {
            "answerable_kept": 1,
            "refusal_kept": 1,
            "wrong_or_ungrounded": 2,
            "apparatus_excluded": 2,
            "refusal_failed": 1,
            "mixed_pair": 0,  # round-5 D13: two-member straddle exclusion (none in this set)
        }
        assert selected[("lift.t:1", 0)] == "training_reward"
        assert selected[("lift.t:r1", 0)] == "refusal_correct"
        # needles: serialized gold + params ids (handed to the scan, never rendered)
        assert any("votes_cast" in n for n in needles[("lift.t:1", 0)])
        assert "P000123" in needles[("lift.t:1", 0)]

    def test_reps_get_distinct_ordinals(self):
        rows = [_row("lift.t:1"), _row("lift.t:1")]
        selected, _t, _n = select_corpus_rows(rows)
        assert set(selected) == {("lift.t:1", 0), ("lift.t:1", 1)}

    def test_typed_tool_failure_refusal_is_excluded_even_if_legacy_verdict_passed(self):
        row = _row("lift.t:r-tool", refusal=True, passed=True, ac=None, grounded=None)
        row["outcome"] = EpisodeOutcome(
            kind=OutcomeKind.TOOL_FAILURE,
            code="critical_tool_error",
            answer_disposition=AnswerDisposition.REFUSED,
            claim_excluded=True,
            result_subtype="success",
        ).model_dump(mode="json")
        selected, tallies, _ = select_corpus_rows([row])
        assert not selected
        assert tallies["apparatus_excluded"] == 1
        assert tallies["refusal_kept"] == 0

    def test_serialized_pairwise_coverage_and_model_failure_have_distinct_ownership(self):
        complete = _row("pair:complete")
        complete["template_id"] = "lift.pairwise2_118house"
        complete["outcome"] = EpisodeOutcome(
            kind=OutcomeKind.SUCCESS,
            code="completed",
            answer_disposition=AnswerDisposition.ANSWERED,
            claim_excluded=False,
            result_subtype="success",
        ).model_dump(mode="json")
        complete["coverage_assessment"] = CoverageAssessment(
            certificate_sha256="1" * 64,
            status=CoverageAssessmentStatus.COMPLETE,
            observed_tagged_union_count=2,
            observed_tagged_union_sha256="2" * 64,
            recomputation_evidence_sha256="3" * 64,
        ).model_dump(mode="json")
        assert training_reward_for_row(complete) is None
        selected, _, _ = select_corpus_rows([complete])
        assert not selected

        incomplete = _row("pair:incomplete")
        incomplete["template_id"] = "lift.pairwise2_118house"
        incomplete["outcome"] = EpisodeOutcome(
            kind=OutcomeKind.MODEL_MALFORMATION,
            code="coverage_protocol_failure",
            answer_disposition=AnswerDisposition.ANSWERED,
            claim_excluded=False,
            result_subtype="success",
        ).model_dump(mode="json")
        incomplete["coverage_assessment"] = CoverageAssessment(
            certificate_sha256="1" * 64,
            status=CoverageAssessmentStatus.INCOMPLETE,
            failure_code=CoverageFailureCode.MISSING_QUERY,
            observed_tagged_union_count=0,
        ).model_dump(mode="json")
        assert training_reward_for_row(incomplete) is None
        selected, tallies, _ = select_corpus_rows([incomplete])
        assert not selected
        assert tallies["wrong_or_ungrounded"] == 1
        assert tallies["apparatus_excluded"] == 0


class TestStreamConversion:
    def test_converts_and_flags(self):
        stream = [
            {
                "role": "assistant",
                "content": [
                    {"type": "text", "text": "checking"},
                    {"type": "tool_call", "id": "a", "name": "find_people", "arguments": {"n": 1}},
                ],
            },
            {"role": "tool", "tool_use_id": "a", "content": [{"type": "text", "text": "result"}]},
        ]
        turns, flags = stream_to_messages(stream)
        assert (
            turns[0]["role"] == "assistant"
            and turns[0]["tool_calls"][0]["function"]["name"] == "find_people"
        )
        assert json.loads(turns[0]["tool_calls"][0]["function"]["arguments"]) == {"n": 1}
        assert turns[1] == {"role": "tool", "content": "result"}
        assert flags == {"paste_mode": False, "think_tag": False, "n_assistant": 1}

    def test_paste_mode_and_think_flags(self):
        big = {"code": "x" * 9000}
        stream = [
            {
                "role": "assistant",
                "content": [
                    {"type": "text", "text": "<think>hidden</think>"},
                    {"type": "tool_call", "id": "b", "name": "run_python", "arguments": big},
                ],
            },
        ]
        _turns, flags = stream_to_messages(stream)
        assert flags["paste_mode"] and flags["think_tag"]


class TestScanScope:
    def test_high_entropy_needles_hit_and_low_entropy_skipped(self):
        segs = ["system text", 'the gold is {"losing_side": 31, "votes_cast": 541}']
        needles = ['{"losing_side": 31, "votes_cast": 541}', "31"]  # "31" = low-entropy, skipped
        hits = scan_input_segments(segs, needles)
        assert len(hits) == 1 and hits[0].startswith('{"losing_side"')
        assert scan_input_segments(["clean prompt"], needles) == []


class TestFeedbackSegments:
    def test_only_post_submit_results_are_scanned(self):
        stream = [
            {
                "role": "assistant",
                "content": [
                    {"type": "tool_call", "id": "1", "name": "find_people", "arguments": {}}
                ],
            },
            {"role": "tool", "content": "DATA RESULT (out of scan scope)"},
            {
                "role": "assistant",
                "content": [
                    {"type": "tool_call", "id": "2", "name": "submit_answer", "arguments": {}}
                ],
            },
            {"role": "tool", "content": "the losing_side field does not match your records"},
        ]
        segs = _feedback_segments(stream)
        assert segs == ["the losing_side field does not match your records"]


def test_refusal_twin_ids_are_not_needles():
    # live false-positive (r4teach1): the ms twin PROMPT names the fabricated id by design;
    # id-needles are for injected retrieval identifiers on ANSWERABLE rows only.
    twin = _row("lift.t:refusal:NX-1", refusal=True, passed=True, ac=None, grounded=None)
    twin["params"]["person_id"] = "NX-4420-0000"
    twin["gold"] = "REFUSAL"
    _sel, _t, needles = select_corpus_rows([twin])
    assert not any("NX-4420" in n for n in needles[("lift.t:refusal:NX-1", 0)])


def _sidecar_row(*, run_id="source-run", instance_id="lift.t:1", rep=0, template_id="lift.t"):
    return {
        "run_id": run_id,
        "template_id": template_id,
        "instance_id": instance_id,
        "rep": rep,
        "message_stream_sha256": message_stream_sha256([]),
        "message_stream": [],
    }


def test_sidecar_loader_rejects_duplicate_semantic_keys(tmp_path):
    path = tmp_path / "teacher_stream_source-run_t.jsonl"
    row = _sidecar_row()
    path.write_text(json.dumps(row) + "\n" + json.dumps(row) + "\n", encoding="utf-8")

    with pytest.raises(RuntimeError, match="duplicate sidecar key"):
        _load_sidecars([path], expected_run_id="source-run")


def test_sidecar_loader_rejects_nonfinal_malformed_rows(tmp_path):
    path = tmp_path / "teacher_stream_source-run_t.jsonl"
    path.write_text("not-json\n" + json.dumps(_sidecar_row()) + "\n", encoding="utf-8")

    with pytest.raises(RuntimeError, match="malformed sidecar row"):
        _load_sidecars([path], expected_run_id="source-run")


def test_sidecar_loader_tolerates_only_a_torn_final_tail(tmp_path):
    path = tmp_path / "teacher_stream_source-run_t.jsonl"
    path.write_text(json.dumps(_sidecar_row()) + '\n{"run_id":', encoding="utf-8")

    loaded = _load_sidecars([path], expected_run_id="source-run")

    assert set(loaded) == {("lift.t:1", 0)}


@pytest.mark.parametrize(
    ("updates", "message"),
    [
        ({"run_id": "other-run"}, "run_id"),
        ({"template_id": ""}, "template_id"),
        ({"rep": True}, "rep"),
        ({"message_stream": {}}, "message_stream"),
    ],
)
def test_sidecar_loader_rejects_invalid_authority_and_shape(tmp_path, updates, message):
    path = tmp_path / "teacher_stream_source-run_t.jsonl"
    row = {**_sidecar_row(), **updates}
    path.write_text(json.dumps(row) + "\n", encoding="utf-8")

    with pytest.raises(RuntimeError, match=message):
        _load_sidecars([path], expected_run_id="source-run")


def test_sidecar_mapping_rejects_extra_and_cross_template_rows():
    key = ("lift.t:1", 0)
    trace = {
        key: {
            "template_id": "lift.t",
            "message_stream_sha256": message_stream_sha256([]),
        }
    }

    with pytest.raises(RuntimeError, match="no trace row"):
        _validate_sidecar_mapping(
            {("lift.t:extra", 0): _sidecar_row(instance_id="lift.t:extra")}, trace
        )
    with pytest.raises(RuntimeError, match="template_id mismatch"):
        _validate_sidecar_mapping({key: _sidecar_row(template_id="lift.other")}, trace)


def test_bundle_suspension_after_corpus_leaves_no_promotable_manifest(tmp_path):
    corpus = tmp_path / "corpus_run.jsonl"
    manifest = tmp_path / "corpus_manifest_run.json"
    calls = 0

    def revalidate():
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("suspended")

    with pytest.raises(RuntimeError, match="suspended"):
        _publish_corpus_bundle(
            corpus,
            b'{"row":1}\n',
            manifest,
            b'{"authority":"ok"}\n',
            revalidate=revalidate,
        )

    assert corpus.read_bytes() == b'{"row":1}\n'
    assert not manifest.exists()


def test_immutable_publication_is_idempotent_but_rejects_divergence(tmp_path):
    path = tmp_path / "corpus.jsonl"
    _publish_immutable(path, b"complete\n")
    _publish_immutable(path, b"complete\n")
    with pytest.raises(RuntimeError, match="divergent overwrite"):
        _publish_immutable(path, b"different\n")
    assert path.read_bytes() == b"complete\n"


def test_export_corpus_rejects_qualification_only_manifest_before_publication(
    tmp_path, monkeypatch
):
    from lab.qualification import admission

    run_id = "diagnostic-source"
    source = RunManifest(run_id=run_id, params={}, rollout_seed=1)
    source.execution_mode = ExecutionMode.QUALIFICATION_ONLY
    source.save(tmp_path)
    manifest_path = RunManifest.path_for(run_id, tmp_path)
    payload = manifest_path.read_bytes()
    ref = ArtifactRef(
        uri=manifest_path.name,
        sha256=sha256_bytes(payload),
        size_bytes=len(payload),
    )
    decision = SimpleNamespace(
        request=SimpleNamespace(
            run_id=run_id,
            input_artifacts=(ref,),
            execution_mode=ExecutionMode.PRODUCTION,
            experiment_spec_hash="a" * 64,
            output_namespace=tmp_path.name,
        ),
        authorization_digest="b" * 64,
    )
    controller = SimpleNamespace(workspace_root=tmp_path.resolve())
    monkeypatch.setattr(admission, "enforce_admission", lambda *_args, **_kwargs: decision)
    monkeypatch.setattr(admission, "admitted_output_dir", lambda *_args, **_kwargs: tmp_path)

    with pytest.raises(RuntimeError, match="production admission-bound manifest"):
        export_corpus(
            run_id,
            generating_policy={"kind": "teacher", "model": "teacher"},
            out_dir=tmp_path,
            admission_controller=controller,
            admission_decision=decision,
        )

    assert not (tmp_path / f"corpus_{run_id}.jsonl").exists()
    assert not (tmp_path / f"corpus_manifest_{run_id}.json").exists()


def test_training_corpus_jsonl_is_canonical():
    assert _canonical_jsonl([{"z": 1, "a": [2, 3]}]) == b'{"a":[2,3],"z":1}\n'
