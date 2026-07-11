"""Round 3 solver surface: three-key harness attribution in policy, the messages-api refusal,
the pre-submit interceptor wired through _sdk_submit, and the answer-preserving exhaustion
semantics (all three exit paths + the append-before-await cancellation-atomicity property).
Mocked SDK per the test_agent_sdk_backend pattern — no live call."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from lab import harness_mechanisms as hm
from lab import solvers
from lab.graders import REFUSAL
from lab.harness import Instance
from lab.harness_frame import (
    BASELINE,
    HarnessConfig,
    MechanismSpec,
    config_hash,
    mechanisms_module_hash,
)
from lab.solvers import NO_ANSWER, _salvage_answer


@pytest.fixture(autouse=True)
def _unit_test_admission_bypass(monkeypatch):
    from lab.qualification import admission

    monkeypatch.setattr(admission, "enforce_admission", lambda *_args, **_kwargs: None)

_MS = "family1.member_summary"


def _inst() -> Instance:
    return Instance(
        instance_id=f"{_MS}:42:115:house:p1",
        template_id=_MS,
        tier="C",
        params={"person_id": "p1", "congress": "115", "chamber": "house"},
        prompt="Across the house roll-call votes of Congress 115, how did X vote?",
        gold={"yea": 10, "nay": 5, "other": 2},
        grader="fields",
        is_refusal=False,
    )


_FEEDBACK = (
    "the yea field does not match your own retrieved records; revise using your existing "
    "tool results and call submit_answer again"
)


def _reject_wrong_yea_factory():
    return lambda template_id, args, observations: None if args.get("yea") == 10 else _FEEDBACK


def _reject_all_factory():
    return lambda template_id, args, observations: _FEEDBACK


def _fake_exec(tool_name, args, db, harness):
    return json.dumps({"status": "recorded"})


def _toy_config(monkeypatch, factory, name="toy", config_id="toy-v1", max_rejections=2):
    monkeypatch.setitem(hm.MECHANISM_REGISTRY, name, factory)
    return HarnessConfig(config_id, (MechanismSpec.make(name),), max_rejections=max_rejections)


def _patch_sdk(monkeypatch, fake_query, sdk_tools):
    def fake_create_server(name, version="1.0.0", tools=None):
        for t in tools or []:
            sdk_tools[t.name] = t
        return {"server": name}

    monkeypatch.setattr("claude_agent_sdk.create_sdk_mcp_server", fake_create_server)
    monkeypatch.setattr("claude_agent_sdk.query", fake_query)
    monkeypatch.setattr("lab.solvers.lab_execute_tool", AsyncMock(side_effect=_fake_exec))


# --- attribution + construction guards ----------------------------------------------------------


def test_policy_is_a_strict_superset_with_three_key_attribution():
    solver = solvers.AgentSolver(backend="agent-sdk")
    p = solver.policy
    # pre-round-3 keys unchanged (old readers keep working)
    assert p["name"] == "agent" and p["backend"] == "agent-sdk" and p["surface"] == "ours"
    assert p["system_prompt_id"] == "lab_family1_v1"
    # the three round-3 attribution keys, BASELINE included (never absent on new rows)
    assert p["harness_config"]["config_id"] == "baseline"
    assert p["harness_config"]["max_rejections"] == 2
    assert p["harness_config_hash"] == config_hash(BASELINE)
    assert p["mechanisms_module_hash"] == mechanisms_module_hash()


def test_messages_api_refuses_non_baseline_config():
    cfg = HarnessConfig("x-cfg", (MechanismSpec.make("anything"),))
    with pytest.raises(ValueError, match="messages-api"):
        solvers.AgentSolver(backend="messages-api", harness_config=cfg)


def test_unregistered_mechanism_fails_at_solver_construction():
    cfg = HarnessConfig("x-cfg", (MechanismSpec.make("never-registered"),))
    with pytest.raises(KeyError, match="never-registered"):
        solvers.AgentSolver(backend="agent-sdk", harness_config=cfg)


def test_baseline_solver_resolves_zero_validators():
    assert solvers.AgentSolver(backend="agent-sdk")._validators == ()


# --- _salvage_answer (the pure answer-preserving projection) ------------------------------------


def test_salvage_accepted_wins_rejected_is_fallback_empty_is_no_answer():
    ok = {"yea": 10, "nay": 5, "other": 2}
    worse = {"yea": 9, "nay": 5, "other": 2}
    assert _salvage_answer([ok], [worse], grader="fields", template_id=_MS) == ok
    assert _salvage_answer([], [worse], grader="fields", template_id=_MS) == worse
    assert _salvage_answer([], [], grader="fields", template_id=_MS) == NO_ANSWER
    assert _salvage_answer([], [{"refused": True}], grader="fields", template_id=_MS) == REFUSAL


# --- interceptor through the real closure --------------------------------------------------------


def test_reject_then_retry_supersedes_and_traces_the_rejection(monkeypatch):
    cfg = _toy_config(monkeypatch, _reject_wrong_yea_factory)
    sdk_tools: dict = {}
    replies: list = []

    async def fake_query(*, prompt, options):
        replies.append(await sdk_tools["submit_answer"].handler({"yea": 9, "nay": 5, "other": 2}))
        replies.append(await sdk_tools["submit_answer"].handler({"yea": 10, "nay": 5, "other": 2}))
        if False:
            yield

    _patch_sdk(monkeypatch, fake_query, sdk_tools)
    solver = solvers.AgentSolver(backend="agent-sdk", harness_config=cfg)
    ans = solver.solve(_inst())
    solver.close()

    assert ans == {"yea": 10, "nay": 5, "other": 2}  # the retry superseded the rejected submit
    assert replies[0]["content"][0]["text"] == _FEEDBACK  # the agent SAW the feedback
    assert "recorded" in replies[1]["content"][0]["text"]  # the retry got the normal ack
    traj = solver.trace_extras["trajectory"]
    submits = [o for o in traj if o["tool"] == "submit_answer"]
    assert len(submits) == 2 and submits[0]["result"] == _FEEDBACK  # rejection is in the trace
    assert solver.trace_extras["result_subtype"] is None  # no ResultMessage in this fake


def test_max_rejections_budget_then_unconditional_accept(monkeypatch):
    cfg = _toy_config(monkeypatch, _reject_all_factory, config_id="always-reject")
    sdk_tools: dict = {}
    replies: list = []

    async def fake_query(*, prompt, options):
        for _ in range(3):  # budget is 2: two rejections, the third accepts unconditionally
            replies.append(
                await sdk_tools["submit_answer"].handler({"yea": 9, "nay": 5, "other": 2})
            )
        if False:
            yield

    _patch_sdk(monkeypatch, fake_query, sdk_tools)
    solver = solvers.AgentSolver(backend="agent-sdk", harness_config=cfg)
    ans = solver.solve(_inst())
    solver.close()

    assert [r["content"][0]["text"] == _FEEDBACK for r in replies] == [True, True, False]
    assert ans == {"yea": 9, "nay": 5, "other": 2}  # accepted at budget — never force-refused


def test_budget_aware_skips_rejection_when_headroom_exceeds_remaining(monkeypatch):
    """Iteration 2: with a live clock and headroom larger than the whole timeout, the interceptor
    must accept a submit the mechanism would otherwise reject (no doomed retry gamble)."""
    monkeypatch.setitem(hm.MECHANISM_REGISTRY, "toy", _reject_all_factory)
    cfg = HarnessConfig(
        "psgc-v2-toy", (MechanismSpec.make("toy"),), max_rejections=2, min_retry_headroom_s=9999.0
    )
    sdk_tools: dict = {}
    replies: list = []

    async def fake_query(*, prompt, options):
        replies.append(await sdk_tools["submit_answer"].handler({"yea": 9, "nay": 5, "other": 2}))
        if False:
            yield

    _patch_sdk(monkeypatch, fake_query, sdk_tools)
    solver = solvers.AgentSolver(backend="agent-sdk", timeout_s=60.0, harness_config=cfg)
    ans = solver.solve(_inst())
    solver.close()

    assert "recorded" in replies[0]["content"][0]["text"]  # accepted, not rejected
    assert ans == {"yea": 9, "nay": 5, "other": 2}
    assert solver.trace_extras["result_subtype"] is None


def test_baseline_submit_path_is_unchanged(monkeypatch):
    sdk_tools: dict = {}

    async def fake_query(*, prompt, options):
        await sdk_tools["submit_answer"].handler({"yea": 10, "nay": 5, "other": 2})
        if False:
            yield

    _patch_sdk(monkeypatch, fake_query, sdk_tools)
    solver = solvers.AgentSolver(backend="agent-sdk")  # BASELINE
    ans = solver.solve(_inst())
    solver.close()

    assert ans == {"yea": 10, "nay": 5, "other": 2}
    traj = solver.trace_extras["trajectory"]
    (submit_obs,) = [o for o in traj if o["tool"] == "submit_answer"]
    assert "recorded" in submit_obs["result"]  # the pre-round-3 ack, verbatim path


# --- exhaustion paths (answer-preserving salvage on ALL non-infra exits) -------------------------


def test_submit_then_timeout_salvages_the_accepted_answer(monkeypatch):
    sdk_tools: dict = {}

    async def fake_query(*, prompt, options):
        await sdk_tools["submit_answer"].handler({"yea": 10, "nay": 5, "other": 2})
        await asyncio.sleep(5)  # outlive the wall clock
        if False:
            yield

    _patch_sdk(monkeypatch, fake_query, sdk_tools)
    solver = solvers.AgentSolver(backend="agent-sdk", timeout_s=0.2)
    ans = solver.solve(_inst())
    solver.close()

    assert ans == {"yea": 10, "nay": 5, "other": 2}  # pre-round-3 threw this answer away
    assert solver.trace_extras["result_subtype"] == "timeout"


def test_rejected_then_timeout_salvages_the_rejected_answer(monkeypatch):
    cfg = _toy_config(monkeypatch, _reject_all_factory, config_id="always-reject")
    sdk_tools: dict = {}

    async def fake_query(*, prompt, options):
        await sdk_tools["submit_answer"].handler({"yea": 9, "nay": 5, "other": 2})  # rejected
        await asyncio.sleep(5)
        if False:
            yield

    _patch_sdk(monkeypatch, fake_query, sdk_tools)
    solver = solvers.AgentSolver(backend="agent-sdk", timeout_s=0.2, harness_config=cfg)
    ans = solver.solve(_inst())
    solver.close()

    # a false-fire can never DESTROY an answer: the rejected submit grades as itself
    assert ans == {"yea": 9, "nay": 5, "other": 2}
    assert solver.trace_extras["result_subtype"] == "timeout"


def test_rejected_then_raised_max_turns_salvages(monkeypatch):
    cfg = _toy_config(monkeypatch, _reject_all_factory, config_id="always-reject")
    sdk_tools: dict = {}

    async def fake_query(*, prompt, options):
        await sdk_tools["submit_answer"].handler({"yea": 9, "nay": 5, "other": 2})  # rejected
        raise Exception("Claude Code returned an error result: maximum number of turns reached")
        if False:
            yield

    _patch_sdk(monkeypatch, fake_query, sdk_tools)
    solver = solvers.AgentSolver(backend="agent-sdk", harness_config=cfg)
    ans = solver.solve(_inst())
    solver.close()

    assert ans == {"yea": 9, "nay": 5, "other": 2}  # the raised-error path salvages too
    assert solver.trace_extras["result_subtype"] == "error_max_turns"


def test_agent_infra_is_never_salvaged(monkeypatch):
    sdk_tools: dict = {}

    async def fake_query(*, prompt, options):
        await sdk_tools["submit_answer"].handler({"yea": 10, "nay": 5, "other": 2})
        raise Exception("Claude Code returned an error result: connection refused")
        if False:
            yield

    _patch_sdk(monkeypatch, fake_query, sdk_tools)
    solver = solvers.AgentSolver(backend="agent-sdk")
    ans = solver.solve(_inst())
    solver.close()

    # apparatus failure: infra-excluded downstream; no scored answer may leak out of it
    assert ans == NO_ANSWER
    assert solver.trace_extras["result_subtype"] == "agent_infra"


def test_append_before_await_survives_a_mid_handler_failure(monkeypatch):
    """Cancellation-atomicity: submit_box is appended BEFORE the handler's first await, so a
    failure between the append and the observation write still salvages the accepted submit
    (the observation for it is absent — exactly the torn state the ordering contract permits)."""
    sdk_tools: dict = {}

    def fake_create_server(name, version="1.0.0", tools=None):
        for t in tools or []:
            sdk_tools[t.name] = t
        return {"server": name}

    async def exec_boom(tool_name, args, db, harness):
        raise Exception("maximum number of turns reached")  # fires INSIDE the handler, post-append

    async def fake_query(*, prompt, options):
        await sdk_tools["submit_answer"].handler({"yea": 10, "nay": 5, "other": 2})
        if False:
            yield

    monkeypatch.setattr("claude_agent_sdk.create_sdk_mcp_server", fake_create_server)
    monkeypatch.setattr("claude_agent_sdk.query", fake_query)
    monkeypatch.setattr("lab.solvers.lab_execute_tool", AsyncMock(side_effect=exec_boom))

    solver = solvers.AgentSolver(backend="agent-sdk")
    ans = solver.solve(_inst())
    solver.close()

    assert ans == {"yea": 10, "nay": 5, "other": 2}  # the append preceded the failing await
    traj = solver.trace_extras["trajectory"]
    assert [o for o in traj if o["tool"] == "submit_answer"] == []  # torn: no observation written


def test_method_scaffold_appends_to_system_prompt_and_baseline_is_untouched(monkeypatch):
    from lab.harness_mechanisms import SCAFFOLD_REGISTRY

    monkeypatch.setitem(
        SCAFFOLD_REGISTRY,
        "toy-scaffold",
        lambda: lambda tid: "METHOD RECIPE" if tid == _MS else None,
    )
    cfg = HarnessConfig("scaf-v1", method_scaffolds=(MechanismSpec.make("toy-scaffold"),))
    sdk_tools: dict = {}
    captured: dict = {}

    async def fake_query(*, prompt, options):
        captured["options"] = options
        await sdk_tools["submit_answer"].handler({"yea": 10, "nay": 5, "other": 2})
        if False:
            yield

    _patch_sdk(monkeypatch, fake_query, sdk_tools)
    solver = solvers.AgentSolver(backend="agent-sdk", harness_config=cfg)
    solver.solve(_inst())
    solver.close()
    assert captured["options"].system_prompt.endswith("METHOD RECIPE")
    assert captured["options"].system_prompt.startswith(solver.system_prompt)

    # BASELINE: byte-identical prompt (no scaffolds resolved)
    captured.clear()
    solver2 = solvers.AgentSolver(backend="agent-sdk")
    solver2.solve(_inst())
    solver2.close()
    assert captured["options"].system_prompt == solver2.system_prompt


def test_briefing_method_recipe_is_template_keyed_and_registered():
    from lab.harness_mechanisms import SCAFFOLD_REGISTRY, briefing_method_recipe

    assert "briefing_method_recipe" in SCAFFOLD_REGISTRY
    fn = briefing_method_recipe()
    import inspect

    assert list(inspect.signature(fn).parameters) == ["template_id"]  # never sees instance data
    assert fn("lift.member_briefing5_118house") is not None
    assert fn("family1.vote_lookup") is None
    assert len(fn("lift.member_briefing5_118house")) <= 4000
