"""Thin Inspect-agent boundary for the subscription-native Claude Agent SDK.

The Agent SDK owns a complete tool-using episode, so presenting it as a one-turn
``ModelAPI`` would hide tool execution from Inspect.  This adapter instead implements
Inspect's native ``Agent`` protocol and copies the SDK's message stream into
``AgentState``.  It constructs no provider client until the agent is actually called.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from typing import Any, Protocol

from inspect_ai.agent import AgentState
from inspect_ai.model import (
    ChatCompletionChoice,
    ChatMessageAssistant,
    ChatMessageSystem,
    ChatMessageTool,
    ChatMessageUser,
    ContentText,
    ModelOutput,
    ModelUsage,
)
from inspect_ai.tool import Tool, ToolCall, ToolCallError
from inspect_ai.tool._tool_info import parse_tool_info

_MCP_PREFIX = "mcp__eval_v2__"
_DISALLOWED_BUILTINS = (
    "Bash",
    "Edit",
    "Glob",
    "Grep",
    "LS",
    "NotebookEdit",
    "Read",
    "Skill",
    "Task",
    "TodoWrite",
    "WebFetch",
    "WebSearch",
    "Write",
)


class ClaudeAdapterError(RuntimeError):
    """Sanitized failure at the Claude Agent SDK boundary."""


class QueryFn(Protocol):
    def __call__(self, *, prompt: str, options: Any) -> AsyncIterator[Any]: ...


@dataclass(frozen=True, slots=True)
class ClaudeRouteReadiness:
    integration: str = "inspect_agent"
    authentication: str = "claude_max_subscription_via_agent_sdk"
    billing: str = "claude_subscription"
    model_api_equivalent: bool = False
    reason: str = (
        "Claude Agent SDK owns its tool loop; the Inspect Agent protocol preserves "
        "that loop without misrepresenting it as one-turn ModelAPI generation."
    )


@dataclass(frozen=True, slots=True)
class InspectAnthropicProbe:
    subscription_equivalent: bool
    inspect_version: str | None
    anthropic_version: str | None
    reason: str


def probe_inspect_native_anthropic() -> InspectAnthropicProbe:
    """Characterize Inspect's built-in route without resolving a credential."""

    try:
        inspect_version = version("inspect-ai")
    except PackageNotFoundError:
        inspect_version = None
    try:
        anthropic_version = version("anthropic")
    except PackageNotFoundError:
        anthropic_version = None
    return InspectAnthropicProbe(
        subscription_equivalent=False,
        inspect_version=inspect_version,
        anthropic_version=anthropic_version,
        reason=(
            "Inspect's built-in anthropic provider constructs AsyncAnthropic and "
            "resolves API-key variables; it does not use Claude Max/Agent SDK "
            "subscription authentication."
        ),
    )


def _text_content(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list) and all(isinstance(item, ContentText) for item in content):
        return "".join(item.text for item in content)
    raise ClaudeAdapterError("Claude route supports text-only initial messages")


def _initial_prompt(messages: list[object]) -> tuple[str, str | None]:
    user_messages = [
        message for message in messages if isinstance(message, ChatMessageUser)
    ]
    if len(user_messages) != 1 or messages[-1] is not user_messages[0]:
        raise ClaudeAdapterError(
            "Claude Agent SDK route requires exactly one initial user message"
        )
    if any(isinstance(message, (ChatMessageAssistant, ChatMessageTool)) for message in messages):
        raise ClaudeAdapterError("Claude Agent SDK route cannot resume an Inspect tool loop")
    unsupported = [
        message
        for message in messages
        if not isinstance(message, (ChatMessageSystem, ChatMessageUser))
    ]
    if unsupported:
        raise ClaudeAdapterError("Claude Agent SDK route received an unsupported message")
    system = "\n\n".join(
        _text_content(message.content)
        for message in messages
        if isinstance(message, ChatMessageSystem)
    )
    return _text_content(user_messages[0].content), system or None


def _tool_result_text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        text_parts = [
            str(item.get("text", ""))
            for item in content
            if isinstance(item, dict) and item.get("type") == "text"
        ]
        if len(text_parts) == len(content):
            return "".join(text_parts)
    raise ClaudeAdapterError("Claude SDK returned a non-text tool result")


def _usage_from_receipts(
    receipts: Mapping[str, Mapping[str, Any]],
    result_usage: Mapping[str, Any] | None,
    total_cost: float | None,
) -> ModelUsage:
    rows = [result_usage] if result_usage else list(receipts.values())
    input_tokens = sum(int(row.get("input_tokens", 0)) for row in rows)
    output_tokens = sum(int(row.get("output_tokens", 0)) for row in rows)
    cache_write = sum(int(row.get("cache_creation_input_tokens", 0)) for row in rows)
    cache_read = sum(int(row.get("cache_read_input_tokens", 0)) for row in rows)
    return ModelUsage(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=input_tokens + output_tokens,
        input_tokens_cache_write=cache_write or None,
        input_tokens_cache_read=cache_read or None,
        total_cost=total_cost,
    )


class ClaudeAgentSDKAdapter:
    """Map one Agent SDK episode onto an Inspect ``AgentState``."""

    def __init__(
        self,
        *,
        model_name: str,
        tools: Mapping[str, Tool],
        max_turns: int,
        max_budget_usd: float,
        query_fn: QueryFn | None = None,
        server_factory: Callable[..., Any] | None = None,
    ) -> None:
        if max_turns < 1:
            raise ValueError("max_turns must be positive")
        if max_budget_usd <= 0:
            raise ValueError("max_budget_usd must be positive")
        if not tools:
            raise ValueError("Claude route requires at least one explicit tool")
        self.model_name = model_name
        self.tools = dict(tools)
        self.max_turns = max_turns
        self.max_budget_usd = max_budget_usd
        self._query_fn = query_fn
        self._server_factory = server_factory

    async def __call__(self, state: AgentState) -> AgentState:
        from claude_agent_sdk import (  # noqa: PLC0415
            ClaudeAgentOptions,
            create_sdk_mcp_server,
            query,
        )
        from claude_agent_sdk import (
            tool as sdk_tool,
        )
        from claude_agent_sdk.types import (  # noqa: PLC0415
            AssistantMessage,
            ResultMessage,
            TextBlock,
            ToolResultBlock,
            ToolUseBlock,
            UserMessage,
        )

        prompt, system_prompt = _initial_prompt(list(state.messages))
        sdk_tools = []
        for name, inspect_tool in self.tools.items():
            info = parse_tool_info(inspect_tool)

            async def handler(
                arguments: dict[str, Any],
                *,
                implementation: Tool = inspect_tool,
            ) -> dict[str, Any]:
                try:
                    result = await implementation(**arguments)
                except Exception as exc:
                    return {
                        "content": [
                            {
                                "type": "text",
                                "text": f"tool_error:{type(exc).__name__}",
                            }
                        ],
                        "is_error": True,
                    }
                return {"content": [{"type": "text", "text": str(result)}]}

            sdk_tools.append(
                sdk_tool(
                    name,
                    info.description,
                    info.parameters.model_dump(mode="json", exclude_none=True),
                )(handler)
            )

        server_factory = self._server_factory or create_sdk_mcp_server
        server = server_factory(name="eval_v2", tools=sdk_tools)
        options = ClaudeAgentOptions(
            model=self.model_name,
            mcp_servers={"eval_v2": server},
            allowed_tools=[f"{_MCP_PREFIX}{name}" for name in self.tools],
            disallowed_tools=list(_DISALLOWED_BUILTINS),
            permission_mode="bypassPermissions",
            setting_sources=[],
            system_prompt=system_prompt,
            max_turns=self.max_turns,
            max_budget_usd=self.max_budget_usd,
            # An explicit empty value overrides an inherited Messages API key in the
            # SDK subprocess while leaving the parent process untouched.
            env={"ANTHROPIC_API_KEY": ""},
        )

        query_fn = self._query_fn or query
        receipts: dict[str, Mapping[str, Any]] = {}
        result_usage: Mapping[str, Any] | None = None
        total_cost: float | None = None
        result_subtype = "missing_result"
        result_seen = False
        result_error = False
        last_assistant: ChatMessageAssistant | None = None
        pending_tools: dict[str, str] = {}
        try:
            async for message in query_fn(prompt=prompt, options=options):
                if isinstance(message, AssistantMessage):
                    tool_calls: list[ToolCall] = []
                    text_parts: list[str] = []
                    for block in message.content:
                        if isinstance(block, TextBlock):
                            text_parts.append(block.text)
                        elif isinstance(block, ToolUseBlock):
                            if (
                                not block.name.startswith(_MCP_PREFIX)
                                or block.name.removeprefix(_MCP_PREFIX) not in self.tools
                            ):
                                raise ClaudeAdapterError(
                                    "Claude SDK invoked a tool outside the authorized surface"
                                )
                            if block.id in pending_tools:
                                raise ClaudeAdapterError(
                                    "Claude SDK reused a pending tool-call ID"
                                )
                            function = block.name.removeprefix(_MCP_PREFIX)
                            pending_tools[block.id] = function
                            tool_calls.append(
                                ToolCall(
                                    id=block.id,
                                    function=function,
                                    arguments=dict(block.input),
                                )
                            )
                    last_assistant = ChatMessageAssistant(
                        id=getattr(message, "message_id", None),
                        content="".join(text_parts),
                        tool_calls=tool_calls or None,
                        model=getattr(message, "model", None),
                        source="generate",
                    )
                    state.messages.append(last_assistant)
                    usage = getattr(message, "usage", None)
                    message_id = getattr(message, "message_id", None)
                    if isinstance(usage, dict) and usage:
                        if not message_id:
                            raise ClaudeAdapterError(
                                "Claude SDK supplied usage without a message ID"
                            )
                        prior = receipts.get(message_id)
                        if prior is not None and prior != usage:
                            raise ClaudeAdapterError(
                                "Claude SDK supplied conflicting usage receipts"
                            )
                        receipts[message_id] = dict(usage)
                elif isinstance(message, UserMessage):
                    blocks = message.content if isinstance(message.content, list) else ()
                    for block in blocks:
                        if isinstance(block, ToolResultBlock):
                            function = pending_tools.pop(block.tool_use_id, None)
                            if function is None:
                                raise ClaudeAdapterError(
                                    "Claude SDK supplied an unmatched tool result"
                                )
                            state.messages.append(
                                ChatMessageTool(
                                    content=_tool_result_text(block.content),
                                    tool_call_id=block.tool_use_id,
                                    function=function,
                                    error=(
                                        ToolCallError(
                                            type="unknown",
                                            message="Claude SDK tool execution failed",
                                        )
                                        if block.is_error
                                        else None
                                    ),
                                )
                            )
                elif isinstance(message, ResultMessage):
                    if result_seen:
                        raise ClaudeAdapterError(
                            "Claude SDK supplied more than one terminal result"
                        )
                    result_seen = True
                    result_subtype = str(getattr(message, "subtype", "unknown"))
                    result_error = bool(getattr(message, "is_error", False))
                    raw_usage = getattr(message, "usage", None)
                    result_usage = dict(raw_usage) if isinstance(raw_usage, dict) else None
                    raw_cost = getattr(message, "total_cost_usd", None)
                    total_cost = float(raw_cost) if raw_cost is not None else None
        except ClaudeAdapterError:
            raise
        except Exception as exc:
            raise ClaudeAdapterError(
                f"Claude Agent SDK dispatch failed: {type(exc).__name__}"
            ) from None

        if not result_seen:
            raise ClaudeAdapterError("Claude Agent SDK ended without a terminal result")
        if pending_tools:
            raise ClaudeAdapterError(
                "Claude Agent SDK ended with unresolved tool calls"
            )
        last_assistant = last_assistant or ChatMessageAssistant(
            content="", model=self.model_name, source="generate"
        )
        stop_reason = "stop" if result_subtype == "success" else "unknown"
        state.output = ModelOutput(
            model=last_assistant.model or self.model_name,
            choices=[
                ChatCompletionChoice(
                    message=last_assistant.model_copy(deep=True),
                    stop_reason=stop_reason,
                )
            ],
            usage=_usage_from_receipts(receipts, result_usage, total_cost),
            metadata={
                "route": "claude_agent_sdk",
                "authentication": "claude_max_subscription",
                "result_subtype": result_subtype,
            },
            error="claude_agent_result_error" if result_error else None,
        )
        return state


__all__ = [
    "ClaudeAdapterError",
    "ClaudeAgentSDKAdapter",
    "ClaudeRouteReadiness",
    "InspectAnthropicProbe",
    "probe_inspect_native_anthropic",
]
