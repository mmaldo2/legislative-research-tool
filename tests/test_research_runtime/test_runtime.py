from types import SimpleNamespace
from uuid import uuid4

import pytest
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, LLMResult

from src.research_runtime.contracts import (
    FailureKind,
    ResearchRequest,
    RunStatus,
    RuntimeArm,
    RuntimeConfig,
    TraceEventType,
)
from src.research_runtime.runtime import LangGraphResearchRuntime


class FakeGraph:
    def __init__(self, result=None, error: Exception | None = None):
        self.result = result or {}
        self.error = error
        self.calls = []

    async def ainvoke(self, payload, config):
        self.calls.append((payload, config))
        if self.error is not None:
            raise self.error
        return self.result


class ToolAwareFakeModel(FakeMessagesListChatModel):
    def bind_tools(self, tools, *, tool_choice=None, **kwargs):
        del tools, tool_choice, kwargs
        return self


class CallbackDrivenGraph(FakeGraph):
    """Simulate model calls made at any depth of a graph."""

    def __init__(self, usages):
        super().__init__({"messages": [{"type": "ai", "content": "done"}]})
        self.usages = usages

    async def ainvoke(self, payload, config):
        self.calls.append((payload, config))
        callback = config["callbacks"][0]
        for usage in self.usages:
            run_id = uuid4()
            callback.on_chat_model_start({}, [[]], run_id=run_id)
            callback.on_llm_end(
                LLMResult(
                    generations=[
                        [
                            ChatGeneration(
                                message=AIMessage(content="", usage_metadata=usage)
                            )
                        ]
                    ]
                ),
                run_id=run_id,
            )
        return self.result


def _config(arm: RuntimeArm) -> RuntimeConfig:
    return RuntimeConfig(
        arm=arm,
        model="openai:gpt-5.4",
        tool_names=("find_people",),
        system_prompt="Use evidence.",
        max_model_calls=4,
    )


@pytest.mark.asyncio
async def test_bare_runtime_uses_minimal_builder_and_normalizes_trace():
    graph = FakeGraph(
        {
            "messages": [
                {
                    "type": "ai",
                    "tool_calls": [
                        {
                            "id": "call-1",
                            "name": "find_people",
                            "args": {"name": "Ada", "congress": "118", "chamber": "house"},
                        }
                    ],
                    "usage_metadata": {"input_tokens": 10, "output_tokens": 4},
                },
                {
                    "type": "tool",
                    "tool_call_id": "call-1",
                    "name": "find_people",
                    "content": '{"people": []}',
                },
                {
                    "type": "ai",
                    "content": "done",
                    "usage_metadata": {"input_tokens": 12, "output_tokens": 2},
                },
            ],
            "structured_response": {"refused": True},
        }
    )
    bare_calls = []
    deep_calls = []

    def bare_builder(**kwargs):
        bare_calls.append(kwargs)
        return graph

    def deep_builder(**kwargs):
        deep_calls.append(kwargs)
        return graph

    runtime = LangGraphResearchRuntime(
        _config(RuntimeArm.BARE),
        tools=[SimpleNamespace(name="find_people")],
        response_format=dict,
        bare_builder=bare_builder,
        deep_builder=deep_builder,
    )
    result = await runtime.run(ResearchRequest(prompt="Research Ada", thread_id="thread-1"))

    assert result.status is RunStatus.REFUSED
    assert result.structured_response == {"refused": True}
    assert [event.type for event in result.trace] == [
        TraceEventType.TOOL_CALL,
        TraceEventType.TOOL_RESULT,
        TraceEventType.FINAL_RESPONSE,
    ]
    assert result.metrics.input_tokens == 22
    assert result.metrics.output_tokens == 6
    assert bare_calls and not deep_calls
    assert type(bare_calls[0]["middleware"][0]).__name__ == "ModelCallLimitMiddleware"
    assert bare_calls[0]["middleware"][0].run_limit == 4
    assert graph.calls[0][1]["configurable"]["thread_id"] == "thread-1"
    assert len(graph.calls[0][1]["callbacks"]) == 1


@pytest.mark.asyncio
async def test_deep_legislative_runtime_applies_domain_policy_to_deep_builder():
    graph = FakeGraph({"messages": [{"type": "ai", "content": "done"}]})
    calls = []

    def deep_builder(**kwargs):
        calls.append(kwargs)
        return graph

    runtime = LangGraphResearchRuntime(
        _config(RuntimeArm.DEEP_LEGISLATIVE),
        tools=[],
        deep_builder=deep_builder,
    )
    await runtime.run(ResearchRequest(prompt="Research", thread_id="thread-2"))

    assert "material factual claim" in calls[0]["system_prompt"]
    assert calls[0]["model"] == "openai:gpt-5.4"
    assert calls[0]["middleware"][0].run_limit == 4


@pytest.mark.asyncio
async def test_runtime_classifies_provider_failures_without_claiming_model_outcome():
    graph = FakeGraph(error=TimeoutError("provider timed out"))
    runtime = LangGraphResearchRuntime(
        _config(RuntimeArm.DEEP_DEFAULT),
        tools=[],
        deep_builder=lambda **_: graph,
    )

    result = await runtime.run(ResearchRequest(prompt="Research", thread_id="thread-3"))

    assert result.status is RunStatus.APPARATUS_FAILURE
    assert result.failure is not None
    assert result.failure.kind is FailureKind.PROVIDER
    assert result.final_text is None


@pytest.mark.asyncio
async def test_tool_error_is_apparatus_failure_with_trace_and_message_metrics():
    graph = FakeGraph(
        {
            "messages": [
                {
                    "type": "ai",
                    "tool_calls": [
                        {
                            "id": "call-error",
                            "name": "find_people",
                            "args": {"name": "Ada"},
                        }
                    ],
                    "usage_metadata": {"input_tokens": 2, "output_tokens": 1},
                },
                {
                    "type": "tool",
                    "tool_call_id": "call-error",
                    "name": "find_people",
                    "content": "upstream lookup failed",
                    "status": "error",
                },
                {
                    "type": "ai",
                    "content": "I found Ada.",
                    "usage_metadata": {"input_tokens": 1, "output_tokens": 1},
                },
            ],
            "structured_response": {"answer": "Ada"},
        }
    )
    runtime = LangGraphResearchRuntime(
        _config(RuntimeArm.BARE),
        tools=[],
        bare_builder=lambda **_: graph,
    )

    result = await runtime.run(ResearchRequest(prompt="Research", thread_id="tool-error"))

    assert result.status is RunStatus.APPARATUS_FAILURE
    assert result.failure is not None
    assert result.failure.kind is FailureKind.TOOL
    assert result.final_text is None
    assert result.structured_response is None
    assert [event.type for event in result.trace] == [
        TraceEventType.TOOL_CALL,
        TraceEventType.TOOL_RESULT,
        TraceEventType.FINAL_RESPONSE,
    ]
    assert result.trace[1].error == "tool error"
    assert result.metrics.model_calls == 2
    assert result.metrics.total_tokens == 5


@pytest.mark.asyncio
async def test_missing_required_structured_response_is_contract_failure():
    graph = FakeGraph({"messages": [{"type": "ai", "content": "unstructured"}]})
    runtime = LangGraphResearchRuntime(
        _config(RuntimeArm.BARE),
        tools=[],
        response_format=dict,
        bare_builder=lambda **_: graph,
    )

    result = await runtime.run(ResearchRequest(prompt="Research", thread_id="missing-output"))

    assert result.status is RunStatus.APPARATUS_FAILURE
    assert result.failure is not None
    assert result.failure.kind is FailureKind.CONTRACT
    assert result.structured_response is None
    assert result.trace[-1].type is TraceEventType.FINAL_RESPONSE


@pytest.mark.asyncio
async def test_callback_aggregates_usage_from_nested_model_calls():
    graph = CallbackDrivenGraph(
        [
            {"input_tokens": 3, "output_tokens": 1, "total_tokens": 4},
            {"input_tokens": 5, "output_tokens": 2, "total_tokens": 7},
        ]
    )
    runtime = LangGraphResearchRuntime(
        _config(RuntimeArm.DEEP_DEFAULT),
        tools=[],
        deep_builder=lambda **_: graph,
    )

    result = await runtime.run(ResearchRequest(prompt="Research", thread_id="aggregate"))

    assert result.status is RunStatus.COMPLETED
    assert result.metrics.model_calls == 2
    assert result.metrics.input_tokens == 8
    assert result.metrics.output_tokens == 3
    assert result.metrics.total_tokens == 11


@pytest.mark.asyncio
async def test_callback_enforces_run_wide_model_call_limit():
    graph = CallbackDrivenGraph(
        [{"input_tokens": 1, "output_tokens": 0, "total_tokens": 1}] * 3
    )
    config = _config(RuntimeArm.DEEP_DEFAULT).model_copy(update={"max_model_calls": 2})
    runtime = LangGraphResearchRuntime(
        config,
        tools=[],
        deep_builder=lambda **_: graph,
    )

    result = await runtime.run(ResearchRequest(prompt="Research", thread_id="over-budget"))

    assert result.status is RunStatus.APPARATUS_FAILURE
    assert result.failure is not None
    assert result.failure.kind is FailureKind.CONTRACT
    assert result.failure.exception_type == "ModelCallBudgetExceededError"
    assert result.metrics.model_calls == 3
    assert result.metrics.total_tokens == 2
    assert result.final_text is None


@pytest.mark.asyncio
@pytest.mark.parametrize("arm", list(RuntimeArm))
async def test_real_langgraph_builders_share_the_runtime_contract(arm):
    model = ToolAwareFakeModel(
        responses=[
            AIMessage(
                content="finished",
                usage_metadata={
                    "input_tokens": 3,
                    "output_tokens": 1,
                    "total_tokens": 4,
                },
            )
        ]
    )
    runtime = LangGraphResearchRuntime(_config(arm), tools=[], model=model)

    result = await runtime.run(ResearchRequest(prompt="Research", thread_id=f"real-{arm}"))

    assert result.status is RunStatus.COMPLETED
    assert result.final_text == "finished"
    assert result.metrics.total_tokens == 4
    assert result.failure is None
