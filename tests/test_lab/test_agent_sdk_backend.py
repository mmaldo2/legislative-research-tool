"""Option W (Agent SDK backend) — mocked, no live SDK/API call.

The fake `query()` AWAITS the REAL in-process @tool handlers (so observation/submit capture is
exercised, not bypassed), and captures the `ClaudeAgentOptions` so the integrity lockdown,
tool-doc parity, key-pop, and gold-leak guard are all asserted. SYNC def (the solver spins its own
asyncio.Runner).
"""

import json
import os
from unittest.mock import AsyncMock, Mock

import pytest

from lab import solvers
from lab.harness import Instance


@pytest.fixture(autouse=True)
def _unit_test_admission_bypass(monkeypatch):
    from lab.qualification import admission

    monkeypatch.setattr(admission, "enforce_admission", lambda *_args, **_kwargs: None)


def _defection_inst() -> Instance:
    return Instance(
        instance_id="family1.party_defection:42:e1:R",
        template_id="family1.party_defection",
        tier="C",
        params={"vote_event_id": "e1", "party": "R"},
        prompt="On roll call e1, how many R voted against their party's majority?",
        gold=5,
        grader="exact_int",
        is_refusal=False,
    )


def _fake_exec(tool_name, args, db, harness):
    if tool_name == "submit_answer":
        return json.dumps({"status": "recorded"})
    return json.dumps({"vote_event_id": "e1", "records": [{"person_id": "p1", "party": "R"}]})


class _FakeSession:
    async def __aenter__(self):
        return Mock()

    async def __aexit__(self, *a):
        return False


def test_sdk_backend_drives_tools_maps_and_locks_down(monkeypatch):
    captured: dict = {}
    sdk_tools: dict = {}

    def fake_create_server(name, version="1.0.0", tools=None):
        for t in tools or []:
            sdk_tools[t.name] = t
        return {"server": name}

    async def fake_query(*, prompt, options):
        captured["prompt"] = prompt
        captured["options"] = options
        captured["key_during"] = os.environ.get("ANTHROPIC_API_KEY", "<absent>")
        # drive the REAL @tool handlers -> populate observations + submit_box
        await sdk_tools["get_vote_event"].handler({"vote_event_id": "e1"})
        await sdk_tools["submit_answer"].handler({"count": 5})
        if False:  # an async generator that yields nothing (no messages to iterate)
            yield

    monkeypatch.setattr("claude_agent_sdk.create_sdk_mcp_server", fake_create_server)
    monkeypatch.setattr("claude_agent_sdk.query", fake_query)
    monkeypatch.setattr("lab.solvers.lab_execute_tool", AsyncMock(side_effect=_fake_exec))
    monkeypatch.setattr("src.database.async_session_factory", lambda: _FakeSession())
    monkeypatch.setenv("ANTHROPIC_API_KEY", "should-be-popped")

    solver = solvers.AgentSolver(backend="agent-sdk")
    inst = _defection_inst()
    ans = solver.solve(inst)
    solver.close()

    # mapping: count -> coerced int
    assert ans == 5
    # subscription-only: key popped DURING the query, restored after
    assert captured["key_during"] == "<absent>"
    assert os.environ.get("ANTHROPIC_API_KEY") == "should-be-popped"
    # capture wiring (real @tools ran): bare-name observations, both tools, submit captured
    traj = solver.trace_extras["trajectory"]
    assert [o["tool"] for o in traj] == ["get_vote_event", "submit_answer"]
    assert solver.history[-1]["retrieved"] is True  # bare name != submit_answer
    # integrity lockdown on the options
    opts = captured["options"]
    # ours arm now also carries the guarded run_python (compute held constant vs web, REV 4.3)
    assert opts.allowed_tools == [
        "mcp__lab__get_vote_event",
        "mcp__lab__run_python",
        "mcp__lab__submit_answer",
    ]
    assert opts.disallowed_tools == solvers._DISALLOWED_BUILTINS
    assert opts.setting_sources == []
    assert opts.permission_mode == "bypassPermissions"
    assert opts.model == solver.model and opts.system_prompt == solver.system_prompt
    # tool-doc parity: the SDK get_vote_event @tool == the product RESEARCH_TOOLS entry
    from src.llm.tools import RESEARCH_TOOLS

    gve = next(t for t in RESEARCH_TOOLS if t["name"] == "get_vote_event")
    assert sdk_tools["get_vote_event"].description == gve["description"]
    assert sdk_tools["get_vote_event"].input_schema == gve["input_schema"]
    # no gold leak: the agent saw inst.prompt only, never the gold value
    assert captured["prompt"] == inst.prompt
    assert str(inst.gold) not in captured["prompt"]


def test_sdk_backend_policy_records_backend():
    solver = solvers.AgentSolver(backend="agent-sdk")
    assert solver.policy["backend"] == "agent-sdk"
    assert solver.kind == "agent"


def test_gate2_v2_factory_denies_before_solver_or_credential_resolution(monkeypatch):
    from lab.qualification.u8b_gate2_v2_execution import Gate2V2ProviderGuard

    calls = []

    def denied(*, local_only=False):
        assert local_only is True
        calls.append("guard")
        raise RuntimeError("denied locally")

    guard = object.__new__(Gate2V2ProviderGuard)
    monkeypatch.setattr(guard, "revalidate_before_provider", denied)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sentinel-v2-factory-secret")

    with pytest.raises(RuntimeError, match="denied locally"):
        solvers._create_u8b_gate2_v2_teacher_solver(
            gate2_guard=guard,
            family="covoting",
            max_budget_usd=0.69,
            dispatch_fn=lambda: calls.append("dispatch"),
            tool_dispatcher=AsyncMock(),
        )

    assert calls == ["guard"]
    assert os.environ["ANTHROPIC_API_KEY"] == "sentinel-v2-factory-secret"


def test_sdk_revocation_immediately_before_query_prevents_provider_entry(monkeypatch):
    from lab.qualification import admission

    checks = 0
    query_entries = 0

    def enforce(*_args, **_kwargs):
        nonlocal checks
        checks += 1
        if checks == 2:
            raise admission.AdmissionDeniedError("revoked before SDK query")

    async def fake_query(*, prompt, options):
        nonlocal query_entries
        query_entries += 1
        if False:
            yield prompt, options

    monkeypatch.setattr(admission, "enforce_admission", enforce)
    monkeypatch.setattr(
        "claude_agent_sdk.create_sdk_mcp_server",
        lambda name, version="1.0.0", tools=None: {"server": name},
    )
    monkeypatch.setattr("claude_agent_sdk.query", fake_query)
    solver = solvers.AgentSolver(backend="agent-sdk")
    solver._admission_controller = object()
    solver._admission_decision = object()

    with pytest.raises(admission.AdmissionDeniedError, match="revoked before SDK query"):
        solver.solve(_defection_inst())
    solver.close()

    assert checks == 2
    assert query_entries == 0


def _member_summary_inst() -> Instance:
    return Instance(
        instance_id="family1.member_summary:42:115:house:p1",
        template_id="family1.member_summary",
        tier="C",
        params={"person_id": "p1", "congress": "115", "chamber": "house"},
        prompt="Across the house roll-call votes of Congress 115, how did X vote (yea/nay/other)?",
        gold={"yea": 10, "nay": 5, "other": 2},
        grader="fields",
        is_refusal=False,
    )


def _fake_exec_window(tool_name, args, db, harness):
    if tool_name == "submit_answer":
        return json.dumps({"status": "recorded"})
    if tool_name == "find_people":
        return json.dumps({"people": [{"person_id": "p1", "name": "X"}], "count": 1})
    return json.dumps({"records": [{"vote_event_id": "e1", "option": "yea"}], "count": 1})


def test_sdk_backend_window_template_provisions_window_tools(monkeypatch):
    """P9 + the @tool factory: a window template gets ONLY its window tools (built via
    _make_sdk_product_tool), allowed_tools is the lockstep whitelist, and the multi-tool trajectory
    is captured."""
    captured: dict = {}
    sdk_tools: dict = {}

    def fake_create_server(name, version="1.0.0", tools=None):
        for t in tools or []:
            sdk_tools[t.name] = t
        return {"server": name}

    async def fake_query(*, prompt, options):
        captured["options"] = options
        # drive the REAL factory-built @tools for the member-summary subset
        await sdk_tools["find_people"].handler({"name": "X", "congress": "115", "chamber": "house"})
        await sdk_tools["get_member_voting_record"].handler(
            {"person_id": "p1", "congress": "115", "chamber": "house"}
        )
        await sdk_tools["submit_answer"].handler({"yea": 10, "nay": 5, "other": 2})
        if False:
            yield

    monkeypatch.setattr("claude_agent_sdk.create_sdk_mcp_server", fake_create_server)
    monkeypatch.setattr("claude_agent_sdk.query", fake_query)
    monkeypatch.setattr("lab.solvers.lab_execute_tool", AsyncMock(side_effect=_fake_exec_window))
    monkeypatch.setattr("src.database.async_session_factory", lambda: _FakeSession())

    solver = solvers.AgentSolver(backend="agent-sdk")
    ans = solver.solve(_member_summary_inst())
    solver.close()

    # the fields shape maps (all-int coercion)
    assert ans == {"yea": 10, "nay": 5, "other": 2}
    # exactly the member subset built (no get_vote_event) + run_python (REV 4.3), submit always
    assert set(sdk_tools) == {
        "find_people",
        "get_member_voting_record",
        "run_python",
        "submit_answer",
    }
    # P9 lockstep: allowed_tools == the mcp__lab__* whitelist for THIS subset + run_python + submit
    assert captured["options"].allowed_tools == [
        "mcp__lab__find_people",
        "mcp__lab__get_member_voting_record",
        "mcp__lab__run_python",
        "mcp__lab__submit_answer",
    ]
    # multi-tool trajectory captured with bare names, in order
    traj = solver.trace_extras["trajectory"]
    assert [o["tool"] for o in traj] == [
        "find_people",
        "get_member_voting_record",
        "submit_answer",
    ]
    assert solver.history[-1]["retrieved"] is True


def _vote_lookup_inst() -> Instance:
    return Instance(
        instance_id="family1.vote_lookup:42:e1:p1",
        template_id="family1.vote_lookup",
        tier="C",
        params={"person_id": "p1", "vote_event_id": "us-house-115-2017-0009"},
        prompt="How did Rep. X vote on roll call us-house-115-2017-0009 (the motion)?",
        gold="yea",
        grader="exact",
        is_refusal=False,
    )


def test_sdk_web_surface_websearch_only_locks_out_lab_and_folds_vocab(monkeypatch):
    """Tool-surface ablation, WEB arm: WebSearch + fetch_url + run_python + submit (no lab DATA
    @tool, no WebFetch/Bash builtin); the
    built-in WebSearch call + its result are captured from the stream; web's faithful vocabulary
    ('Aye') folds to the canonical option."""
    from claude_agent_sdk.types import (
        AssistantMessage,
        ToolResultBlock,
        ToolUseBlock,
        UserMessage,
    )

    captured: dict = {}
    sdk_tools: dict = {}

    def fake_create_server(name, version="1.0.0", tools=None):
        for t in tools or []:
            sdk_tools[t.name] = t
        return {"server": name}

    async def fake_query(*, prompt, options):
        captured["options"] = options
        # a built-in WebSearch call + its result arrive on the stream (NOT via an @tool side-effect)
        web_call = ToolUseBlock(id="tu1", name="WebSearch", input={"query": "Rep X roll call 9"})
        yield AssistantMessage(content=[web_call], model="claude-haiku-4-5")
        yield UserMessage(
            content=[
                ToolResultBlock(
                    tool_use_id="tu1",
                    content=[{"type": "text", "text": "Rep X voted Aye."}],
                    is_error=False,
                )
            ]
        )
        # the model answers in Congress.gov's faithful vocabulary; the fold must canonicalize it
        await sdk_tools["submit_answer"].handler({"answer": "Aye"})

    monkeypatch.setattr("claude_agent_sdk.create_sdk_mcp_server", fake_create_server)
    monkeypatch.setattr("claude_agent_sdk.query", fake_query)
    monkeypatch.setattr("lab.solvers.lab_execute_tool", AsyncMock(side_effect=_fake_exec))

    solver = solvers.AgentSolver(backend="agent-sdk", surface="web")
    ans = solver.solve(_vote_lookup_inst())
    solver.close()

    # vocab fold: web's "Aye" -> canonical "yea"
    assert ans == "yea"
    tool_message = solver.trace_extras["message_stream"][1]
    assert tool_message == {
        "role": "tool",
        "tool_use_id": "tu1",
        "content": "Rep X voted Aye.",
    }
    assert solver.trace_extras["provider_tool_result_payloads"] == [
        {
            "tool_use_id": "tu1",
            "content": [{"type": "text", "text": "Rep X voted Aye."}],
        }
    ]
    # web @tools = the guarded fetch_url + run_python + submit (NO get_vote_event / lab DATA tool)
    assert set(sdk_tools) == {"fetch_url", "run_python", "submit_answer"}
    opts = captured["options"]
    # web allowed = WebSearch + guarded fetch_url + run_python + submit (NO built-in WebFetch)
    assert opts.allowed_tools == [
        "WebSearch",
        "mcp__lab__fetch_url",
        "mcp__lab__run_python",
        "mcp__lab__submit_answer",
    ]
    assert "WebFetch" not in opts.allowed_tools
    # disallowed: WebSearch removed (so web works); WebFetch + the rest STAY blocked
    assert "WebSearch" not in opts.disallowed_tools
    assert "WebFetch" in opts.disallowed_tools
    assert "Bash" in opts.disallowed_tools
    # the global was NOT mutated (ours cells after this must still block WebSearch)
    assert "WebSearch" in solvers._DISALLOWED_BUILTINS
    # the built-in WebSearch was captured from the stream WITH its result, not double-counted;
    # submit self-captured once
    traj = solver.trace_extras["trajectory"]
    assert [o["tool"] for o in traj] == ["WebSearch", "submit_answer"]
    web_obs = traj[0]
    assert web_obs["arguments"] == {"query": "Rep X roll call 9"}
    assert web_obs["result"] == "Rep X voted Aye."  # ToolResultBlock matched by id
    assert solver.history[-1]["retrieved"] is True  # a non-submit tool ran
    assert solver.policy["surface"] == "web"


def test_sdk_ours_surface_keeps_web_disallowed(monkeypatch):
    """The ours arm must PROVABLY block web — WebSearch + WebFetch stay in disallowed_tools."""
    captured: dict = {}
    sdk_tools: dict = {}

    def fake_create_server(name, version="1.0.0", tools=None):
        for t in tools or []:
            sdk_tools[t.name] = t
        return {"server": name}

    async def fake_query(*, prompt, options):
        captured["options"] = options
        await sdk_tools["get_vote_event"].handler({"vote_event_id": "e1"})
        await sdk_tools["submit_answer"].handler({"answer": "yea"})
        if False:
            yield

    monkeypatch.setattr("claude_agent_sdk.create_sdk_mcp_server", fake_create_server)
    monkeypatch.setattr("claude_agent_sdk.query", fake_query)
    monkeypatch.setattr("lab.solvers.lab_execute_tool", AsyncMock(side_effect=_fake_exec))
    monkeypatch.setattr("src.database.async_session_factory", lambda: _FakeSession())

    solver = solvers.AgentSolver(backend="agent-sdk", surface="ours")
    solver.solve(_vote_lookup_inst())
    solver.close()

    opts = captured["options"]
    assert "WebSearch" in opts.disallowed_tools and "WebFetch" in opts.disallowed_tools
    assert opts.allowed_tools == [
        "mcp__lab__get_vote_event",
        "mcp__lab__run_python",
        "mcp__lab__submit_answer",
    ]
    assert solver.policy["surface"] == "ours"


def test_sandbox_infra_overrides_simultaneous_budget_error(monkeypatch):
    sdk_tools: dict = {}

    def fake_create_server(name, version="1.0.0", tools=None):
        for tool in tools or []:
            sdk_tools[tool.name] = tool
        return {"server": name}

    async def failed_sandbox(*_args, **_kwargs):
        return solvers.SandboxResult(
            "Failed: the sandbox runtime is unavailable.",
            infra_error="docker_unavailable",
        )

    async def fake_query(*, prompt, options):
        del prompt, options
        await sdk_tools["run_python"].handler({"code": "print(1)"})
        raise RuntimeError("Max budget reached")
        if False:
            yield

    monkeypatch.setattr("claude_agent_sdk.create_sdk_mcp_server", fake_create_server)
    monkeypatch.setattr("claude_agent_sdk.query", fake_query)
    monkeypatch.setattr("lab.solvers._exec_sandboxed_python", failed_sandbox)
    monkeypatch.setattr("lab.solvers.lab_execute_tool", AsyncMock(side_effect=_fake_exec))
    monkeypatch.setattr("src.database.async_session_factory", lambda: _FakeSession())

    solver = solvers.AgentSolver(backend="agent-sdk", surface="ours")
    assert solver.solve(_defection_inst()) == solvers.NO_ANSWER
    solver.close()

    assert solver.trace_extras["result_subtype"] == "sandbox_infra"


def test_gate2_dispatch_is_durable_boundary_immediately_before_sdk_query(monkeypatch):
    from lab.qualification.u8b_gate2_execution import Gate2ProviderGuard

    events: list[str] = []
    sdk_tools: dict = {}

    def fake_revalidate(*, local_only=False):
        events.append("guard-local" if local_only else "guard-full")

    guard = object.__new__(Gate2ProviderGuard)
    guard.revalidate_before_provider = fake_revalidate

    def fake_create_server(name, version="1.0.0", tools=None):
        for tool in tools or []:
            sdk_tools[tool.name] = tool
        return {"server": name}

    async def frozen_dispatcher(name, arguments):
        events.append(f"tool:{name}")
        assert arguments == {"vote_event_id": "e1"}
        return json.dumps({"vote_event_id": "e1", "records": []})

    async def fake_query(*, prompt, options):
        events.append("query")
        await sdk_tools["get_vote_event"].handler({"vote_event_id": "e1"})
        await sdk_tools["submit_answer"].handler({"count": 5})
        if False:
            yield

    monkeypatch.setattr("claude_agent_sdk.create_sdk_mcp_server", fake_create_server)
    monkeypatch.setattr("claude_agent_sdk.query", fake_query)
    monkeypatch.setattr("lab.solvers.lab_execute_tool", AsyncMock(side_effect=_fake_exec))
    monkeypatch.setattr(
        "src.database.async_session_factory",
        Mock(side_effect=AssertionError("Gate 2 must not open the live database")),
    )

    with pytest.raises(ValueError, match="budget"):
        solvers._create_u8b_gate2_teacher_solver(
            gate2_guard=guard,
            max_budget_usd=0.5,
            dispatch_fn=lambda: events.append("dispatch"),
            tool_dispatcher=frozen_dispatcher,
        )

    solver = solvers._create_u8b_gate2_teacher_solver(
        gate2_guard=guard,
        max_budget_usd=0.4,
        dispatch_fn=lambda: events.append("dispatch"),
        tool_dispatcher=frozen_dispatcher,
    )
    assert solver.solve(_defection_inst()) == 5
    solver.close()
    assert events.count("dispatch") == 1
    assert events.count("tool:get_vote_event") == 1
    assert events.index("dispatch") + 1 == events.index("query")
    assert events[events.index("dispatch") - 1] == "guard-full"


def test_gate2_captures_per_turn_subscription_usage_without_result_aggregate(monkeypatch):
    from claude_agent_sdk.types import AssistantMessage, ResultMessage

    from lab.qualification.u8b_gate2_execution import Gate2ProviderGuard

    sdk_tools: dict = {}

    guard = object.__new__(Gate2ProviderGuard)
    guard.revalidate_before_provider = lambda *, local_only=False: None

    def fake_create_server(name, version="1.0.0", tools=None):
        for tool in tools or []:
            sdk_tools[tool.name] = tool
        return {"server": name}

    async def fake_query(*, prompt, options):
        await sdk_tools["submit_answer"].handler({"count": 5})
        yield AssistantMessage(
            content=[],
            model="claude-sonnet-4-6",
            message_id="msg-1",
            usage={
                "input_tokens": 3,
                "output_tokens": 226,
                "cache_creation_input_tokens": 23_110,
                "cache_read_input_tokens": 0,
            },
        )
        yield AssistantMessage(
            content=[],
            model="claude-sonnet-4-6",
            message_id="msg-1",
            usage={
                "input_tokens": 3,
                "output_tokens": 226,
                "cache_creation_input_tokens": 23_110,
                "cache_read_input_tokens": 0,
            },
        )
        yield AssistantMessage(
            content=[],
            model="claude-sonnet-4-6",
            message_id="msg-2",
            usage={
                "input_tokens": 3,
                "output_tokens": 215,
                "cache_creation_input_tokens": 101_433,
                "cache_read_input_tokens": 0,
            },
        )
        yield ResultMessage(
            subtype="success",
            duration_ms=1,
            duration_api_ms=1,
            is_error=False,
            num_turns=2,
            session_id="session-1",
            total_cost_usd=None,
            usage=None,
            model_usage=None,
        )

    monkeypatch.setattr("claude_agent_sdk.create_sdk_mcp_server", fake_create_server)
    monkeypatch.setattr("claude_agent_sdk.query", fake_query)
    monkeypatch.setattr("lab.solvers.lab_execute_tool", AsyncMock(side_effect=_fake_exec))
    monkeypatch.setattr(
        "src.database.async_session_factory",
        Mock(side_effect=AssertionError("Gate 2 must not open the live database")),
    )

    solver = solvers._create_u8b_gate2_teacher_solver(
        gate2_guard=guard,
        max_budget_usd=0.4,
        dispatch_fn=lambda: None,
        tool_dispatcher=AsyncMock(),
    )
    assert solver.solve(_defection_inst()) == 5
    solver.close()

    assert solver.trace_extras["cost"] is None
    assert solver.trace_extras["input_tokens"] is None
    assert solver.trace_extras["output_tokens"] is None
    assert solver.trace_extras["provider_credential_mode"] == "claude_subscription_api_key_removed"
    assert solver.trace_extras["anthropic_api_key_present_during_query"] is False
    assert solver.trace_extras["assistant_usage_receipts"] == [
        {
            "message_id": "msg-1",
            "model": "claude-sonnet-4-6",
            "usage": {
                "input_tokens": 3,
                "output_tokens": 226,
                "cache_creation_input_tokens": 23_110,
                "cache_read_input_tokens": 0,
            },
        },
        {
            "message_id": "msg-2",
            "model": "claude-sonnet-4-6",
            "usage": {
                "input_tokens": 3,
                "output_tokens": 215,
                "cache_creation_input_tokens": 101_433,
                "cache_read_input_tokens": 0,
            },
        },
    ]
    assert solver.trace_extras["result_model_usage"] is None
