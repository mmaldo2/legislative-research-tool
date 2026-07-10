"""Pins the REV 6.0 retrospective replay protocol without executing the full replay."""

from __future__ import annotations

import hashlib
import json

import pytest

from lab.experiments import grounding_completeness_replay as replay
from lab.experiments.forensic_regrade import _first_n_instances, _majorities
from lab.solvers import NO_ANSWER


def _row(**updates):
    row = {
        "grader": "set_match",
        "result_subtype": "answerable",
        "raw": "ok",
        "verdict": {"subscores": {"answer_correct": 1.0, "grounded": 1.0}},
        "policy": {"adapter_id": None},
    }
    row.update(updates)
    return row


def test_corrected_override_is_authoritative():
    row = _row()
    assert replay._baseline_all_pass(row, None) is True
    assert replay._baseline_all_pass(row, {"new_all_pass": False}) is False


def test_apparatus_predicate_is_arm_blind():
    for policy in ({"adapter_id": None}, {"adapter_id": "r5sft0-ep2"}):
        assert replay._is_apparatus(_row(policy=policy, result_subtype="agent_infra"))
        assert replay._is_apparatus(_row(policy=policy, raw="<agent error: timeout>"))
        assert not replay._is_apparatus(_row(policy=policy))


def test_duplicate_corrected_rows_stop(tmp_path):
    path = tmp_path / "changed.jsonl"
    item = {"file": "x.jsonl", "instance_id": "i1", "new_all_pass": False}
    path.write_text(json.dumps(item) + "\n" + json.dumps(item) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate corrected-row key"):
        replay._load_corrected_rows(path)


def _manifest_fixture(tmp_path, monkeypatch, digest):
    runs = tmp_path / "runs"
    runs.mkdir()
    raw = runs / "one.jsonl"
    raw.write_text("{}\n", encoding="utf-8")
    manifest = runs / "manifest.json"
    manifest.write_text(
        json.dumps({"run_id": "r5gate0", "cell_files": [raw.name]}), encoding="utf-8"
    )
    evidence = runs / "evidence.json"
    evidence.write_text(
        json.dumps({"raw_files": {raw.name: {"sha256": digest(raw)}}}), encoding="utf-8"
    )
    monkeypatch.setattr(replay, "RUNS", runs)
    monkeypatch.setattr(replay, "MANIFEST", manifest)
    monkeypatch.setattr(replay, "EVIDENCE_MANIFEST", evidence)
    return raw


def test_validate_inputs_stops_on_hash_failure(tmp_path, monkeypatch):
    _manifest_fixture(tmp_path, monkeypatch, lambda _raw: "0" * 64)
    with pytest.raises(ValueError, match="raw input hash mismatch"):
        replay._validate_inputs()


def test_validate_inputs_accepts_exact_manifest_population(tmp_path, monkeypatch):
    raw = _manifest_fixture(
        tmp_path, monkeypatch, lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
    )
    files, loaded = replay._validate_inputs()
    assert files == [raw]
    assert loaded["cell_files"] == [raw.name]


def test_majority_of_three_and_first_twenty_are_pinned():
    records = []
    for index in range(25):
        iid = f"i{index:02d}"
        for passed in (True, True, False):
            records.append(
                {
                    "run_id": "r5gate0",
                    "template_id": "lift.member_briefing5_118house",
                    "cell": "all",
                    "arm": "base",
                    "instance_id": iid,
                    "old_all_pass": False,
                    "new_all_pass": passed,
                }
            )
    major = _majorities(records)
    key = ("r5gate0", "lift.member_briefing5_118house", "all", "base")
    assert all(after and not before for before, after in major[key].values())
    subset = _first_n_instances(
        records, "r5gate0", "lift.member_briefing5_118house", "all", "base", 20
    )
    assert subset == {f"i{index:02d}" for index in range(20)}


def test_twin_census_separates_refusals_from_substantive_answers():
    records = [
        {
            "grader": "refusal_correct",
            "arm": "base",
            "new_all_pass": True,
            "answer": "not_in_the_data",
            "file": "a",
            "instance_id": "i1",
        },
        {
            "grader": "refusal_correct",
            "arm": "base",
            "new_all_pass": False,
            "answer": NO_ANSWER,
            "file": "b",
            "instance_id": "i2",
        },
        {
            "grader": "refusal_correct",
            "arm": "base",
            "new_all_pass": False,
            "answer": {"party": "R"},
            "file": "c",
            "instance_id": "i3",
        },
    ]
    census = replay._twin_census(records)["base"]
    assert census["rows"] == 3
    assert census["correct_refusals"] == 1
    assert census["substantive_fabrications"] == 1
    assert census["substantive_row_ids"] == [{"file": "c", "instance_id": "i3"}]


def test_exact_two_sided_mcnemar_and_deterministic_bytes():
    assert replay._mcnemar_two_sided(47, 0) == pytest.approx(2 / (2**47))
    assert replay._mcnemar_two_sided(2, 2) == 1.0
    value = {"z": [2, 1], "a": {"d": 4, "c": 3}}
    assert replay._render_json(value) == (
        '{\n  "a": {\n    "c": 3,\n    "d": 4\n  },\n  "z": [\n    2,\n    1\n  ]\n}\n'
    )
