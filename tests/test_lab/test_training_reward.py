"""REV 4.9 training-reward semantics: the contract-hashed pure core, the un-hashed row adapter,
and the pinned property tie between them over a synthetic population (infra, mechanism-crash,
salvaged-exhaustion, NO_ANSWER, wrong-but-grounded, correct-but-ungrounded). Plus the
tinker_runs pre-launch cost gate. Hermetic."""

import pytest

from lab.experiments.lift_analysis import graded_correct
from lab.experiments.sft_corpus import training_reward_for_row
from lab.experiments.tinker_runs import assert_within_cap, projected_sft_cost_usd
from lab.harness_frame import MECHANISM_ERROR_TOOL
from lab.scoring import training_reward


def _row(*, subtype="success", ac=1.0, fv=1.0, grounded=None, traj=None):
    return {
        "instance_id": "lift.t:1",
        "template_id": "lift.t",
        "is_refusal": False,
        "policy": {"name": "openmodel", "surface": "ours", "model": "m"},
        "result_subtype": subtype,
        "trajectory": traj or [],
        "verdict": {
            "subscores": {"answer_correct": ac, "format_valid": fv, "grounded": grounded}
        },
    }


_CRASH = [{"tool": MECHANISM_ERROR_TOOL, "arguments": {"mechanism": "x"}, "result": "<err>"}]

# the synthetic population the REV 4.9 property tie is pinned over
_POPULATION = [
    _row(ac=1.0, grounded=1.0),  # the ONLY rewarded shape
    _row(ac=1.0, grounded=0.5),  # correct but partially reconciled -> 0 (strict gate)
    _row(ac=1.0, grounded=None),  # correct but unreconcilable -> 0 (None is never evidence)
    _row(ac=0.0, grounded=1.0),  # wrong-but-grounded -> 0
    _row(ac=None, fv=0.0, grounded=None),  # NO_ANSWER -> 0
    _row(subtype="timeout", ac=1.0, grounded=1.0),  # salvaged + grounded -> REWARDED (by grade)
    _row(subtype="error_max_turns", ac=0.0, grounded=0.0),  # salvaged wrong -> 0
    _row(subtype="error_no_submit", ac=None, fv=0.0),  # round-4 subtype, in-population -> 0
    _row(subtype="error_malformed_exhaustion", ac=None, fv=0.0),  # -> 0
    _row(subtype="error_context_overflow", ac=None, fv=0.0),  # -> 0
    _row(subtype="agent_infra", ac=1.0, grounded=1.0),  # apparatus -> EXCLUDED (None)
    _row(subtype="sandbox_infra", ac=1.0, grounded=1.0),  # apparatus -> EXCLUDED (None)
    _row(ac=1.0, grounded=1.0, traj=_CRASH),  # mechanism crash -> EXCLUDED (None)
]


class TestPureCore:
    def test_pinned_semantics(self):
        assert training_reward(1.0, 1.0) == 1
        assert training_reward(1.0, 0.5) == 0  # strict == 1.0
        assert training_reward(0.0, 1.0) == 0
        assert training_reward(None, 1.0) == 0  # None -> 0, both inputs
        assert training_reward(1.0, None) == 0
        assert training_reward(None, None) == 0

    def test_core_is_import_free(self):
        # anti-laundering: the hashed predicate must not delegate to un-hashed modules.
        # STRUCTURAL (ast), not substring — its docstring legitimately says "imports".
        import ast
        import inspect
        import textwrap

        tree = ast.parse(textwrap.dedent(inspect.getsource(training_reward)))
        assert not [n for n in ast.walk(tree) if isinstance(n, ast.Import | ast.ImportFrom)]


class TestRowAdapter:
    def test_property_tie_over_the_population(self):
        # REV 4.9 §2: reward==1 ⟺ graded_correct is True ∧ grounded == 1.0; apparatus ⟺ None.
        for row in _POPULATION:
            got = training_reward_for_row(row)
            gc = graded_correct(row)
            if gc is None:
                assert got is None, f"apparatus row must be EXCLUDED, got {got}"
            else:
                expected = int(
                    gc is True and row["verdict"]["subscores"].get("grounded") == 1.0
                )
                assert got == expected, f"tie broken on {row['result_subtype']}: {got}"

    def test_exactly_two_population_shapes_reward(self):
        rewards = [training_reward_for_row(r) for r in _POPULATION]
        assert rewards.count(1) == 2  # clean correct+grounded AND salvaged correct+grounded
        assert rewards.count(None) == 3  # the three apparatus rows are excluded, never 0


class TestCostGate:
    def test_projection_math(self):
        # 10M corpus tokens x 3 epochs x $0.40/Mtok = $12
        assert projected_sft_cost_usd(
            corpus_tokens=10_000_000, epochs=3, train_per_mtok=0.40
        ) == pytest.approx(12.0)

    def test_gate_halts_before_launch(self):
        with pytest.raises(RuntimeError, match="exceeds the cap"):
            assert_within_cap(61.0, 60.0, what="SFT launch")
        assert_within_cap(59.0, 60.0, what="SFT launch")  # under cap: no raise
