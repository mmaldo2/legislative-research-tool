"""Round 4 open-model driver: episode-outcome state table, salvage, spend meter, token-fidelity
ledger, structural gold-freedom, and the tinker import boundary. Hermetic — renderer + sampler
are injected fakes; no SDK, no DB, no Docker."""

import asyncio
import json
import sys
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import pytest

import lab.openmodel_driver as omd
from lab.harness_frame import MECHANISM_ERROR_TOOL, MechanismSpec
from lab.openmodel_driver import (
    OpenModelSolver,
    ParsedTurn,
    ProviderSampleResponse,
    ProviderToolResultEvidence,
    ProviderTurnEvidence,
    ProviderTurnEvidenceError,
    SpendCapExceededError,
    SpendMeter,
    build_initial_messages,
    rederive_normalized_message_stream,
)
from lab.qualification import admission as admission_module
from lab.qualification.canonical import sha256_bytes, sha256_digest
from lab.qualification.experiment_spec import DecodingContract, LocalTokenizerAuthority
from lab.qualification.models import ArtifactRef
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
_LOCAL_EPISODE = "test-local-episode"
_REQUEST_ENVELOPE = "a" * 64
_PROVIDER_SEED = 7
_SAMPLING_PARAMS = "b" * 64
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


class TokenRenderer(FakeRenderer):
    """A replayable renderer whose parse result is determined only by sampled token bytes."""

    def __init__(self, turns_by_tokens, tokens_per_message=5):
        super().__init__([], tokens_per_message=tokens_per_message)
        self.turns_by_tokens = dict(turns_by_tokens)

    def parse(self, tokens):
        return self.turns_by_tokens[tuple(tokens)]

    def prompt_tokens(self, messages):
        payload = json.dumps(messages, sort_keys=True, separators=(",", ":")).encode()
        return [len(payload), sum(payload)]


def _sampler(captured=None):
    async def sample_fn(prompt_tokens, max_new):
        if captured is not None:
            captured.append(list(prompt_tokens))
        return ProviderSampleResponse(
            tokens=(1, 2, 3),
            stop_reason="stop",
            provider_seed=_PROVIDER_SEED,
            sampling_params_sha256=_SAMPLING_PARAMS,
            actual_model_identity="Qwen/Qwen3-8B",
            actual_adapter_path=None,
            adapter_binding_sha256=None,
        )

    sample_fn.provider_seed = _PROVIDER_SEED
    sample_fn.sampling_params_sha256 = _SAMPLING_PARAMS

    return sample_fn


def _solver(turns, *, captured=None, **kw):
    fr = FakeRenderer(turns, tokens_per_message=kw.pop("tokens_per_message", 5))
    kw.setdefault("model", "Qwen/Qwen3-8B")
    kw.setdefault("context_limit", 32768)
    kw.setdefault("local_episode_id", _LOCAL_EPISODE)
    kw.setdefault("request_envelope_sha256", _REQUEST_ENVELOPE)
    kw.setdefault("provider_seed", _PROVIDER_SEED)
    return OpenModelSolver(renderer=fr, sample_fn=_sampler(captured), **kw), fr


def _provider_turn(**kwargs):
    kwargs.setdefault("local_episode_id", _LOCAL_EPISODE)
    kwargs.setdefault("request_envelope_sha256", _REQUEST_ENVELOPE)
    kwargs.setdefault("stop_reason", "stop")
    kwargs.setdefault("provider_seed", _PROVIDER_SEED)
    kwargs.setdefault("sampling_params_sha256", _SAMPLING_PARAMS)
    kwargs.setdefault("actual_model_identity", "Qwen/Qwen3-8B")
    kwargs.setdefault("actual_adapter_path", None)
    kwargs.setdefault("adapter_binding_sha256", None)
    return ProviderTurnEvidence.create(**kwargs)


def test_gate2_private_factory_freezes_openmodel_policy(monkeypatch) -> None:
    from lab.qualification.u8b_gate2_execution import Gate2ProviderGuard

    checks = []
    guard = object.__new__(Gate2ProviderGuard)
    guard.revalidate_before_provider = lambda *, local_only=False: checks.append(local_only)

    async def sample_fn(_prompt_tokens, _max_new_tokens):
        raise AssertionError("factory construction must not sample")

    sample_fn.provider_seed = None

    tool_calls = []

    async def tool_dispatcher(name, arguments):
        tool_calls.append((name, arguments))
        return '{"vote_event_id":"e1","records":[]}'

    sample_fn.sampling_params_sha256 = "b" * 64
    meter = SpendMeter(0.22, 0.67, 60.0)
    solver = omd._create_u8b_gate2_openmodel_solver(
        gate2_guard=guard,
        renderer=FakeRenderer([]),
        sample_fn=sample_fn,
        spend_meter=meter,
        spend_reserve_fn=lambda *_args: "reservation",
        spend_commit_fn=lambda *_args: None,
        tool_dispatcher=tool_dispatcher,
    )
    try:
        assert checks == [True]
        assert solver.model == "Qwen/Qwen3.5-4B"
        assert solver.adapter_id == "r4sft0-ep2"
        assert solver.context_limit == 65_536
        assert solver.max_new_tokens == 2_048
        assert solver.max_turns == 20
        assert solver.timeout_s == 600.0
        assert (solver.temperature, solver.top_p) == (0.7, 0.95)
        monkeypatch.setattr(
            "src.database.async_session_factory",
            Mock(side_effect=AssertionError("Gate 2 must not open the live database")),
        )
        observations = []
        result = asyncio.run(
            solver._dispatch_tool("get_vote_event", {"vote_event_id": "e1"}, observations, {})
        )
        assert result == '{"vote_event_id":"e1","records":[]}'
        assert tool_calls == [("get_vote_event", {"vote_event_id": "e1"})]
    finally:
        solver.close()

    with pytest.raises(ValueError, match="tariffs"):
        omd._create_u8b_gate2_openmodel_solver(
            gate2_guard=guard,
            renderer=FakeRenderer([]),
            sample_fn=sample_fn,
            spend_meter=SpendMeter(0.21, 0.67, 60.0),
            spend_reserve_fn=lambda *_args: "reservation",
            spend_commit_fn=lambda *_args: None,
            tool_dispatcher=tool_dispatcher,
        )


def test_gate2_malformed_provider_output_hard_stops() -> None:
    from lab.qualification.u8b_gate2_execution import Gate2ProviderGuard

    guard = object.__new__(Gate2ProviderGuard)
    guard.revalidate_before_provider = lambda *, local_only=False: None

    async def tool_dispatcher(_name, _arguments):
        raise AssertionError("malformed output must stop before tool dispatch")

    malformed_turns = (
        _MALFORMED,
        ParsedTurn(
            text="",
            malformed=True,
            tool_calls=[("get_vote_event", {"vote_event_id": "e1"})],
        ),
    )
    for turn in malformed_turns:
        solver = omd._create_u8b_gate2_openmodel_solver(
            gate2_guard=guard,
            renderer=FakeRenderer([turn]),
            sample_fn=_sampler(),
            spend_meter=SpendMeter(0.22, 0.67, 60.0),
            spend_reserve_fn=lambda *_args: "reservation",
            spend_commit_fn=lambda *_args: None,
            tool_dispatcher=tool_dispatcher,
        )
        try:
            with pytest.raises(RuntimeError, match="malformed Tinker provider output"):
                solver.solve(_Inst())
        finally:
            solver.close()


def test_round4_ablation_constructs_legacy_openmodel_without_round6_authority(tmp_path):
    """Exercise the unchanged Round-4 factory shape, not the receipt-aware test helper."""

    from lab import ablation

    result = ablation._run_cell(
        "qwen35-4b",
        "ours",
        "all",
        [],
        None,
        42,
        tmp_path,
        adapter_path="tinker://historical/round4",
        adapter_id="historical-round4",
    )

    assert result["n"] == 0


def test_round5_corpus_constructs_legacy_adapter_without_round6_authority(monkeypatch):
    """Exercise round5_corpus_run._solver's historical constructor unchanged."""

    from lab.experiments import round5_corpus_run

    monkeypatch.setattr(
        round5_corpus_run,
        "adapter",
        lambda _adapter_id: {
            "base_model": "Qwen/Qwen3.5-4B",
            "tinker_path": "tinker://historical/round5",
        },
    )
    solver = round5_corpus_run._solver(
        "qwen-adapter", admission_controller=None, admission_decision=None
    )
    try:
        assert solver.adapter_path == "tinker://historical/round5"
        assert solver._production_admission is False
    finally:
        solver.close()


def test_provider_reservation_commits_only_after_call_sink_accepts_receipt():
    ordering = []

    def sink(_observation):
        ordering.append("provider_call")

    def commit(reservation_id, sampled_tokens):
        assert reservation_id == "reservation-0"
        assert sampled_tokens == 3
        assert ordering == ["provider_call"]
        ordering.append("commit")

    solver, _renderer = _solver(
        [_SUBMIT],
        provider_call_sink=sink,
        spend_reserve_fn=lambda *_args: "reservation-0",
        spend_commit_fn=commit,
        prefill_per_mtok=0.22,
        sample_per_mtok=0.67,
        pinned_prefill_per_mtok=Decimal("0.22"),
        pinned_sample_per_mtok=Decimal("0.67"),
    )

    solver.solve(_Inst())

    assert ordering == ["provider_call", "commit"]


def test_provider_sink_failure_retains_reservation_without_commit():
    committed = []

    def fail_sink(_observation):
        raise OSError("journal unavailable")

    solver, _renderer = _solver(
        [_SUBMIT],
        provider_call_sink=fail_sink,
        spend_reserve_fn=lambda *_args: "reservation-0",
        spend_commit_fn=lambda *_args: committed.append(True),
        prefill_per_mtok=0.22,
        sample_per_mtok=0.67,
        pinned_prefill_per_mtok=Decimal("0.22"),
        pinned_sample_per_mtok=Decimal("0.67"),
    )

    with pytest.raises(OSError, match="journal unavailable"):
        solver.solve(_Inst())

    assert committed == []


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

    boom.provider_seed = _PROVIDER_SEED
    boom.sampling_params_sha256 = _SAMPLING_PARAMS

    fr = FakeRenderer([_SUBMIT])
    s = OpenModelSolver(
        model="m",
        renderer=fr,
        sample_fn=boom,
        local_episode_id=_LOCAL_EPISODE,
        request_envelope_sha256=_REQUEST_ENVELOPE,
        provider_seed=_PROVIDER_SEED,
    )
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


def test_leaky_validator_feedback_is_retained_for_round6_apparatus_detection():
    """The historical interceptor may fail open, but its exact event must remain detectable."""

    def leaky(_template_id, _args, _observations):
        return "the answer is 42"

    solver, _ = _solver([_SUBMIT])
    solver._validators = ((MechanismSpec.make("leaky_validator"), leaky),)

    assert solver.solve(_Inst()) == _ANSWER
    events = omd.mechanism_error_events(solver.trace_extras["trajectory"])

    assert len(events) == 1
    assert events[0]["tool"] == MECHANISM_ERROR_TOOL
    assert events[0]["arguments"] == {"mechanism": "leaky_validator"}
    assert "feedback contains digits" in events[0]["result"]
    assert solver.trace_extras["trajectory"][-1]["tool"] == "submit_answer"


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
        return ProviderSampleResponse(
            tokens=(9,),
            stop_reason="stop",
            provider_seed=_PROVIDER_SEED,
            sampling_params_sha256=_SAMPLING_PARAMS,
            actual_model_identity="m",
            actual_adapter_path=None,
            adapter_binding_sha256=None,
        )

    sample.provider_seed = _PROVIDER_SEED
    sample.sampling_params_sha256 = _SAMPLING_PARAMS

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
        return ProviderSampleResponse(
            tokens=(1, 2, 3),
            stop_reason="stop",
            provider_seed=_PROVIDER_SEED,
            sampling_params_sha256=_SAMPLING_PARAMS,
            actual_model_identity="m",
            actual_adapter_path=None,
            adapter_binding_sha256=None,
        )

    sampler.provider_seed = _PROVIDER_SEED
    sampler.sampling_params_sha256 = _SAMPLING_PARAMS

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
        local_episode_id=_LOCAL_EPISODE,
        request_envelope_sha256=_REQUEST_ENVELOPE,
        provider_seed=_PROVIDER_SEED,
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


def test_provider_turn_receipts_rederive_exact_multi_turn_stream(monkeypatch):
    async def ok(self, name, args, obs, files):
        obs.append({"tool": name, "arguments": args, "result": "found"})
        return "found"

    samples = iter(([11, 12], [21, 22]))

    async def sampler(prompt_tokens, max_new):
        return ProviderSampleResponse(
            tokens=tuple(next(samples)),
            stop_reason="stop",
            provider_seed=_PROVIDER_SEED,
            sampling_params_sha256=_SAMPLING_PARAMS,
            actual_model_identity="m",
            actual_adapter_path=None,
            adapter_binding_sha256=None,
        )

    sampler.provider_seed = _PROVIDER_SEED
    sampler.sampling_params_sha256 = _SAMPLING_PARAMS

    tool = ParsedTurn(text="lookup", tool_calls=[("find_people", {"name": "X"})])
    renderer = TokenRenderer({(11, 12): tool, (21, 22): _SUBMIT})
    monkeypatch.setattr(OpenModelSolver, "_dispatch_tool", ok)
    solver = OpenModelSolver(
        model="m",
        renderer=renderer,
        sample_fn=sampler,
        local_episode_id=_LOCAL_EPISODE,
        request_envelope_sha256=_REQUEST_ENVELOPE,
        provider_seed=_PROVIDER_SEED,
    )

    assert solver.solve(_Inst()) == _ANSWER
    receipts = tuple(
        ProviderTurnEvidence.model_validate_json(json.dumps(item))
        for item in solver.trace_extras["provider_turns"]
    )
    assert [item.turn_index for item in receipts] == [0, 1]
    assert [item.sampled_tokens for item in receipts] == [(11, 12), (21, 22)]
    assert all(item.prompt_tokens for item in receipts)

    assert (
        rederive_normalized_message_stream(
            renderer,
            receipts,
            initial_messages=solver.trace_extras["provider_initial_messages"],
            expected_turn_count=2,
            expected_message_stream=solver.trace_extras["message_stream"],
        )
        == solver.trace_extras["message_stream"]
    )

    mutated_first = _provider_turn(
        turn_index=0,
        prompt_tokens=receipts[0].prompt_tokens,
        sampled_tokens=receipts[0].sampled_tokens,
        model_visible_tool_results=[
            ProviderToolResultEvidence(kind="tool_result", name="find_people", content="forged")
        ],
    )
    with pytest.raises(ProviderTurnEvidenceError, match="prompt tokens"):
        rederive_normalized_message_stream(
            renderer,
            (mutated_first, receipts[1]),
            initial_messages=solver.trace_extras["provider_initial_messages"],
            expected_turn_count=2,
        )


def test_provider_local_timestamps_allow_same_wall_second_without_moving_backward(monkeypatch):
    frozen = datetime(2026, 7, 14, 12, 0, 0, 123456, tzinfo=UTC)
    monkeypatch.setattr(omd, "_utc_now", lambda: frozen)
    calls = []
    solver, _renderer = _solver(
        [_PROSE, _SUBMIT],
        provider_call_sink=calls.append,
        prefill_per_mtok=0.22,
        sample_per_mtok=0.67,
        pinned_prefill_per_mtok=Decimal("0.22"),
        pinned_sample_per_mtok=Decimal("0.67"),
    )

    assert solver.solve(_Inst()) == _ANSWER
    ordered = [
        calls[0].local_dispatched_at,
        calls[0].local_received_at,
        calls[1].local_dispatched_at,
        calls[1].local_received_at,
    ]
    assert ordered == sorted(ordered)
    assert len(set(ordered)) == 1
    assert all(value == "2026-07-14T12:00:00Z" for value in ordered)


def test_provider_token_or_persisted_stream_mutation_is_loud():
    renderer = TokenRenderer(
        {
            (11,): ParsedTurn(text="first"),
            (12,): ParsedTurn(text="mutated"),
        }
    )
    initial_messages = []
    parse_feedback = ProviderToolResultEvidence(
        kind="parse_error", name="parse_error", content=omd._MALFORMED_FEEDBACK
    )
    receipt = _provider_turn(
        turn_index=0,
        prompt_tokens=renderer.prompt_tokens(initial_messages),
        sampled_tokens=[11],
        model_visible_tool_results=[parse_feedback],
    )
    expected = rederive_normalized_message_stream(
        renderer, (receipt,), initial_messages=initial_messages, expected_turn_count=1
    )

    mutated_tokens = _provider_turn(
        turn_index=0,
        prompt_tokens=renderer.prompt_tokens(initial_messages),
        sampled_tokens=[12],
        model_visible_tool_results=[parse_feedback],
    )
    with pytest.raises(ProviderTurnEvidenceError, match="normalized message stream differs"):
        rederive_normalized_message_stream(
            renderer,
            (mutated_tokens,),
            initial_messages=initial_messages,
            expected_turn_count=1,
            expected_message_stream=expected,
        )

    mutated_stream = [*expected, {"role": "tool", "content": "forged"}]
    with pytest.raises(ProviderTurnEvidenceError, match="normalized message stream differs"):
        rederive_normalized_message_stream(
            renderer,
            (receipt,),
            initial_messages=initial_messages,
            expected_turn_count=1,
            expected_message_stream=mutated_stream,
        )

    mutated_prompt = _provider_turn(
        turn_index=0,
        prompt_tokens=[999],
        sampled_tokens=[11],
        model_visible_tool_results=[parse_feedback],
    )
    with pytest.raises(ProviderTurnEvidenceError, match="prompt tokens"):
        rederive_normalized_message_stream(
            renderer,
            (mutated_prompt,),
            initial_messages=initial_messages,
            expected_turn_count=1,
        )


@pytest.mark.parametrize("mutation", ["omitted", "reordered", "duplicated"])
def test_provider_turn_omission_reorder_or_duplication_is_loud(mutation):
    renderer = TokenRenderer(
        {
            (11,): ParsedTurn(text="first"),
            (21,): ParsedTurn(text="second"),
        }
    )
    initial_messages = []
    parse_feedback = ProviderToolResultEvidence(
        kind="parse_error", name="parse_error", content=omd._MALFORMED_FEEDBACK
    )
    first = _provider_turn(
        turn_index=0,
        prompt_tokens=renderer.prompt_tokens(initial_messages),
        sampled_tokens=[11],
        model_visible_tool_results=[parse_feedback],
    )
    second = _provider_turn(
        turn_index=1,
        prompt_tokens=[0],
        sampled_tokens=[21],
        model_visible_tool_results=[parse_feedback],
    )
    turns = {
        "omitted": (first,),
        "reordered": (second, first),
        "duplicated": (first, first),
    }[mutation]

    with pytest.raises(ProviderTurnEvidenceError, match="provider turn"):
        rederive_normalized_message_stream(
            renderer, turns, initial_messages=initial_messages, expected_turn_count=2
        )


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


def test_offline_renderer_loads_authenticated_windows_snapshot_without_network(
    tmp_path, monkeypatch
):
    repo = tmp_path / "repo"
    snapshot = repo / "tokenizer"
    snapshot.mkdir(parents=True)
    (snapshot / "tokenizer.json").write_bytes(b"{}")
    (snapshot / "tokenizer_config.json").write_bytes(b"{}")
    files = tuple(
        ArtifactRef(
            uri=path.relative_to(repo).as_posix(),
            sha256=sha256_bytes(path.read_bytes()),
            size_bytes=path.stat().st_size,
        )
        for path in sorted(snapshot.iterdir())
    )
    authority = LocalTokenizerAuthority(
        snapshot_path="tokenizer",
        upstream_revision="test-revision",
        files=files,
        directory_fingerprint_sha256=sha256_digest(files),
    )
    loaded = object()
    observed = {}

    from tinker_cookbook import renderers, tokenizer_utils
    from transformers import AutoTokenizer

    def local_only(path, **kwargs):
        observed.update(path=path, **kwargs)
        assert Path(path).drive
        return loaded

    monkeypatch.setattr(AutoTokenizer, "from_pretrained", local_only)
    monkeypatch.setattr(
        tokenizer_utils,
        "get_tokenizer",
        lambda *_args, **_kwargs: pytest.fail("cookbook path loader permits network fallback"),
    )
    monkeypatch.setattr(
        renderers,
        "get_renderer",
        lambda name, tokenizer, **kwargs: (
            observed.update(renderer=name, tokenizer=tokenizer, renderer_kwargs=kwargs) or object()
        ),
    )

    renderer = omd.build_offline_tinker_renderer(
        "Qwen/Qwen3.5-4B",
        tokenizer_authority=authority,
        repository_root=repo,
    )

    assert isinstance(renderer, omd._CookbookRenderer)
    assert observed["path"] == str(snapshot.resolve())
    assert observed["local_files_only"] is True
    assert observed["trust_remote_code"] is False
    assert observed["tokenizer"] is loaded


class _FakeRetryConfig:
    def __init__(self, *, enable_retry_logic):
        self.enable_retry_logic = enable_retry_logic


def test_pinned_tinker_sdk_surface_matches_one_shot_sampler_contract(monkeypatch):
    """Exercise every SDK symbol the paid sampler needs without opening a session."""
    tinker = pytest.importorskip("tinker", reason="requirements-tinker.txt not installed")
    monkeypatch.setattr(
        tinker.ServiceClient,
        "__init__",
        lambda *_args, **_kwargs: pytest.fail("SDK preflight constructed a provider client"),
    )

    omd.validate_tinker_runtime_contract()


class _FakeModelInput:
    @classmethod
    def from_ints(cls, *, tokens):
        return tuple(tokens)


class _FakeSamplingParams:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


class _FakeTinkerHolder:
    def __init__(self):
        self.original_retry_calls = 0

    async def execute_with_retries(self, func, *args, **kwargs):
        self.original_retry_calls += 1
        result = await func(*args, **kwargs)
        if result is None:
            return await func(*args, **kwargs)
        return result


class _FakeTinkerSampling:
    def __init__(
        self, holder, response, *, send_result=object(), hidden_second=False, bypass=False
    ):
        self.holder = holder
        self.response = response
        self.send_result = send_result
        self.hidden_second = hidden_second
        self.bypass = bypass
        self.network_sends = 0
        self.retry_handler = SimpleNamespace(config=SimpleNamespace(enable_retry_logic=False))

    async def _send_asample_request(self, *_args, **_kwargs):
        self.network_sends += 1
        return self.send_result

    async def sample_async(self, **_kwargs):
        if self.bypass:
            return self.response
        await self.holder.execute_with_retries(self._send_asample_request)
        if self.hidden_second:
            await self.holder.execute_with_retries(self._send_asample_request)
        return self.response


class _FakeTinkerService:
    def __init__(self, sampling):
        self.holder = sampling.holder
        self.sampling = sampling
        self.retry_disabled_before_create = False

    def create_sampling_client(self, **_kwargs):
        self.retry_disabled_before_create = "execute_with_retries" in self.holder.__dict__
        return self.sampling


def _fake_tinker_sampler(
    monkeypatch,
    *,
    tokens=(1, 2, 99),
    stop_reason="stop",
    sequences=None,
    send_result=object(),
    hidden_second=False,
    bypass=False,
    max_new_tokens=8,
    temperature=0.0,
    top_p=1.0,
    context_limit=32768,
    stop_token=99,
    provider_seed=7,
    frozen_decoding_authority=None,
    service_call_sink=None,
    side_effect_guard=None,
    allow_seedless_stochastic=False,
):
    if sequences is None:
        sequences = [SimpleNamespace(tokens=list(tokens), stop_reason=stop_reason)]
    response = SimpleNamespace(sequences=sequences)
    holder = _FakeTinkerHolder()
    sampling = _FakeTinkerSampling(
        holder,
        response,
        send_result=send_result,
        hidden_second=hidden_second,
        bypass=bypass,
    )
    service = _FakeTinkerService(sampling)
    fake_tinker = ModuleType("tinker")

    def service_client():
        if service_call_sink is not None:
            service_call_sink.append("constructed")
        return service

    fake_tinker.ServiceClient = service_client
    fake_tinker.types = SimpleNamespace(
        ModelInput=_FakeModelInput,
        SamplingParams=_FakeSamplingParams,
    )
    fake_tinker_lib = ModuleType("tinker.lib")
    fake_retry_handler = ModuleType("tinker.lib.retry_handler")
    fake_retry_handler.RetryConfig = _FakeRetryConfig
    monkeypatch.setitem(sys.modules, "tinker", fake_tinker)
    monkeypatch.setitem(sys.modules, "tinker.lib", fake_tinker_lib)
    monkeypatch.setitem(sys.modules, "tinker.lib.retry_handler", fake_retry_handler)

    class _Inner:
        @staticmethod
        def get_stop_sequences():
            return [stop_token]

    sampler = omd._build_admitted_tinker_sampler(
        "Qwen/Qwen3.5-4B",
        renderer=omd._CookbookRenderer(_Inner()),
        adapter_path=None,
        adapter_binding_sha256=None,
        effective_model_identity="Qwen/Qwen3.5-4B",
        max_new_tokens=max_new_tokens,
        temperature=temperature,
        top_p=top_p,
        context_limit=context_limit,
        provider_seed=provider_seed,
        frozen_decoding_authority=frozen_decoding_authority,
        _side_effect_guard=side_effect_guard,
        _allow_seedless_stochastic=allow_seedless_stochastic,
    )
    return sampler, sampling, holder, service


def test_tinker_production_sampler_is_one_shot_and_preserves_exact_stop_tokens(monkeypatch):
    sampler, sampling, holder, service = _fake_tinker_sampler(monkeypatch)

    result = asyncio.run(sampler([4, 5], 8))

    assert result.tokens == (1, 2, 99)
    assert result.stop_reason == "stop"
    assert sampling.network_sends == 1
    assert holder.original_retry_calls == 0
    assert service.retry_disabled_before_create is True


def test_exact_guard_allows_v3_seedless_stochastic_sampling_without_hidden_retry(monkeypatch):
    guard_calls = []
    sampler, sampling, holder, service = _fake_tinker_sampler(
        monkeypatch,
        temperature=0.7,
        top_p=0.95,
        provider_seed=None,
        side_effect_guard=lambda: guard_calls.append("guard"),
        allow_seedless_stochastic=True,
    )

    result = asyncio.run(sampler([4, 5], 8))

    assert result.provider_seed is None
    assert sampling.network_sends == 1
    assert holder.original_retry_calls == 0
    assert service.retry_disabled_before_create is True
    assert guard_calls == ["guard", "guard", "guard"]


def test_tinker_429_none_requires_fresh_run_without_redispatch(monkeypatch):
    sampler, sampling, holder, _service = _fake_tinker_sampler(monkeypatch, send_result=None)

    with pytest.raises(RuntimeError, match="fresh admitted run"):
        asyncio.run(sampler([4], 8))

    assert sampling.network_sends == 1
    assert holder.original_retry_calls == 0


def test_tinker_hidden_second_send_is_rejected_before_network(monkeypatch):
    sampler, sampling, _holder, _service = _fake_tinker_sampler(monkeypatch, hidden_second=True)

    with pytest.raises(RuntimeError, match="second provider send"):
        asyncio.run(sampler([4], 8))

    assert sampling.network_sends == 1


def test_tinker_response_must_follow_one_observed_send(monkeypatch):
    sampler, sampling, _holder, _service = _fake_tinker_sampler(monkeypatch, bypass=True)

    with pytest.raises(RuntimeError, match="exactly one provider send"):
        asyncio.run(sampler([4], 8))

    assert sampling.network_sends == 0


@pytest.mark.parametrize("sequences", [[], [object(), object()]])
def test_tinker_requires_exactly_one_sequence(monkeypatch, sequences):
    sampler, _sampling, _holder, _service = _fake_tinker_sampler(monkeypatch, sequences=sequences)

    with pytest.raises(RuntimeError, match="exactly one sequence"):
        asyncio.run(sampler([4], 8))


def test_tinker_rejects_unknown_stop_reason(monkeypatch):
    sampler, *_ = _fake_tinker_sampler(monkeypatch, stop_reason="cancelled")

    with pytest.raises(RuntimeError, match="unsupported stop reason"):
        asyncio.run(sampler([4], 8))


@pytest.mark.parametrize(
    ("tokens", "stop_reason", "message"),
    [
        ((1, 2), "stop", "end with exactly one"),
        ((99, 1), "stop", "end with exactly one"),
        ((1, 99, 99), "stop", "end with exactly one"),
        ((1, 99), "length", "must not contain"),
    ],
)
def test_tinker_enforces_pinned_qwen_stop_token_contract(monkeypatch, tokens, stop_reason, message):
    sampler, *_ = _fake_tinker_sampler(monkeypatch, tokens=tokens, stop_reason=stop_reason)

    with pytest.raises(RuntimeError, match=message):
        asyncio.run(sampler([4], 8))


@pytest.mark.parametrize("tokens", [(-1, 99), (True, 99), ("1", 99)])
def test_tinker_rejects_non_exact_nonnegative_integer_tokens(monkeypatch, tokens):
    sampler, *_ = _fake_tinker_sampler(monkeypatch, tokens=tokens)

    with pytest.raises(RuntimeError, match="invalid sampled token ids"):
        asyncio.run(sampler([4], 8))


def test_tinker_rejects_runtime_max_token_mismatch_before_send(monkeypatch):
    sampler, sampling, *_ = _fake_tinker_sampler(monkeypatch)

    with pytest.raises(RuntimeError, match="differs from frozen"):
        asyncio.run(sampler([4], 7))

    assert sampling.network_sends == 0


def test_tinker_emits_exact_verified_frozen_decoding_digest(monkeypatch):
    authority = _frozen_decoding()
    sampler, sampling, _holder, _service = _fake_tinker_sampler(
        monkeypatch,
        tokens=(1, 248046),
        max_new_tokens=2048,
        temperature=0.7,
        top_p=0.95,
        stop_token=248046,
        frozen_decoding_authority=authority,
    )

    result = asyncio.run(sampler([4], 2048))
    expected = sha256_digest(authority.model_dump(mode="json"))

    assert result.tokens == (1, 248046)
    assert result.sampling_params_sha256 == expected
    assert sampler.sampling_params_sha256 == expected
    assert sampling.network_sends == 1


@pytest.mark.parametrize(
    "updates",
    [
        {"max_new_tokens": 2047},
        {"temperature": 0.6},
        {"top_p": 0.9},
        {"context_limit": 32767},
        {"stop_token": 99},
        {"provider_seed": 2**32},
    ],
)
def test_tinker_frozen_decoding_mismatch_fails_before_service_construction(monkeypatch, updates):
    service_calls = []
    kwargs = {
        "max_new_tokens": 2048,
        "temperature": 0.7,
        "top_p": 0.95,
        "context_limit": 32768,
        "stop_token": 248046,
        "provider_seed": 7,
        "frozen_decoding_authority": _frozen_decoding(),
        "service_call_sink": service_calls,
    }
    kwargs.update(updates)

    with pytest.raises(RuntimeError, match="differ from frozen decoding authority"):
        _fake_tinker_sampler(monkeypatch, **kwargs)

    assert service_calls == []


def _production_admission_decision():
    return SimpleNamespace(
        request=SimpleNamespace(
            execution_mode=SimpleNamespace(value="production"),
            purpose=admission_module.AdmissionPurpose.PAID_EVALUATION,
        )
    )


def _frozen_decoding():
    return DecodingContract(stop_sequences_sha256=sha256_digest((248046,)))


def test_round6_production_solver_requires_offline_tool_dispatcher():
    with pytest.raises(ValueError, match="requires the offline tool dispatcher"):
        omd._create_admitted_round6_solver(
            model="Qwen/Qwen3.5-4B",
            admission_controller=object(),
            admission_decision=_production_admission_decision(),
        )


def test_round6_production_solver_requires_frozen_decoding_authority():
    async def dispatcher(_name, _args):
        return "offline"

    with pytest.raises(ValueError, match="requires frozen decoding authority"):
        omd._create_admitted_round6_solver(
            model="Qwen/Qwen3.5-4B",
            admission_controller=object(),
            admission_decision=_production_admission_decision(),
            _production_tool_dispatcher=dispatcher,
        )


def test_round6_production_tools_never_fall_back_to_live_database(monkeypatch):
    calls = []

    async def dispatcher(name, args):
        calls.append((name, args))
        return f"offline:{name}"

    import src.database as database

    monkeypatch.setattr(
        database,
        "async_session_factory",
        lambda: pytest.fail("production attempted a live database fallback"),
    )
    solver = omd._create_admitted_round6_solver(
        model="Qwen/Qwen3-8B",
        admission_controller=object(),
        admission_decision=_production_admission_decision(),
        frozen_decoding_authority=_frozen_decoding(),
        _production_tool_dispatcher=dispatcher,
    )
    observations = []

    assert (
        asyncio.run(solver._dispatch_tool("find_people", {"name": "Smith"}, observations, {}))
        == "offline:find_people"
    )
    assert (
        asyncio.run(
            solver._dispatch_tool(
                "get_member_vote_positions", {"person_id": "p1"}, observations, {}
            )
        )
        == "offline:get_member_vote_positions"
    )
    assert calls == [
        ("find_people", {"name": "Smith"}),
        ("get_member_vote_positions", {"person_id": "p1"}),
    ]


def test_round6_production_tool_failure_is_loud_after_provider_receipt():
    provider_calls = []

    async def failing_dispatcher(_name, _args):
        raise RuntimeError("frozen offline tool failed")

    solver = omd._create_admitted_round6_solver(
        model="Qwen/Qwen3-8B",
        admission_controller=object(),
        admission_decision=_production_admission_decision(),
        frozen_decoding_authority=_frozen_decoding(),
        _production_tool_dispatcher=failing_dispatcher,
        local_episode_id=_LOCAL_EPISODE,
        request_envelope_sha256=_REQUEST_ENVELOPE,
        provider_seed=_PROVIDER_SEED,
        provider_call_sink=provider_calls.append,
        prefill_per_mtok=0.22,
        sample_per_mtok=0.67,
        pinned_prefill_per_mtok=Decimal("0.22"),
        pinned_sample_per_mtok=Decimal("0.67"),
    )
    # The factory prohibits injectable transport. This hermetic test installs the fakes only
    # after verifying production construction, so it can exercise the post-sample tool seam.
    solver._renderer = FakeRenderer(
        [ParsedTurn(text="", tool_calls=[("find_people", {"name": "Smith"})])]
    )
    solver._sample_fn = _sampler()

    with pytest.raises(RuntimeError, match="frozen offline tool failed"):
        solver.solve(_Inst())

    assert len(provider_calls) == 1
    assert provider_calls[0].provider_turn is not None
    assert provider_calls[0].provider_turn.model_visible_tool_results == ()


def test_renderer_parse_failure_is_loud_after_exact_provider_receipt():
    provider_calls = []

    class FailingRenderer(FakeRenderer):
        def parse(self, _tokens):
            raise RuntimeError("authenticated renderer parse failed")

    renderer = FailingRenderer([])
    solver = OpenModelSolver(
        model="Qwen/Qwen3-8B",
        renderer=renderer,
        sample_fn=_sampler(),
        local_episode_id=_LOCAL_EPISODE,
        request_envelope_sha256=_REQUEST_ENVELOPE,
        provider_seed=_PROVIDER_SEED,
        provider_call_sink=provider_calls.append,
        prefill_per_mtok=0.22,
        sample_per_mtok=0.67,
        pinned_prefill_per_mtok=Decimal("0.22"),
        pinned_sample_per_mtok=Decimal("0.67"),
    )

    with pytest.raises(RuntimeError, match="authenticated renderer parse failed"):
        solver.solve(_Inst())

    assert len(provider_calls) == 1
    receipt = provider_calls[0]
    assert receipt.sampled_token_count == 3
    assert receipt.provider_turn is not None
    assert receipt.provider_turn.sampled_tokens == (1, 2, 3)
    assert receipt.provider_turn.model_visible_tool_results == ()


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
