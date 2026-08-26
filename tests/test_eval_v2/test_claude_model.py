from __future__ import annotations

import os
from collections.abc import AsyncIterator
from unittest.mock import patch

import pytest
from claude_agent_sdk.types import (
    AssistantMessage,
    ResultMessage,
    TextBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)
from inspect_ai.agent import AgentState
from inspect_ai.model import (
    ChatMessageAssistant,
    ChatMessageSystem,
    ChatMessageTool,
    ChatMessageUser,
)

from lab.eval_v2.claude_model import (
    ClaudeAdapterError,
    ClaudeAgentSDKAdapter,
    ClaudeRouteReadiness,
    probe_inspect_native_anthropic,
)
from lab.eval_v2.inspect_task import pairwise_tools


def _result_message(*, error: bool = False) -> ResultMessage:
    return ResultMessage(
        subtype="error_max_turns" if error else "success",
        duration_ms=1,
        duration_api_ms=1,
        is_error=error,
        num_turns=2,
        session_id="session-local-fake",
        total_cost_usd=0.25,
        usage={"input_tokens": 11, "output_tokens": 7},
        model_usage=None,
    )


@pytest.mark.asyncio
async def test_claude_agent_bridge_preserves_tools_messages_usage_and_auth_surface() -> None:
    captured: dict[str, object] = {}
    sdk_tools: dict[str, object] = {}

    def server_factory(*, name: str, tools: list[object]) -> dict[str, str]:
        captured["server_name"] = name
        for item in tools:
            sdk_tools[item.name] = item
        return {"name": name}

    async def fake_query(*, prompt: str, options: object) -> AsyncIterator[object]:
        captured["prompt"] = prompt
        captured["options"] = options
        call = ToolUseBlock(
            id="call-1",
            name="mcp__eval_v2__find_people",
            input={"name": "Rudy Yakym", "congress": "118", "chamber": "house"},
        )
        yield AssistantMessage(
            content=[TextBlock(text="Looking up the member."), call],
            model="claude-sonnet-4-6",
            message_id="msg-1",
            usage={"input_tokens": 4, "output_tokens": 3},
        )
        result = await sdk_tools["find_people"].handler(call.input)
        yield UserMessage(
            content=[
                ToolResultBlock(
                    tool_use_id=call.id,
                    content=result["content"],
                    is_error=False,
                )
            ]
        )
        yield AssistantMessage(
            content=[TextBlock(text="Done.")],
            model="claude-sonnet-4-6",
            message_id="msg-2",
            usage={"input_tokens": 7, "output_tokens": 4},
        )
        yield _result_message()

    pairwise = pairwise_tools()
    find_people = pairwise["find_people"]
    search_vote_events = pairwise["search_vote_events"]
    adapter = ClaudeAgentSDKAdapter(
        model_name="claude-sonnet-4-6",
        tools={
            "find_people": find_people,
            "search_vote_events": search_vote_events,
        },
        max_turns=8,
        max_budget_usd=0.80,
        query_fn=fake_query,
        server_factory=server_factory,
    )
    state = AgentState(
        messages=[
            ChatMessageSystem(content="Frozen system prompt"),
            ChatMessageUser(content="Frozen pairwise prompt"),
        ]
    )
    with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "must-not-be-used"}):
        result = await adapter(state)
        assert os.environ["ANTHROPIC_API_KEY"] == "must-not-be-used"

    assert captured["prompt"] == "Frozen pairwise prompt"
    options = captured["options"]
    assert options.env["ANTHROPIC_API_KEY"] == ""
    assert options.setting_sources == []
    assert options.system_prompt == "Frozen system prompt"
    assert set(options.allowed_tools) == {
        "mcp__eval_v2__find_people",
        "mcp__eval_v2__search_vote_events",
    }
    assert isinstance(result.messages[2], ChatMessageAssistant)
    assert result.messages[2].tool_calls[0].function == "find_people"
    assert isinstance(result.messages[3], ChatMessageTool)
    assert result.messages[3].function == "find_people"
    assert '"person_id":"Y000067"' in result.messages[3].content
    assert result.output.usage.input_tokens == 11
    assert result.output.usage.output_tokens == 7
    assert result.output.usage.total_cost == 0.25
    assert result.output.metadata == {
        "route": "claude_agent_sdk",
        "authentication": "claude_max_subscription",
        "result_subtype": "success",
    }


@pytest.mark.asyncio
async def test_claude_adapter_sanitizes_exception_and_never_retries() -> None:
    calls = 0

    async def failing_query(*, prompt: str, options: object) -> AsyncIterator[object]:
        nonlocal calls
        del prompt, options
        calls += 1
        raise RuntimeError("secret-token-value")
        yield

    find_people = pairwise_tools()["find_people"]
    adapter = ClaudeAgentSDKAdapter(
        model_name="claude-sonnet-4-6",
        tools={"find_people": find_people},
        max_turns=2,
        max_budget_usd=0.80,
        query_fn=failing_query,
        server_factory=lambda **_: {},
    )
    with pytest.raises(ClaudeAdapterError) as raised:
        await adapter(AgentState(messages=[ChatMessageUser(content="prompt")]))

    assert calls == 1
    assert "secret-token-value" not in str(raised.value)
    assert "RuntimeError" in str(raised.value)


@pytest.mark.asyncio
async def test_claude_adapter_rejects_unmatched_tool_results() -> None:
    async def fake_query(*, prompt: str, options: object) -> AsyncIterator[object]:
        del prompt, options
        yield UserMessage(
            content=[
                ToolResultBlock(
                    tool_use_id="missing-call",
                    content=[{"type": "text", "text": "{}"}],
                    is_error=False,
                )
            ]
        )

    find_people = pairwise_tools()["find_people"]
    adapter = ClaudeAgentSDKAdapter(
        model_name="claude-sonnet-4-6",
        tools={"find_people": find_people},
        max_turns=2,
        max_budget_usd=0.80,
        query_fn=fake_query,
        server_factory=lambda **_: {},
    )

    with pytest.raises(ClaudeAdapterError, match="unmatched tool result"):
        await adapter(AgentState(messages=[ChatMessageUser(content="prompt")]))


@pytest.mark.asyncio
async def test_claude_adapter_preserves_tool_error_as_apparatus_evidence() -> None:
    async def fake_query(*, prompt: str, options: object) -> AsyncIterator[object]:
        del prompt, options
        call = ToolUseBlock(
            id="call-1",
            name="mcp__eval_v2__find_people",
            input={"name": "Rudy Yakym", "congress": "118", "chamber": "house"},
        )
        yield AssistantMessage(
            content=[call],
            model="claude-sonnet-4-6",
            message_id="msg-1",
            usage={},
        )
        yield UserMessage(
            content=[
                ToolResultBlock(
                    tool_use_id=call.id,
                    content=[{"type": "text", "text": "tool_error:RuntimeError"}],
                    is_error=True,
                )
            ]
        )
        yield _result_message(error=True)

    find_people = pairwise_tools()["find_people"]
    adapter = ClaudeAgentSDKAdapter(
        model_name="claude-sonnet-4-6",
        tools={"find_people": find_people},
        max_turns=2,
        max_budget_usd=0.80,
        query_fn=fake_query,
        server_factory=lambda **_: {},
    )

    result = await adapter(AgentState(messages=[ChatMessageUser(content="prompt")]))
    tool_message = next(
        message for message in result.messages if isinstance(message, ChatMessageTool)
    )
    assert tool_message.function == "find_people"
    assert tool_message.error is not None
    assert tool_message.error.type == "unknown"


def test_claude_route_is_honest_about_agent_not_model_api() -> None:
    readiness = ClaudeRouteReadiness()
    native = probe_inspect_native_anthropic()

    assert readiness.integration == "inspect_agent"
    assert readiness.model_api_equivalent is False
    assert "owns its tool loop" in readiness.reason
    assert native.subscription_equivalent is False
    assert "API-key" in native.reason
