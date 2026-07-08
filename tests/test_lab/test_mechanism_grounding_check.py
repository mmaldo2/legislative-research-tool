"""Mechanism #1 (pre_submit_grounding_check): scope-from-own-retrieval on the GENUINE captured
detailed-tool payload, window coherence, feedback discipline, and the shared-core (runtime ==
replay) property. Hermetic — no SDK, no DB."""

import inspect
import json
from pathlib import Path

from lab import harness_mechanisms as hm
from lab.grounding import _RECOMPUTERS, records_from_trajectory
from lab.harness_frame import feedback_violation

FX = Path(__file__).parent / "fixtures" / "grounding"
_TID = "lift.member_briefing5_118house"


def _real_records():
    step = json.loads((FX / "real_detailed_result.json").read_text(encoding="utf-8"))
    return [step], records_from_trajectory([step])


def _true_answer(records):
    params = {"person_id": "B001278", "congress": "118", "chamber": "house"}
    return _RECOMPUTERS[_TID](params, records)


def test_reconciling_answer_accepted_on_the_real_payload():
    traj, records = _real_records()
    answer = _true_answer(records)
    assert set(answer) == {"votes_cast", "losing_side", "suspension_yea", "narrow_wins", "pivotal"}
    check = hm.pre_submit_grounding_check()
    assert check(_TID, dict(answer), traj) is None  # reconciles vs the member's own scope


def test_mismatch_rejects_naming_exactly_the_wrong_fields():
    traj, records = _real_records()
    answer = _true_answer(records)
    wrong = {**answer, "losing_side": answer["losing_side"] + 3, "pivotal": answer["pivotal"] + 1}
    check = hm.pre_submit_grounding_check()
    feedback = check(_TID, wrong, traj)
    assert feedback is not None
    assert "losing_side" in feedback and "pivotal" in feedback
    assert "votes_cast" not in feedback  # matching fields are never named as mismatches
    assert feedback_violation(feedback) is None  # digit-free, token-free, guard-clean
    assert str(answer["losing_side"]) not in feedback  # never the recomputed VALUE


def test_string_int_submission_precoerces_like_grade_time():
    traj, records = _real_records()
    answer = {k: str(v) for k, v in _true_answer(records).items()}
    assert hm.pre_submit_grounding_check()(_TID, answer, traj) is None


def _rec(pid, congress, ev, option, result, yes, no, motion=""):
    return {
        "person_id": pid,
        "congress": congress,
        "chamber": "house",
        "vote_event_id": ev,
        "option": option,
        "result": result,
        "yes_count": yes,
        "no_count": no,
        "motion_text": motion,
    }


def test_window_coherence_two_congress_retrieval_does_not_false_reject(monkeypatch):
    """Panel MAJOR: person-only partitioning would pool a wrong-window exploration into the
    member's scope and reject a CORRECT answer. The window-coherent scope must accept."""
    right = [
        _rec("P1", "118", "e1", "yea", "Passed", 220, 210),
        _rec("P1", "118", "e2", "nay", "Failed", 200, 230),
        _rec("P1", "118", "e3", "yea", "Passed", 216, 214),  # narrow win (margin 2), pivotal
    ]
    noise = [
        _rec("P1", "117", f"x{i}", "yea", "Passed", 300, 100) for i in range(5)
    ]  # adjacent-congress exploration
    records = right + noise
    answer = _RECOMPUTERS[_TID]({"person_id": "P1", "congress": "118", "chamber": "house"}, right)
    assert answer["votes_cast"] == 3  # the RIGHT-window briefing; pooling would count 8
    monkeypatch.setattr(
        hm, "records_from_trajectory", lambda obs: records
    )  # records injected directly
    assert hm.pre_submit_grounding_check()(_TID, dict(answer), []) is None


def test_cannot_evaluate_accepts_silently():
    check = hm.pre_submit_grounding_check()
    assert check(_TID, {"votes_cast": 1}, []) is None  # no observations -> no records
    assert check("lift.unknown_template", {"a": 1}, []) is None  # no recomputer
    assert check(_TID, {"refused": True}, []) is None  # refusal payload -> empty answer
    assert check(_TID, "not-a-dict", []) is None  # malformed -> never evaluated


def test_runtime_and_replay_share_the_same_core(monkeypatch):
    """The tier-0 estimate must attribute to what the interceptor runs: both call sites resolve
    hm.recompute_mismatch by name — patching it swings BOTH."""
    monkeypatch.setattr(hm, "recompute_mismatch", lambda t, a, r: ["losing_side"])
    assert hm.pre_submit_grounding_check()(_TID, {"votes_cast": 1}, []) is not None
    assert hm.replay_would_fire({"template_id": _TID, "answer": {"x": 1}, "trajectory": []}) is True
    monkeypatch.setattr(hm, "recompute_mismatch", lambda t, a, r: [])
    assert hm.pre_submit_grounding_check()(_TID, {"votes_cast": 1}, []) is None
    assert (
        hm.replay_would_fire({"template_id": _TID, "answer": {"x": 1}, "trajectory": []}) is False
    )
    monkeypatch.setattr(hm, "recompute_mismatch", lambda t, a, r: None)
    assert hm.replay_would_fire({"template_id": _TID, "answer": {"x": 1}, "trajectory": []}) is None


def test_replay_non_dict_answer_is_uncoverable():
    assert hm.replay_would_fire({"template_id": _TID, "answer": "__no_answer__"}) is None


def test_mechanism_inputs_are_exactly_the_three_args():
    """The C1 wall as a STRUCTURAL property: the frame calls mechanisms with exactly
    (template_id, args, observations) — there is no parameter through which inst.gold or
    inst.params could enter (mirrors test_build_sandbox_inputs_no_gold_leak; a source-string
    scan was rejected as brittle — docstrings legitimately DISCUSS the wall)."""
    check = hm.pre_submit_grounding_check()
    assert list(inspect.signature(check).parameters) == ["template_id", "args", "observations"]
    assert list(inspect.signature(hm.recompute_mismatch).parameters) == [
        "template_id",
        "answer",
        "records",
    ]


def test_every_registered_validator_rejection_is_gold_free():
    """Round 4 (panel): rejection feedback becomes TRAINING DATA (retained retry events), so the
    'cannot leak gold by construction' comment is upgraded to a registry-wide pin — EVERY
    registered validator, fired on a genuine mismatch over the real fixture, must emit feedback
    that passes the leak-guard and contains none of the true per-field values."""
    traj, records = _real_records()
    answer = _true_answer(records)
    wrong = {k: (v + 7 if isinstance(v, int) else v) for k, v in answer.items()}
    for name in hm.MECHANISM_REGISTRY:
        check = hm.MECHANISM_REGISTRY[name]()
        feedback = check(_TID, dict(wrong), traj)
        if feedback is None:  # a validator that cannot evaluate this shape accepts silently
            continue
        assert feedback_violation(feedback) is None, f"{name}: leak-guard violation"
        for v in answer.values():
            assert str(v) not in feedback, f"{name}: recomputed value {v} leaked into feedback"
