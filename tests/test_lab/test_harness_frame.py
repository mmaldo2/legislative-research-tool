"""Round 3 walled harness frame: HarnessConfig identity (canonical hash), the runtime feedback
leak-guard, and the pre-submit interceptor state machine (one test per pinned state-table cell).
Hermetic — no SDK, no DB."""

import hashlib
from pathlib import Path

import pytest

from lab import harness_frame as hf
from lab.harness_frame import (
    BASELINE,
    MECHANISM_ERROR_TOOL,
    HarnessConfig,
    MechanismSpec,
    canonical_dict,
    config_hash,
    feedback_violation,
    intercept_submit,
    mechanisms_module_hash,
    resolve_validators,
    sanitize_error,
)

# --- MechanismSpec / HarnessConfig construction-time validation --------------------------------


def test_mechanism_spec_make_sorts_params():
    s = MechanismSpec.make("m", zeta=1, alpha="x")
    assert s.params == (("alpha", "x"), ("zeta", 1))


def test_mechanism_spec_rejects_unsorted_or_duplicate_keys():
    with pytest.raises(ValueError, match="unique and sorted"):
        MechanismSpec("m", (("b", 1), ("a", 2)))
    with pytest.raises(ValueError, match="unique and sorted"):
        MechanismSpec("m", (("a", 1), ("a", 2)))


def test_mechanism_spec_rejects_non_scalar_and_nonfinite_params():
    with pytest.raises(TypeError, match="JSON scalars only"):
        MechanismSpec("m", (("a", [1, 2]),))
    with pytest.raises(ValueError, match="NaN/inf"):
        MechanismSpec("m", (("a", float("nan")),))
    # spec must also be hashable at construction (frozen dataclass over scalars)
    assert hash(MechanismSpec.make("m", a=1)) is not None


def test_config_id_charset_and_max_rejections_validated():
    with pytest.raises(ValueError, match=r"\[a-z0-9-\]"):
        HarnessConfig(config_id="Bad_ID")
    with pytest.raises(ValueError, match="max_rejections"):
        HarnessConfig(config_id="ok", max_rejections=-1)


# --- hash identity ------------------------------------------------------------------------------


def test_config_hash_is_order_insensitive_and_excludes_config_id():
    a = HarnessConfig("name-a", (MechanismSpec.make("m", b=2, a=1),))
    b = HarnessConfig("name-b", (MechanismSpec(name="m", params=(("a", 1), ("b", 2))),))
    assert config_hash(a) == config_hash(b)  # same semantics, different id + authoring order
    c = HarnessConfig("name-a", (MechanismSpec.make("m", b=2, a=99),))
    assert config_hash(a) != config_hash(c)  # a param change IS a new identity
    assert "config_id" not in canonical_dict(a)


def test_baseline_is_empty_and_hashes_stably():
    assert BASELINE.config_id == "baseline"
    assert BASELINE.pre_submit_validators == ()
    assert BASELINE.max_rejections == 2
    assert config_hash(BASELINE) == config_hash(HarnessConfig(config_id="renamed"))


def test_mechanisms_module_hash_is_the_normalized_file_sha256():
    # NORMALIZED bytes, not raw: the raw-byte comparison was line-ending-fragile (passed only
    # on LF working trees — the exact autocrlf trap the round-3 normalization fix closed;
    # this test itself was the last raw-byte holdout, exposed by the post-PR#56 re-smudge).
    from lab.trace import normalized_file_bytes

    p = Path(hf.__file__).resolve().parent / "harness_mechanisms.py"
    assert mechanisms_module_hash() == hashlib.sha256(normalized_file_bytes(p)).hexdigest()


# --- feedback leak-guard ------------------------------------------------------------------------


def test_feedback_guard_bans_digits_and_forbidden_tokens():
    assert feedback_violation("the losing_side field does not match your records") is None
    assert "digits" in feedback_violation("expected 42")
    assert "forbidden" in feedback_violation("check the MAJORITY side")
    # same token list as the SUBMIT_SCHEMAS leak-guard test — one standard, two surfaces
    assert hf.FORBIDDEN_FEEDBACK_TOKENS == ("min(", "minority", "majority", "same way", "closest")


def test_sanitize_error_masks_digits_and_passes_the_guard():
    msg = sanitize_error(ValueError("expected 220 yea on the majority side"))
    assert feedback_violation(msg) is None  # the crash payload is held to the SAME standard
    assert "ValueError" in msg and "220" not in msg


# --- resolve_validators -------------------------------------------------------------------------


def test_resolve_validators_fails_at_construction_on_unregistered_name():
    cfg = HarnessConfig("bad", (MechanismSpec.make("no-such-mechanism"),))
    with pytest.raises(KeyError, match="no-such-mechanism"):
        resolve_validators(cfg)


def test_resolve_validators_binds_params_through_the_factory(monkeypatch):
    seen = {}

    def factory(threshold=0):
        seen["threshold"] = threshold
        return lambda template_id, args, observations: None

    monkeypatch.setitem(hf.__dict__, "_test_marker", True)  # no-op; registry patched below
    from lab import harness_mechanisms as hm

    monkeypatch.setitem(hm.MECHANISM_REGISTRY, "toy", factory)
    cfg = HarnessConfig("toy-cfg", (MechanismSpec.make("toy", threshold=3),))
    (spec_fn,) = resolve_validators(cfg)
    assert seen["threshold"] == 3 and spec_fn[0].name == "toy"


# --- intercept_submit: the pinned state table ---------------------------------------------------

_SPEC = MechanismSpec.make("t")


def _validators(fn):
    return ((_SPEC, fn),)


def _reject_all(template_id, args, observations):
    return "the submitted fields do not match your own retrieved records; revise and resubmit"


def test_no_validators_accepts_with_no_events():
    assert intercept_submit((), 2, "t", {"x": 1}, [], 0) == (None, [])


def test_budget_exhausted_accepts_without_calling_validator():
    calls = []
    v = _validators(lambda *a: calls.append(a) or "reject")
    assert intercept_submit(v, 2, "t", {"x": 1}, [], 2) == (None, [])
    assert calls == []  # rejections_so_far == max -> unconditional accept


def test_refused_payload_accepted_silently_never_evaluated():
    calls = []
    v = _validators(lambda *a: calls.append(a) or "reject")
    assert intercept_submit(v, 2, "t", {"refused": True}, [], 0) == (None, [])
    assert calls == []


def test_validator_none_accepts():
    v = _validators(lambda template_id, args, observations: None)
    assert intercept_submit(v, 2, "t", {"x": 1}, [], 0) == (None, [])


def test_validator_clean_feedback_rejects():
    feedback, events = intercept_submit(_validators(_reject_all), 2, "t", {"x": 1}, [], 0)
    assert feedback is not None and "revise" in feedback
    assert events == []


def test_validator_leaky_feedback_fails_open_as_mechanism_error():
    v = _validators(lambda t, a, o: "expected 42 on the majority side")  # digits + token
    feedback, events = intercept_submit(v, 2, "t", {"x": 1}, [], 0)
    assert feedback is None  # the leaky string NEVER reaches the agent
    assert len(events) == 1 and events[0]["tool"] == MECHANISM_ERROR_TOOL
    assert feedback_violation(events[0]["result"]) is None  # sanitized payload passes the guard


def test_validator_exception_fails_open_with_sanitized_event():
    def boom(template_id, args, observations):
        raise RuntimeError("recomputed yea=220 nay=210 majority side")

    feedback, events = intercept_submit(_validators(boom), 2, "t", {"x": 1}, [], 0)
    assert feedback is None  # FAIL OPEN: the submit is accepted
    (ev,) = events
    assert ev["tool"] == MECHANISM_ERROR_TOOL and ev["arguments"] == {"mechanism": "t"}
    assert "RuntimeError" in ev["result"] and feedback_violation(ev["result"]) is None


def test_crash_then_reject_accumulates_the_event_before_the_reject():
    def boom(t, a, o):
        raise ValueError("x")

    v = ((MechanismSpec.make("a"), boom), (MechanismSpec.make("b"), _reject_all))
    feedback, events = intercept_submit(v, 2, "t", {"x": 1}, [], 0)
    assert feedback is not None and len(events) == 1  # crash event kept alongside the rejection


# --- budget-aware rejection (iteration 2) --------------------------------------------------------


def test_budget_aware_accepts_without_calling_validator_when_time_is_short():
    calls = []
    v = _validators(lambda *a: calls.append(a) or "reject")
    out = intercept_submit(v, 2, "t", {"x": 1}, [], 0, remaining_s=90.0, min_retry_headroom_s=150.0)
    assert out == (None, []) and calls == []  # no time to act -> accept, don't gamble


def test_budget_aware_inert_without_clock_or_with_zero_headroom():
    v = _validators(_reject_all)
    # no clock (remaining_s=None): fires as before
    assert intercept_submit(v, 2, "t", {"x": 1}, [], 0, None, 150.0)[0] is not None
    # feature off (headroom 0.0): fires even with a nearly-dead clock
    assert intercept_submit(v, 2, "t", {"x": 1}, [], 0, 1.0, 0.0)[0] is not None
    # plenty of time: fires
    assert intercept_submit(v, 2, "t", {"x": 1}, [], 0, 400.0, 150.0)[0] is not None


def test_headroom_field_validated_and_hashed():
    with pytest.raises(ValueError, match="min_retry_headroom_s"):
        HarnessConfig(config_id="ok", min_retry_headroom_s=-1.0)
    with pytest.raises(ValueError, match="min_retry_headroom_s"):
        HarnessConfig(config_id="ok", min_retry_headroom_s=float("nan"))
    a = HarnessConfig("same", min_retry_headroom_s=0.0)
    b = HarnessConfig("same", min_retry_headroom_s=150.0)
    assert config_hash(a) != config_hash(b)  # headroom IS harness semantics
    assert canonical_dict(b)["min_retry_headroom_s"] == 150.0


# --- method scaffolds (iteration-4 slot) ----------------------------------------------------------


def test_method_scaffolds_are_hashed_and_validated():
    a = HarnessConfig("same")
    b = HarnessConfig("same", method_scaffolds=(MechanismSpec.make("s"),))
    assert config_hash(a) != config_hash(b)  # a scaffold IS harness semantics
    assert canonical_dict(b)["method_scaffolds"][0]["name"] == "s"
    with pytest.raises(TypeError, match="MechanismSpec"):
        HarnessConfig("ok", method_scaffolds=("not-a-spec",))


def test_resolve_scaffolds_fails_early_on_unregistered_name():
    cfg = HarnessConfig("x", method_scaffolds=(MechanismSpec.make("no-such-scaffold"),))
    with pytest.raises(KeyError, match="no-such-scaffold"):
        hf.resolve_scaffolds(cfg)


def test_render_scaffolds_concatenates_and_fails_open():
    spec = MechanismSpec.make("s")
    ok = (spec, lambda tid: "recipe text" if tid == "t1" else None)
    boom = (spec, lambda tid: (_ for _ in ()).throw(RuntimeError("count 42")))
    huge = (spec, lambda tid: "x" * (hf._SCAFFOLD_MAX_CHARS + 1))
    text, events = hf.render_scaffolds((ok, boom, huge), "t1")
    assert text == "recipe text"  # crashers and over-length are SKIPPED, never fatal
    assert len(events) == 2 and all(e["tool"] == MECHANISM_ERROR_TOOL for e in events)
    assert all(feedback_violation(e["result"]) is None for e in events)  # sanitized payloads
    text2, _ = hf.render_scaffolds((ok,), "other-template")
    assert text2 == ""  # template-keyed: no scaffold, empty text


def test_round6_pairwise_configs_are_matched_except_static_scaffold():
    plain = canonical_dict(hf.ROUND6_PAIRWISE_RETRY)
    scaffolded = canonical_dict(hf.ROUND6_PAIRWISE_SCAFFOLD_RETRY)
    assert plain["pre_submit_validators"] == scaffolded["pre_submit_validators"]
    assert plain["max_rejections"] == scaffolded["max_rejections"] == 2
    assert plain["min_retry_headroom_s"] == scaffolded["min_retry_headroom_s"] == 150.0
    assert plain["method_scaffolds"] == []
    assert scaffolded["method_scaffolds"] == [
        {"name": "pairwise2_method_recipe", "params": {}}
    ]
    assert config_hash(hf.ROUND6_PAIRWISE_RETRY) == hf.ROUND6_PAIRWISE_RETRY_HASH
    assert (
        config_hash(hf.ROUND6_PAIRWISE_SCAFFOLD_RETRY)
        == hf.ROUND6_PAIRWISE_SCAFFOLD_RETRY_HASH
    )


def test_pairwise2_scaffold_is_static_and_template_scoped():
    resolved = hf.resolve_scaffolds(hf.ROUND6_PAIRWISE_SCAFFOLD_RETRY)
    first, events = hf.render_scaffolds(resolved, "lift.pairwise2_118house")
    second, events2 = hf.render_scaffolds(resolved, "lift.pairwise2_118house")
    unrelated, events3 = hf.render_scaffolds(resolved, "lift.member_briefing5_118house")
    assert first == second
    assert "stable vote-event identifier" in first
    assert "Never align two arrays by position" in first
    assert unrelated == ""
    assert events == events2 == events3 == []
