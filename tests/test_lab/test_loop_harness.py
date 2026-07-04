"""Round 3 loop machinery: the pinned ITT objective (with the anti-gaming worked example the
plan requires as a test) and the tier-0 replay evaluator. Hermetic."""

import json

from lab.experiments import loop_harness as lh
from lab.harness_frame import MECHANISM_ERROR_TOOL

_GOLD = {"a": 1, "b": 2, "c": 3, "d": 4, "e": 5}


def _row(iid, *, answer, ac, fv=1.0, subtype="success", cost=0.5, refusal=False, traj=None):
    return {
        "instance_id": iid,
        "template_id": "lift.t",
        "is_refusal": refusal,
        "grader": "fields",
        "gold": dict(_GOLD),
        "answer": answer,
        "cost": cost,
        "policy": {"name": "agent", "backend": "agent-sdk", "surface": "ours", "model": "m"},
        "result_subtype": subtype,
        "trajectory": traj or [],
        "verdict": {"subscores": {"answer_correct": ac, "format_valid": fv}},
    }


def _correct(iid="i1", **kw):
    return _row(iid, answer=dict(_GOLD), ac=1.0, **kw)


def _halluc(iid="i2", **kw):
    # 2 of 5 fields right — the partial-credit hallucination shape
    return _row(iid, answer={"a": 1, "b": 2, "c": 9, "d": 9, "e": 9}, ac=0.0, **kw)


def _no_answer(iid="i3", **kw):
    return _row(iid, answer="__no_answer__", ac=None, fv=0.0, **kw)


# --- the objective ------------------------------------------------------------------------------


def test_pooled_itt_counts_no_answer_as_zero_of_n_fields():
    rate, passed, total = lh.pooled_itt([_correct(), _halluc(), _no_answer()])
    assert (passed, total) == (5 + 2 + 0, 15) and rate == 7 / 15


def test_objective_worked_example_destroying_an_answer_never_helps():
    """THE anti-gaming property (panel C3), as the pre-registered worked example: a rejection
    loop that pushes a hallucinating rollout into NO_ANSWER removes 2 correct fields and adds
    nothing — the objective must strictly DROP, so the loop cannot climb by destroying answers."""
    base = [_correct("i1"), _halluc("i2")]
    gamed = [_correct("i1"), _no_answer("i2", subtype="timeout")]
    o_base, o_gamed = lh.objective(base), lh.objective(gamed)
    assert o_gamed["pooled_itt"] < o_base["pooled_itt"]  # 5/10 < 7/10
    assert o_gamed["allpass_itt"] == o_base["allpass_itt"] == 0.5
    assert o_gamed["objective"] < o_base["objective"]
    # and destroying a CORRECT answer is catastrophic, not neutral
    o_worse = lh.objective([_no_answer("i1"), _halluc("i2")])
    assert o_worse["objective"] < o_gamed["objective"]


def test_objective_excludes_apparatus_rows_and_reports_cost_coverage():
    crash = [{"tool": MECHANISM_ERROR_TOOL, "arguments": {}, "result": "<err>"}]
    rows = [
        _correct("i1"),
        _correct("i2", subtype="agent_infra"),  # infra: excluded from N
        _correct("i3", traj=crash),  # mechanism crash: excluded from N
        _halluc("i4", cost=None),  # eligible, but no usable cost
        _row("i5", answer=None, ac=None, refusal=True),  # refusal twin: not answerable
    ]
    o = lh.objective(rows)
    assert o["n_eligible"] == 2  # i1 + i4 only
    assert o["allpass_counts"] == [1, 2] and o["pooled_counts"] == [7, 10]
    assert o["cost_coverage"] == 0.5  # i4 has no cost; the gap is VISIBLE, not silent


def test_objective_cost_term_is_a_tiebreaker():
    cheap = lh.objective([_correct(cost=0.2)])
    pricey = lh.objective([_correct(cost=1.2)])
    assert cheap["objective"] > pricey["objective"]
    assert abs((cheap["objective"] - pricey["objective"]) - lh.LAMBDA_COST) < 1e-12


# --- tier-0 replay -------------------------------------------------------------------------------


def test_tier0_replay_detection_false_fire_coverage_and_net():
    rows = [
        _correct("i1"),  # fires? no
        _correct("i2"),  # fires? None (cannot evaluate)
        _halluc("i3"),  # fires? yes  (detected)
        _halluc("i4"),  # fires? no   (missed)
        _correct("i5"),  # fires? yes  (FALSE fire)
    ]
    fire = {"i1": False, "i2": None, "i3": True, "i4": False, "i5": True}
    art = lh.tier0_replay(
        rows,
        lambda r: fire[r["instance_id"]],
        label="toy",
        bank_pin={"run_id": "x", "sha256": {}},
        predicate_note="test",
    )
    assert art["detection_counts"] == [1, 2, 2]  # 1 fired of 2 evaluable wrong
    assert art["false_fire_counts"] == [1, 2, 3]  # 1 fired of 2 evaluable correct
    assert art["coverage"] == 4 / 5 and art["failure_mass"] == 2 / 5
    assert art["max_plausible_gain"] == 0.5 * (2 / 5)
    assert art["net_upper_bound"] == art["max_plausible_gain"] - 0.5 * (3 / 5)
    assert "UPPER BOUND" in art["caveat"]


def test_pin_bank_hashes_manifest_and_cells(tmp_path):
    cell = tmp_path / "ablation_x_haiku_ours_all_t.jsonl"
    cell.write_text('{"row": 1}\n')
    manifest = {
        "run_id": "x",
        "params": {},
        "rollout_seed": 1,
        "cell_files": [cell.name],
    }
    (tmp_path / "manifest_x.json").write_text(json.dumps(manifest))
    pin = lh.pin_bank("x", runs_dir=tmp_path)
    assert set(pin["sha256"]) == {"manifest_x.json", cell.name}
    cell.write_text('{"row": 2}\n')  # any byte change moves the pin
    assert lh.pin_bank("x", runs_dir=tmp_path)["sha256"][cell.name] != pin["sha256"][cell.name]


# --- analyze_screen (the packaged tier-1 evaluator) ----------------------------------------------


def _arm_row(iid, cfg_hash, *, ac, subtype="success", dc=1.0):
    r = _row(
        iid,
        answer=dict(_GOLD) if ac == 1.0 else {"a": 1, "b": 9, "c": 9, "d": 9, "e": 9},
        ac=ac,
        subtype=subtype,
    )
    r["policy"]["harness_config_hash"] = cfg_hash
    r["verdict"]["subscores"]["decision_correct"] = dc
    return r


def _screen_rows(base_ok, cand_ok, n=20):
    rows = []
    for i in range(n):
        rows.append(_arm_row(f"i{i}", "BH", ac=1.0 if i < base_ok else 0.0))
        rows.append(_arm_row(f"i{i}", "CH", ac=1.0 if i < cand_ok else 0.0))
    return rows


_GUARDS = {"over_refusal_delta_max": 0.10, "completion_delta_min": -0.10}


def _analyze(rows):
    return lh.analyze_screen(
        rows,
        template_id="lift.t",
        model="m",
        baseline_hash="BH",
        candidate_hash="CH",
        min_delta=0.20,
        discordant_floor=8,
        guards=_GUARDS,
    )


def test_analyze_screen_promotes_a_clear_win():
    out = _analyze(_screen_rows(base_ok=4, cand_ok=14))
    assert out["verdict"] == "PROMOTE_CANDIDATE"
    assert out["paired_2x2_cand_vs_base_abcd"] == [4, 10, 0, 6]
    assert out["delta_allpass"] == 0.5 and out["mcnemar_one_sided_p"] < 0.05


def test_analyze_screen_null_when_arms_tie():
    rows = _screen_rows(base_ok=10, cand_ok=10)
    # make discordance symmetric: flip 6 instances in opposite directions
    for r in rows:
        i = int(r["instance_id"][1:])
        ch = r["policy"]["harness_config_hash"]
        if 10 <= i < 13 and ch == "CH":  # cand-only correct x3
            r["verdict"]["subscores"]["answer_correct"] = 1.0
            r["answer"] = dict(_GOLD)
        if 7 <= i < 10 and ch == "CH":  # base-only correct x3
            r["verdict"]["subscores"]["answer_correct"] = 0.0
            r["answer"] = {"a": 1, "b": 9, "c": 9, "d": 9, "e": 9}
    out = _analyze(rows)
    assert out["verdict"] == "FAIL_null" and out["mcnemar_one_sided_p"] > 0.05


def test_analyze_screen_flags_guard_breach_on_a_passing_primary():
    rows = _screen_rows(base_ok=4, cand_ok=14)
    for r in rows:  # candidate arm loses clean finishes (graded answers salvaged)
        if r["policy"]["harness_config_hash"] == "CH" and r["instance_id"] in ("i0", "i1", "i2"):
            r["result_subtype"] = "timeout"
    out = _analyze(rows)
    assert out["verdict"] == "FAIL_guard_breach"
    assert any("completion" in b for b in out["guards"]["breaches"])


def test_analyze_screen_invalidates_on_mechanism_crash():
    rows = _screen_rows(base_ok=4, cand_ok=14)
    rows[3]["trajectory"] = [{"tool": MECHANISM_ERROR_TOOL, "arguments": {}, "result": "<e>"}]
    assert _analyze(rows)["verdict"] == "INVALID_apparatus"
