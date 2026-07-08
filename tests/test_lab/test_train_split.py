"""Round 4 train/eval sub-split: salt determinism, the dev-only wall, the mixed-pair rule,
and the fail-closed two-salt audit extension. Hermetic (synthetic person_ids; buckets are
derived through the REAL salted functions, never hand-assumed)."""

from types import SimpleNamespace

import pytest

from lab.experiments.lift_analysis import audit_split
from lab.experiments.lift_instances import member_split_bucket
from lab.experiments.train_split import (
    TRAIN_SPLIT_SALT,
    member_train_bucket,
    pair_train_tag,
    train_split_universe,
)

_IDS = [f"ocd-person/{i:06d}" for i in range(2000)]
_DEV = [m for m in _IDS if member_split_bucket(m) == "dev"]
_HOLDOUT = [m for m in _IDS if member_split_bucket(m) == "holdout"]
_TRAIN = [m for m in _DEV if member_train_bucket(m) == "train"]
_EVAL = [m for m in _DEV if member_train_bucket(m) == "eval"]


def _row(pid=None, *, pids=None, split="dev", train_split=None, iid="lift.t:1"):
    params = {"split": split}
    if train_split is not None:
        params["train_split"] = train_split
    if pids is not None:
        params["person_a"], params["person_b"] = pids
    else:
        params["person_id"] = pid
    return {
        "instance_id": iid,
        "template_id": "lift.t",
        "is_refusal": False,
        "params": params,
    }


def _manifest(**params):
    return SimpleNamespace(params=params)


class TestBuckets:
    def test_deterministic_and_both_sides_populated(self):
        assert all(member_train_bucket(m) == member_train_bucket(m) for m in _DEV[:50])
        assert _TRAIN and _EVAL  # 2000 synthetic ids must populate both sides

    def test_ratio_is_roughly_three_of_four(self):
        frac = len(_TRAIN) / len(_DEV)
        assert 0.65 < frac < 0.85  # 75% nominal; wide band, determinism is the real assert

    def test_salt_is_the_round4_pin(self):
        # Moving this string without a new salt addendum doc is the cheat this test catches.
        assert TRAIN_SPLIT_SALT == "round4-trainsplit-2026-07-05"

    def test_non_dev_member_is_a_hard_error_not_a_value(self):
        with pytest.raises(ValueError, match="only within dev"):
            member_train_bucket(_HOLDOUT[0])


class TestPairRule:
    def test_same_side_pairs_take_the_side(self):
        assert pair_train_tag(_TRAIN[0], _TRAIN[1]) == "train"
        assert pair_train_tag(_EVAL[0], _EVAL[1]) == "eval"

    def test_cross_side_pairs_are_mixed_never_claimed(self):
        assert pair_train_tag(_TRAIN[0], _EVAL[0]) == "mixed"
        assert pair_train_tag(_EVAL[0], _TRAIN[0]) == "mixed"


class TestUniverse:
    def test_filters_to_one_side_dropping_holdout_silently(self):
        got = train_split_universe(_IDS[:400], "eval")
        assert got and all(m in _EVAL for m in got)

    def test_rejects_unknown_side(self):
        with pytest.raises(ValueError, match="train_split must be"):
            train_split_universe(_IDS, "dev")


class TestAuditFailClosed:
    """The panel fix: unknown declarations RAISE instead of silently auditing nothing."""

    def test_unknown_split_declaration_raises(self):
        with pytest.raises(RuntimeError, match="UNKNOWN SPLIT DECLARATION"):
            audit_split([_row(_DEV[0])], _manifest(split="dev-train"))

    def test_unknown_train_split_declaration_raises(self):
        with pytest.raises(RuntimeError, match="UNKNOWN TRAIN_SPLIT DECLARATION"):
            audit_split([_row(_DEV[0])], _manifest(split="dev", train_split="corpus"))

    def test_legacy_manifests_still_audit_nothing(self):
        audit_split([_row(_TRAIN[0], split="all")], _manifest(split="all"))
        audit_split([_row(_TRAIN[0], split="all")], _manifest())


class TestParentAuditUnchanged:
    def test_dev_declared_offside_member_still_raises(self):
        with pytest.raises(RuntimeError, match="SPLIT LEAKAGE"):
            audit_split([_row(_HOLDOUT[0], split="dev")], _manifest(split="dev"))


class TestTrainAudit:
    def _m(self, side):
        return _manifest(split="dev", train_split=side)

    def test_agreeing_rows_pass(self):
        rows = [
            _row(_TRAIN[0], train_split="train"),
            _row(pids=(_TRAIN[1], _TRAIN[2]), train_split="train", iid="lift.t:2"),
        ]
        audit_split(rows, self._m("train"))

    def test_eval_member_in_train_run_is_leakage(self):
        with pytest.raises(RuntimeError, match="TRAIN_SPLIT LEAKAGE"):
            audit_split([_row(_EVAL[0], train_split="train")], self._m("train"))

    def test_mixed_pair_in_declared_run_is_leakage_not_a_tag(self):
        row = _row(pids=(_TRAIN[0], _EVAL[0]), train_split="mixed")
        with pytest.raises(RuntimeError, match="TRAIN_SPLIT LEAKAGE"):
            audit_split([row], self._m("train"))

    def test_non_dev_member_in_declared_run_is_leakage(self):
        row = _row(_HOLDOUT[0], split="dev", train_split="train")
        with pytest.raises(RuntimeError):  # parent leakage OR train leakage — either wall fires
            audit_split([row], self._m("train"))

    def test_params_tag_disagreement_is_leakage(self):
        # membership re-derives correctly but the generator tag lies -> still an offender
        with pytest.raises(RuntimeError, match="TRAIN_SPLIT LEAKAGE"):
            audit_split([_row(_TRAIN[0], train_split="eval")], self._m("train"))

    def test_refusal_twins_are_exempt(self):
        row = _row(_EVAL[0], train_split="train")
        row["is_refusal"] = True
        audit_split([row], self._m("train"))


class TestTemplateSlugInCellFiles:
    """r4cal0 regression: two templates sharing kind 'all' under ONE run_id must never share a
    resume prefix (template 2 silently skipped as already-done)."""

    def test_slug_disambiguates(self):
        from types import SimpleNamespace

        from lab.ablation import _template_slug

        brief = [SimpleNamespace(template_id="lift.member_briefing5_118house")]
        ms = [SimpleNamespace(template_id="lift.member_summary_118house")]
        assert _template_slug(brief) != _template_slug(ms)
        assert _template_slug([]) == ""
