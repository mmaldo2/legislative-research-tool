"""Round 3 analysis-side surfaces: the shared graded_correct predicate (subtype-agnostic,
apparatus-excluded), the harness-config cell axis (paired arms never pool), grade-on-answer
row classification, config-fixed _comparisons, and the ablation cell tag. Hermetic."""

from lab import ablation
from lab.experiments import lift_analysis as la
from lab.harness_frame import MECHANISM_ERROR_TOOL, HarnessConfig, MechanismSpec, config_hash


def _row(iid="lift.t:1", *, subtype="success", ac=1.0, fv=1.0, cfg_hash=None, traj=None):
    policy = {"name": "agent", "backend": "agent-sdk", "surface": "ours", "model": "m"}
    if cfg_hash is not None:
        policy["harness_config_hash"] = cfg_hash
    return {
        "instance_id": iid,
        "template_id": "lift.t",
        "is_refusal": False,
        "policy": policy,
        "result_subtype": subtype,
        "trajectory": traj or [],
        "verdict": {"subscores": {"answer_correct": ac, "format_valid": fv}},
    }


_CRASH = [{"tool": MECHANISM_ERROR_TOOL, "arguments": {"mechanism": "x"}, "result": "<err>"}]


# --- graded_correct: THE shared outcome predicate -----------------------------------------------


def test_graded_correct_is_subtype_agnostic_and_apparatus_excluded():
    assert la.graded_correct(_row(subtype="success", ac=1.0)) is True
    assert la.graded_correct(_row(subtype="success", ac=0.0)) is False
    # the salvage semantics: a graded answer on an exhaustion subtype counts BY ITS GRADE
    assert la.graded_correct(_row(subtype="timeout", ac=1.0)) is True
    assert la.graded_correct(_row(subtype="error_max_turns", ac=1.0)) is True
    # pre-round-3 invariance: non-success rows there are NO_ANSWER (ac None) -> False either way
    assert la.graded_correct(_row(subtype="timeout", ac=None, fv=0.0)) is False
    # apparatus exclusions return None, never a score
    assert la.graded_correct(_row(subtype="agent_infra", ac=1.0)) is None
    assert la.graded_correct(_row(subtype="success", ac=1.0, traj=_CRASH)) is None


def test_rep_correct_delegates_to_graded_correct():
    assert la._rep_correct(_row(subtype="timeout", ac=1.0)) is True  # salvaged row counts
    assert la._rep_correct(_row(subtype="success", ac=1.0, traj=_CRASH)) is False  # excluded


def test_mechanism_crash_rows_dropped_from_pairing_like_infra():
    rows = [
        _row("lift.t:1"),
        _row("lift.t:2", traj=_CRASH),  # buggy candidate mechanism -> apparatus, never scored
    ]
    cells = la.pair_by_instance(rows)
    assert set(cells[("lift.t", "m", "ours", None, None)]) == {"lift.t:1"}


# --- the config axis: paired arms never pool ----------------------------------------------------


def test_config_hash_is_a_cell_axis_so_paired_arms_separate():
    rows = [
        _row("lift.t:1", cfg_hash="aaa"),
        _row("lift.t:1", cfg_hash="bbb", ac=0.0),
        _row("lift.t:2", cfg_hash="aaa"),
    ]
    cells = la.pair_by_instance(rows)
    assert set(cells) == {
        ("lift.t", "m", "ours", "aaa", None),
        ("lift.t", "m", "ours", "bbb", None),
    }
    assert set(cells[("lift.t", "m", "ours", "aaa", None)]) == {"lift.t:1", "lift.t:2"}
    # the paired screen reads the two arms via build_2x2 on these separated cells
    out_a = {
        i: la.instance_outcome(r) for i, r in cells[("lift.t", "m", "ours", "aaa", None)].items()
    }
    out_b = {
        i: la.instance_outcome(r) for i, r in cells[("lift.t", "m", "ours", "bbb", None)].items()
    }
    assert la.build_2x2(out_a, out_b, key="itt_correct") == (0, 1, 0, 0)  # common instance only


def test_old_rows_key_at_none_config():
    assert la._cell_key(_row()) == ("lift.t", "m", "ours", None, None)


# --- grade-on-answer row classification ----------------------------------------------------------


def test_classify_row_grades_salvaged_rows_and_keeps_old_errored():
    # salvaged: non-success subtype but a GRADED answer -> buckets by grade
    assert la._classify_row(_row(subtype="timeout", ac=1.0)) == "correct"
    assert la._classify_row(_row(subtype="error_max_turns", ac=0.0)) == "hallucination"
    # pre-round-3: non-success rows are NO_ANSWER (format_valid 0) -> errored, as always
    assert la._classify_row(_row(subtype="timeout", ac=None, fv=0.0)) == "errored"


# --- _comparisons holds the config FIXED within a pair -------------------------------------------


def test_comparisons_pair_within_config_and_old_none_arms_unchanged():
    # pre-round-3 shape: config None everywhere -> exactly the old pairs
    arms_old = {("claude-haiku-4-5", "ours", None, None), ("claude-haiku-4-5", "web", None, None)}
    assert la._comparisons(arms_old) == [
        (
            "lift_SH_vs_ST",
            ("claude-haiku-4-5", "ours", None, None),
            ("claude-haiku-4-5", "web", None, None),
        )
    ]
    # a candidate-config ours arm does NOT pair against a baseline-config web arm
    arms_mixed = {
        ("claude-haiku-4-5", "ours", "cand", None),
        ("claude-haiku-4-5", "web", "base", None),
    }
    assert la._comparisons(arms_mixed) == []


# --- ablation cell tag ---------------------------------------------------------------------------


def test_cell_tag_is_byte_compatible_without_config_and_disambiguates_with():
    assert ablation._cell_tag("haiku", "ours", "all") == "haiku_ours_all"
    cfg = HarnessConfig("psgc-v1", (MechanismSpec.make("m", k=1),))
    tag = ablation._cell_tag("haiku", "ours", "all", cfg)
    assert tag == f"haiku_ours_all_psgc-v1-{config_hash(cfg)[:8]}"
    # same id, different params -> different tag (the hash8 disambiguates)
    cfg2 = HarnessConfig("psgc-v1", (MechanismSpec.make("m", k=2),))
    assert ablation._cell_tag("haiku", "ours", "all", cfg2) != tag
