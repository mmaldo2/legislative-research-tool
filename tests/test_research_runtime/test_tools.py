import json

import pytest

from src.research_runtime.tools import (
    build_langchain_tools,
    build_langchain_tools_from_definitions,
    effective_tool_registry,
    select_research_tool_definitions,
)


def test_select_research_tool_definitions_reuses_canonical_product_schemas():
    selected = select_research_tool_definitions(
        ("find_people", "get_person_by_id", "get_member_vote_positions")
    )

    assert [tool["name"] for tool in selected] == [
        "find_people",
        "get_person_by_id",
        "get_member_vote_positions",
    ]
    assert selected[0]["input_schema"]["required"] == ["name", "congress", "chamber"]
    assert selected[1]["input_schema"]["required"] == [
        "person_id",
        "congress",
        "chamber",
    ]


def test_select_research_tool_definitions_rejects_unknown_or_duplicate_names():
    with pytest.raises(ValueError, match="unknown research tool"):
        select_research_tool_definitions(("not_a_real_tool",))
    with pytest.raises(ValueError, match="duplicate research tool"):
        select_research_tool_definitions(("find_people", "find_people"))


@pytest.mark.asyncio
async def test_langchain_tool_adapter_routes_through_injected_executor():
    calls: list[tuple[str, dict]] = []

    async def execute(name: str, arguments: dict) -> str:
        calls.append((name, arguments))
        return json.dumps({"people": []})

    (tool,) = build_langchain_tools(("find_people",), execute)
    result = await tool.ainvoke({"name": "Nobody", "congress": "118", "chamber": "house"})

    assert json.loads(result) == {"people": []}
    assert calls == [
        (
            "find_people",
            {"name": "Nobody", "congress": "118", "chamber": "house"},
        )
    ]


@pytest.mark.asyncio
async def test_langchain_tool_adapter_accepts_scoped_experiment_definitions() -> None:
    calls: list[tuple[str, dict]] = []

    async def execute(name: str, arguments: dict) -> str:
        calls.append((name, arguments))
        return json.dumps({"value": arguments["value"]})

    (tool,) = build_langchain_tools_from_definitions(
        (
            {
                "name": "experiment_tool",
                "description": "Echo one experimental value.",
                "input_schema": {
                    "type": "object",
                    "properties": {"value": {"type": "string"}},
                    "required": ["value"],
                },
            },
        ),
        execute,
    )

    assert json.loads(await tool.ainvoke({"value": "proof"})) == {"value": "proof"}
    assert calls == [("experiment_tool", {"value": "proof"})]


def test_effective_registry_attests_actual_bound_schemas():
    async def execute(name: str, arguments: dict) -> str:
        return json.dumps({"name": name, "arguments": arguments})

    tools = build_langchain_tools_from_definitions(
        (
            {
                "name": "one_tool",
                "description": "One bound tool.",
                "input_schema": {
                    "type": "object",
                    "properties": {"value": {"type": "string"}},
                    "required": ["value"],
                },
            },
        ),
        execute,
    )

    registry = effective_tool_registry(tools)

    assert registry["tools"][0]["name"] == "one_tool"
    assert registry["tools"][0]["input_schema"]["required"] == ["value"]
    assert len(registry["registry_sha256"]) == 64
