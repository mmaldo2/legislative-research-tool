"""Adapters from the canonical product tool registry to LangChain tools."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from typing import Any

ToolExecutor = Callable[[str, dict[str, Any]], Awaitable[str]]


def select_research_tool_definitions(names: Sequence[str]) -> tuple[dict[str, Any], ...]:
    """Select canonical schemas without copying them into the successor runtime."""

    if len(set(names)) != len(names):
        raise ValueError("duplicate research tool name")

    from src.llm.tools import RESEARCH_TOOLS

    by_name = {tool["name"]: tool for tool in RESEARCH_TOOLS}
    unknown = [name for name in names if name not in by_name]
    if unknown:
        raise ValueError(f"unknown research tool: {unknown[0]}")
    return tuple(by_name[name] for name in names)


def build_langchain_tools(names: Sequence[str], executor: ToolExecutor) -> tuple[Any, ...]:
    """Build async LangChain tools whose execution remains owned by the application."""

    return build_langchain_tools_from_definitions(
        select_research_tool_definitions(names),
        executor,
    )


def build_langchain_tools_from_definitions(
    definitions: Sequence[dict[str, Any]],
    executor: ToolExecutor,
) -> tuple[Any, ...]:
    """Build tools from injected schemas without adding experiments to the product registry."""

    from langchain_core.tools import StructuredTool

    names = [str(definition.get("name", "")) for definition in definitions]
    if any(not name for name in names) or len(set(names)) != len(names):
        raise ValueError("tool definitions must have unique non-empty names")

    tools = []
    for definition in definitions:
        name = definition["name"]

        async def call_tool(_tool_name: str = name, **arguments: Any) -> str:
            return await executor(_tool_name, arguments)

        tools.append(
            StructuredTool.from_function(
                coroutine=call_tool,
                name=name,
                description=definition["description"],
                args_schema=definition["input_schema"],
                infer_schema=False,
            )
        )
    return tuple(tools)


__all__ = [
    "ToolExecutor",
    "build_langchain_tools",
    "build_langchain_tools_from_definitions",
    "select_research_tool_definitions",
]
