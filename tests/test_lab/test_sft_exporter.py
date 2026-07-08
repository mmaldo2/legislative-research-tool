"""Round 4 SFT exporter: the ExportView wall, selection tallies, stream conversion flags,
and the pinned scan scope. Hermetic (the rendering path is exercised by the live dry-run;
these pin the pure logic)."""

import json

import pytest

from lab.experiments.sft_corpus import (
    ExportView,
    _feedback_segments,
    scan_input_segments,
    select_corpus_rows,
    stream_to_messages,
)
from lab.harness_frame import MECHANISM_ERROR_TOOL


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


class TestStreamConversion:
    def test_converts_and_flags(self):
        stream = [
            {"role": "assistant", "content": [
                {"type": "text", "text": "checking"},
                {"type": "tool_call", "id": "a", "name": "find_people", "arguments": {"n": 1}},
            ]},
            {"role": "tool", "tool_use_id": "a",
             "content": [{"type": "text", "text": "result"}]},
        ]
        turns, flags = stream_to_messages(stream)
        assert turns[0]["role"] == "assistant" and turns[0]["tool_calls"][0]["function"][
            "name"] == "find_people"
        assert json.loads(turns[0]["tool_calls"][0]["function"]["arguments"]) == {"n": 1}
        assert turns[1] == {"role": "tool", "content": "result"}
        assert flags == {"paste_mode": False, "think_tag": False, "n_assistant": 1}

    def test_paste_mode_and_think_flags(self):
        big = {"code": "x" * 9000}
        stream = [
            {"role": "assistant", "content": [
                {"type": "text", "text": "<think>hidden</think>"},
                {"type": "tool_call", "id": "b", "name": "run_python", "arguments": big},
            ]},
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
            {"role": "assistant", "content": [
                {"type": "tool_call", "id": "1", "name": "find_people", "arguments": {}}]},
            {"role": "tool", "content": "DATA RESULT (out of scan scope)"},
            {"role": "assistant", "content": [
                {"type": "tool_call", "id": "2", "name": "submit_answer", "arguments": {}}]},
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
