"""Round 4 open-model driver: episode-outcome state table, salvage, spend meter, token-fidelity
ledger, structural gold-freedom, and the tinker import boundary. Hermetic — renderer + sampler
are injected fakes; no SDK, no DB, no Docker."""

import sys

import pytest

import lab.openmodel_driver as omd
from lab.openmodel_driver import (
    OpenModelSolver,
    ParsedTurn,
    SpendCapExceededError,
    SpendMeter,
    build_initial_messages,
)
from lab.qualification import admission as admission_module
from lab.solvers import NO_ANSWER, SandboxResult

_REAL_ENFORCE_ADMISSION = admission_module.enforce_admission


@pytest.fixture(autouse=True)
def _unit_test_admission_bypass(monkeypatch):
    """Pure driver tests use injected free samplers; paid-boundary tests restore/replace this."""
    monkeypatch.setattr(admission_module, "enforce_admission", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        admission_module,
        "enforce_runtime_component_subset",
        lambda _controller, decision, **_kwargs: decision,
    )

TEMPLATE = "lift.member_briefing5_118house"
_ANSWER = {"votes_cast": 10, "losing_side": 2, "suspension_yea": 3, "narrow_wins": 1, "pivotal": 0}


class _Inst:
    """Instance stand-in whose gold/params RAISE on access — the structural gold-freedom
    sentinel: an episode that completes proves the driver never touched them."""

    instance_id = f"{TEMPLATE}:1"
    template_id = TEMPLATE
    grader = "fields"
    prompt = "Compute the five briefing fields for the named member."
    is_refusal = False

    @property
    def gold(self):
        raise AssertionError("driver touched inst.gold")

    @property
    def params(self):
        raise AssertionError("driver touched inst.params")


class FakeRenderer:
    def __init__(self, turns, tokens_per_message=5):
        self.turns = list(turns)
        self.tpm = tokens_per_message
        self.tools_seen: list[str] | None = None

    def initial_messages(self, system_text, tools):
        self.tools_seen = [t["name"] for t in tools]
        return [{"role": "system", "content": system_text}]

    def prompt_tokens(self, messages):
        return list(range(self.tpm * len(messages)))

    def parse(self, tokens):
        return self.turns.pop(0)

    def tool_result_message(self, name, result):
        return {"role": "tool", "name": name, "content": result}

    def assistant_message(self, turn):
        return {"role": "assistant", "content": turn.text}


def _sampler(captured=None):
    async def sample_fn(prompt_tokens, max_new):
        if captured is not None:
            captured.append(list(prompt_tokens))
        return [1, 2, 3]

    return sample_fn


def _solver(turns, *, captured=None, **kw):
    fr = FakeRenderer(turns, tokens_per_message=kw.pop("tokens_per_message", 5))
    kw.setdefault("model", "Qwen/Qwen3-8B")
    kw.setdefault("context_limit", 32768)
    return OpenModelSolver(renderer=fr, sample_fn=_sampler(captured), **kw), fr


_SUBMIT = ParsedTurn(text="", tool_calls=[("submit_answer", dict(_ANSWER))])
_PROSE = ParsedTurn(text="thinking aloud...")
_MALFORMED = ParsedTurn(text="", malformed=True)


# --- episode-outcome state table ------------------------------------------------------------------


def test_accepted_submit_is_success_and_grades():
    s, fr = _solver([_SUBMIT])
    answer = s.solve(_Inst())
    assert answer == _ANSWER
    assert s.trace_extras["result_subtype"] == "success"  # the pinned literal
    assert any(o["tool"] == "submit_answer" for o in s.trace_extras["trajectory"])
    assert s.history[-1]["result_subtype"] == "success"
    assert "submit_answer" in fr.tools_seen and "run_python" in fr.tools_seen


def test_actionless_prose_streak_is_no_submit():
    s, _ = _solver([_PROSE, _PROSE, _PROSE])
    assert s.solve(_Inst()) == NO_ANSWER
    assert s.trace_extras["result_subtype"] == "error_no_submit"


def test_malformed_streak_is_malformed_exhaustion():
    s, _ = _solver([_MALFORMED, _MALFORMED, _MALFORMED])
    assert s.solve(_Inst()) == NO_ANSWER
    assert s.trace_extras["result_subtype"] == "error_malformed_exhaustion"


def test_mixed_streak_counts_as_malformed():
    s, _ = _solver([_MALFORMED, _PROSE, _PROSE])  # any malformed in the streak -> that label
    s.solve(_Inst())
    assert s.trace_extras["result_subtype"] == "error_malformed_exhaustion"


def test_streak_resets_on_a_real_tool_call(monkeypatch):
    async def ok(self, name, args, obs, files):
        obs.append({"tool": name, "arguments": args, "result": "ok"})
        return "ok"

    monkeypatch.setattr(OpenModelSolver, "_dispatch_tool", ok)
    tool = ParsedTurn(text="", tool_calls=[("find_people", {"name": "X"})])
    s, _ = _solver([_PROSE, _PROSE, tool, _PROSE, _PROSE, _SUBMIT])
    assert s.solve(_Inst()) == _ANSWER
    assert s.trace_extras["result_subtype"] == "success"


def test_turn_budget_exhaustion_is_max_turns(monkeypatch):
    async def ok(self, name, args, obs, files):
        return "ok"

    monkeypatch.setattr(OpenModelSolver, "_dispatch_tool", ok)
    tool = ParsedTurn(text="", tool_calls=[("find_people", {})])
    s, _ = _solver([tool] * 4, max_turns=4)
    assert s.solve(_Inst()) == NO_ANSWER
    assert s.trace_extras["result_subtype"] == "error_max_turns"


def test_context_overflow_is_terminal_never_truncated():
    # 20k tokens/message: the second turn's prompt exceeds the limit -> terminal, no truncation.
    s, _ = _solver([_PROSE, _PROSE, _PROSE], tokens_per_message=20000, max_new_tokens=2048)
    assert s.solve(_Inst()) == NO_ANSWER
    assert s.trace_extras["result_subtype"] == "error_context_overflow"


def test_expired_deadline_is_timeout():
    s, _ = _solver([_SUBMIT], timeout_s=0.0)
    assert s.solve(_Inst()) == NO_ANSWER
    assert s.trace_extras["result_subtype"] == "timeout"


def test_sampler_api_failure_is_agent_infra():
    async def boom(prompt_tokens, max_new):
        raise RuntimeError("429 rate limited")

    fr = FakeRenderer([_SUBMIT])
    s = OpenModelSolver(model="m", renderer=fr, sample_fn=boom)
    assert s.solve(_Inst()) == NO_ANSWER
    assert s.trace_extras["result_subtype"] == "agent_infra"
    assert "<agent error:" in s.trace_extras["raw"]


def test_sandbox_infra_overrides_subtype(monkeypatch):
    async def broken_sandbox(code, *, inputs=None, **kw):
        return SandboxResult(
            "Failed: the sandbox runtime is unavailable.", infra_error="docker_unavailable"
        )

    monkeypatch.setattr(omd, "_exec_sandboxed_python", broken_sandbox)
    run_py = ParsedTurn(text="", tool_calls=[("run_python", {"code": "print(1)"})])
    s, _ = _solver([run_py, _SUBMIT])
    assert s.solve(_Inst()) == _ANSWER  # the answer still maps...
    assert s.trace_extras["result_subtype"] == "sandbox_infra"  # ...but the row is apparatus


# --- salvage + interceptor wiring -----------------------------------------------------------------


def test_rejected_submit_salvages_on_exhaustion(monkeypatch):
    calls = {"n": 0}

    def reject_once(validators, max_rej, template_id, args, obs, n_rej, **kw):
        calls["n"] += 1
        return (
            ("the losing_side field does not match your records", [])
            if calls["n"] == 1
            else (
                None,
                [],
            )
        )

    monkeypatch.setattr(omd, "intercept_submit", reject_once)
    cfg = None  # BASELINE has no validators; force the interceptor path via a truthy sentinel
    s, _ = _solver([_SUBMIT, _PROSE, _PROSE], max_turns=3, harness_config=cfg)
    s._validators = (("sentinel", None),)  # non-empty -> the interceptor branch runs
    assert s.solve(_Inst()) == _ANSWER  # the REJECTED submit is salvaged, never destroyed
    # the rejected submit is a tool-calling turn (streak resets); the 3-turn budget then
    # exhausts -> max_turns, with the salvage carrying the rejected answer through.
    assert s.trace_extras["result_subtype"] == "error_max_turns"


def test_rejection_then_accept_is_success(monkeypatch):
    calls = {"n": 0}

    def reject_once(validators, max_rej, template_id, args, obs, n_rej, **kw):
        calls["n"] += 1
        return ("feedback", []) if calls["n"] == 1 else (None, [])

    monkeypatch.setattr(omd, "intercept_submit", reject_once)
    s, _ = _solver([_SUBMIT, _SUBMIT])
    s._validators = (("sentinel", None),)
    assert s.solve(_Inst()) == _ANSWER
    assert s.trace_extras["result_subtype"] == "success"


# --- spend meter ----------------------------------------------------------------------------------


def test_spend_meter_math_and_cap():
    m = SpendMeter(prefill_per_mtok=0.13, sample_per_mtok=0.40, max_spend_usd=None)
    m.charge(1_000_000, 1_000_000)
    assert m.spent_usd == pytest.approx(0.53)
    capped = SpendMeter(0.13, 0.40, max_spend_usd=0.50)
    with pytest.raises(SpendCapExceededError):
        capped.charge(1_000_000, 1_000_000)

    strict = SpendMeter(0.13, 0.40, max_spend_usd=0.50)
    with pytest.raises(SpendCapExceededError, match="before the paid call"):
        strict.assert_can_sample(1_000_000, 1_000_000)
    assert strict.prefill_tokens == strict.sampled_tokens == 0


def test_solver_uses_shared_arm_meter():
    meter = SpendMeter(0.13, 0.40, max_spend_usd=1.0)
    s, _ = _solver(
        [_SUBMIT],
        prefill_per_mtok=0.13,
        sample_per_mtok=0.40,
        max_spend_usd=1.0,
        spend_meter=meter,
    )
    s.solve(_Inst())
    assert s.meter is meter and meter.spent_usd > 0


def test_one_token_sampling_preflight_is_charged(monkeypatch):
    from lab.qualification import admission

    monkeypatch.setattr(admission, "enforce_admission", lambda *_args, **_kwargs: None)
    import lab.openmodel_driver as omd

    class Renderer:
        def initial_messages(self, _system, _tools):
            return []

        def prompt_tokens(self, _messages):
            return [1, 2, 3]

    async def sample(_prompt, _maximum):
        return [9]

    monkeypatch.setattr(
        omd, "_build_tinker_backend", lambda *_args, **_kwargs: (Renderer(), sample)
    )
    meter = SpendMeter(0.22, 0.67, max_spend_usd=0.01)
    result = omd.preflight_tinker_sampling(model="m", adapter_path="tinker://a", meter=meter)
    assert result["input_tokens"] == 3 and result["output_tokens"] == 1
    assert result["cost_usd"] == pytest.approx((3 * 0.22 + 0.67) / 1_000_000)


def test_sampling_preflight_denial_precedes_backend_build_and_spend(monkeypatch):
    from lab.qualification.admission import AdmissionDeniedError

    monkeypatch.setattr(admission_module, "enforce_admission", _REAL_ENFORCE_ADMISSION)

    calls = {"backend": 0}

    def forbidden_backend(*_args, **_kwargs):
        calls["backend"] += 1
        raise AssertionError("backend must not be built")

    monkeypatch.setattr(omd, "_build_tinker_backend", forbidden_backend)
    meter = SpendMeter(0.22, 0.67, max_spend_usd=0.01)
    with pytest.raises(AdmissionDeniedError, match="admission decision"):
        omd.preflight_tinker_sampling(model="m", adapter_path=None, meter=meter)

    assert calls == {"backend": 0}
    assert meter.spent_usd == 0.0


def test_injected_sampler_revalidates_before_every_turn_and_denial_is_loud(monkeypatch):
    from lab.qualification.admission import AdmissionDeniedError

    guards = 0
    sampled = []

    def enforce(*_args, **_kwargs):
        nonlocal guards
        guards += 1
        if guards == 2:
            raise AdmissionDeniedError("qualification suspended between turns")

    async def sampler(prompt_tokens, max_new_tokens):
        sampled.append((list(prompt_tokens), max_new_tokens))
        return [1, 2, 3]

    monkeypatch.setattr(admission_module, "enforce_admission", enforce)
    renderer = FakeRenderer([_PROSE, _SUBMIT])
    solver = OpenModelSolver(
        model="m",
        renderer=renderer,
        sample_fn=sampler,
        prefill_per_mtok=1.0,
        sample_per_mtok=1.0,
        admission_controller=object(),
        admission_decision=object(),
    )

    with pytest.raises(AdmissionDeniedError, match="suspended between turns"):
        solver.solve(_Inst())

    assert guards == 2
    assert len(sampled) == 1
    assert solver.meter.sampled_tokens == 3


def test_cap_halts_the_solve_loudly():
    s, _ = _solver(
        [_PROSE, _PROSE, _PROSE],
        tokens_per_message=200000,
        context_limit=10_000_000,
        prefill_per_mtok=1.0,
        sample_per_mtok=1.0,
        max_spend_usd=0.000001,
    )
    with pytest.raises(SpendCapExceededError):
        s.solve(_Inst())


def test_cost_lands_in_extras():
    s, _ = _solver([_SUBMIT], prefill_per_mtok=0.13, sample_per_mtok=0.40)
    s.solve(_Inst())
    assert s.trace_extras["cost"] > 0
    assert s.trace_extras["input_tokens"] > 0 and s.trace_extras["output_tokens"] == 3


# --- token fidelity + structure -------------------------------------------------------------------


def test_token_fidelity_ledger_is_identity_with_sent_prompts():
    captured: list[list[int]] = []
    s, _ = _solver([_PROSE, _SUBMIT], captured=captured)
    s.solve(_Inst())
    assert s.verify_token_fidelity(captured)  # identity vs the ModelInput actually sent
    assert len(captured) == 2


def test_gold_freedom_is_structural():
    # _Inst raises on .gold/.params access — a completed episode IS the assertion. Also pin the
    # assembler's signature: keyword-only (prompt, system_prompt, scaffold_text, tools).
    import inspect

    s, _ = _solver([_SUBMIT])
    s.solve(_Inst())
    params = inspect.signature(build_initial_messages).parameters
    assert set(params) == {"renderer", "prompt", "system_prompt", "scaffold_text", "tools"}


def test_policy_is_scalar_attribution_with_adapter_id():
    s, _ = _solver([], adapter_id="sft-r4-001")
    p = s.policy
    assert p["adapter_id"] == "sft-r4-001" and p["backend"] == "tinker"
    assert p["think_policy"] == "disabled"
    assert p["harness_config_hash"] and p["mechanisms_module_hash"]


def test_tinker_import_boundary_holds():
    # THE boundary contract: importing lab.openmodel_driver must succeed with tinker BLOCKED
    # (function-local imports only). Subprocess so other tests' legitimate cookbook imports in
    # this process can't mask a top-level leak.
    import subprocess

    code = (
        "import sys; sys.modules['tinker'] = None; sys.modules['tinker_cookbook'] = None; "
        "import lab.openmodel_driver; print('boundary-ok')"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert out.returncode == 0 and "boundary-ok" in out.stdout, out.stderr[-500:]


def test_args_coerced_to_schema_before_dispatch(monkeypatch):
    # the probe finding: 4B passes congress as an INT where the schema says string; the driver
    # coerces pre-dispatch so the product handler never sees a type mismatch.
    from lab.openmodel_driver import coerce_args_to_schema

    schema = {"properties": {"congress": {"type": "string"}, "limit": {"type": "integer"}}}
    got = coerce_args_to_schema({"congress": 118, "limit": "5", "name": "Smith"}, schema)
    assert got == {"congress": "118", "limit": 5, "name": "Smith"}

    seen = {}

    async def spy(self, name, args, obs, files):
        seen[name] = args
        return "ok"

    monkeypatch.setattr(OpenModelSolver, "_dispatch_tool", spy)
    call = ParsedTurn(text="", tool_calls=[("find_people", {"congress": 118})])
    s, _ = _solver([call, _SUBMIT])
    s.solve(_Inst())
    assert seen["find_people"]["congress"] == "118"


def test_extras_are_per_episode_not_cumulative():
    # smoke finding: the meter is per-solver (the cap must see cumulative spend) but extras
    # must report per-EPISODE deltas — the 40-rollout smoke showed every row after a solver's
    # first carrying inflated tokens/cost (fidelity ok-rate was exactly 2/40 = first-of-solver).
    s, fr = _solver([_SUBMIT, _SUBMIT], prefill_per_mtok=1.0, sample_per_mtok=1.0)
    s.solve(_Inst())
    first = dict(s.trace_extras)
    fr.turns = [_SUBMIT]  # rearm the fake for a second episode on the SAME solver
    s.solve(_Inst())
    second = dict(s.trace_extras)
    assert second["output_tokens"] == first["output_tokens"] == 3  # per-episode, not 6
    assert second["cost"] == pytest.approx(first["cost"])
    assert s.meter.sampled_tokens == 6  # while the CAP still sees the cumulative truth


def test_message_stream_capture_matches_exporter_contract(monkeypatch):
    """Round 5 (plan D10): the driver's message_stream must satisfy the exporter's
    stream_to_messages contract — the SELF-DISTILLATION input shape. Published via _extras
    (every exit path), assistant turns as typed parts, tool results in experienced order."""

    async def ok(self, name, args, obs, files):
        obs.append({"tool": name, "arguments": args, "result": "ok"})
        return "ok"

    monkeypatch.setattr(OpenModelSolver, "_dispatch_tool", ok)
    tool = ParsedTurn(text="let me look", tool_calls=[("find_people", {"name": "X"})])
    s, _ = _solver([tool, _PROSE, _SUBMIT])
    assert s.solve(_Inst()) == _ANSWER

    stream = s.trace_extras["message_stream"]
    from lab.experiments.sft_corpus import stream_to_messages

    turns, flags = stream_to_messages(stream)
    assert flags == {"paste_mode": False, "think_tag": False, "n_assistant": 3}
    # experienced order: tool turn, its result, prose, nudge, submit, ack.
    assert [m["role"] for m in stream] == [
        "assistant",
        "tool",
        "assistant",
        "tool",
        "assistant",
        "tool",
    ]
    first = stream[0]["content"]
    assert first[0] == {"type": "text", "text": "let me look"}
    assert first[1]["type"] == "tool_call" and first[1]["name"] == "find_people"
    assert isinstance(first[1]["arguments"], dict) and first[1]["id"]
    # the exporter-side reconstruction carries the OpenAI-shaped calls with JSON-string args
    assert turns[0]["tool_calls"][0]["function"]["name"] == "find_people"


def test_message_stream_present_on_error_paths():
    """The round-4 SDK bug (clean-exit extras missing the key) must be structurally
    unreachable here: every exit subtype publishes the stream."""
    s, _ = _solver([_PROSE, _PROSE, _PROSE])
    s.solve(_Inst())
    assert s.trace_extras["result_subtype"] == "error_no_submit"
    assert [m["role"] for m in s.trace_extras["message_stream"]] == [
        "assistant",
        "tool",
        "assistant",
        "tool",
        "assistant",
    ]
