import asyncio
import json
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, LLMResult

import src.research_runtime.runtime as runtime_module
from src.research_runtime.contracts import (
    CompletionProvenance,
    FailureKind,
    RefusalEvidencePolicy,
    ResearchRequest,
    RunStatus,
    RuntimeArm,
    RuntimeConfig,
    TerminalPhase,
    TraceEventType,
)
from src.research_runtime.provider_trace import OpenAICompatibleTraceRecorder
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
                        [ChatGeneration(message=AIMessage(content="", usage_metadata=usage))]
                    ]
                ),
                run_id=run_id,
            )
        return self.result


class LlmOutputAccountingGraph(FakeGraph):
    async def ainvoke(self, payload, config):
        self.calls.append((payload, config))
        callback = config["callbacks"][0]
        run_id = uuid4()
        callback.on_chat_model_start({}, [[]], run_id=run_id)
        callback.on_llm_end(
            LLMResult(
                generations=[[ChatGeneration(message=AIMessage(content="done"))]],
                llm_output={"token_usage": {"prompt_tokens": 7, "completion_tokens": 3}},
            ),
            run_id=run_id,
        )
        return self.result


class DiagnosticCallbackGraph(FakeGraph):
    async def ainvoke(self, payload, config):
        self.calls.append((payload, config))
        callback = config["callbacks"][0]
        run_id = uuid4()
        callback.on_chat_model_start(
            {},
            [[{"role": "user", "content": "synthetic prompt"}]],
            run_id=run_id,
        )
        callback.on_llm_end(
            LLMResult(
                generations=[
                    [
                        ChatGeneration(
                            message=AIMessage(
                                content="",
                                additional_kwargs={"reasoning_content": "hidden reasoning"},
                                response_metadata={
                                    "finish_reason": "length",
                                    "model_name": "local-qwen",
                                },
                                usage_metadata={
                                    "input_tokens": 100,
                                    "output_tokens": 20,
                                    "total_tokens": 120,
                                },
                            )
                        )
                    ]
                ]
            ),
            run_id=run_id,
        )
        return self.result


class InternalServerError(Exception):
    status_code = 500


class ProviderMessageShapeFailureGraph(FakeGraph):
    async def ainvoke(self, payload, config):
        self.calls.append((payload, config))
        callback = config["callbacks"][0]
        callback.on_chat_model_start(
            {},
            [
                [
                    {"role": "system", "content": "system instructions"},
                    {"role": "user", "content": "private synthetic prompt"},
                ]
            ],
            run_id=uuid4(),
        )
        callback.on_chat_model_start(
            {},
            [
                [
                    {"role": "system", "content": "system instructions"},
                    {"role": "assistant", "content": "", "tool_calls": [{"id": "1"}]},
                    {"role": "tool", "content": "private synthetic tool result"},
                ]
            ],
            run_id=uuid4(),
        )
        raise InternalServerError("No user query found in messages.")


def _config(arm: RuntimeArm) -> RuntimeConfig:
    return RuntimeConfig(
        arm=arm,
        model="openai:gpt-5.4",
        tool_names=("find_people",),
        system_prompt="Use evidence.",
        max_model_calls=4,
    )


def _refusal_state(
    *,
    call_args=None,
    payload=None,
    result_call_id="lookup-1",
    result_status=None,
    duplicate=False,
):
    call_args = call_args or {
        "person_id": "X999999",
        "congress": "118",
        "chamber": "house",
    }
    payload = payload or {
        "status": "not_found",
        "person": None,
        "scope": {"congress": "118", "chamber": "house"},
    }
    tool_calls = [
        {
            "id": "lookup-1",
            "name": "get_person_by_id",
            "args": call_args,
        }
    ]
    tool_results = [
        {
            "type": "tool",
            "tool_call_id": result_call_id,
            "name": "get_person_by_id",
            "content": json.dumps(payload),
            **({"status": result_status} if result_status is not None else {}),
        }
    ]
    if duplicate:
        tool_calls.append(
            {
                "id": "lookup-2",
                "name": "get_person_by_id",
                "args": call_args,
            }
        )
        tool_results.append(
            {
                "type": "tool",
                "tool_call_id": "lookup-2",
                "name": "get_person_by_id",
                "content": json.dumps(payload),
            }
        )
    return {
        "messages": [
            {"type": "ai", "tool_calls": tool_calls},
            *tool_results,
            {"type": "ai", "content": "I cannot complete the comparison."},
        ],
        "structured_response": {"refused": True},
    }


def _enforced_refusal_runtime(state):
    config = _config(RuntimeArm.BARE).model_copy(
        update={
            "tool_names": ("get_person_by_id",),
            "refusal_evidence_policy": RefusalEvidencePolicy.AUTHORITATIVE_PERSON_ID,
        }
    )
    return LangGraphResearchRuntime(
        config,
        tools=[],
        response_format=dict,
        bare_builder=lambda **_: FakeGraph(state),
    )


def _refusal_request(metadata=None):
    return ResearchRequest(
        prompt="Compare X999999 with the member.",
        thread_id="refusal-contract",
        metadata=metadata
        or {
            "expected_refusal_evidence": {
                "person_id": "X999999",
                "congress": "118",
                "chamber": "house",
            }
        },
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
    assert result.invocation_started is True
    assert result.terminal_phase is TerminalPhase.GRAPH_EXCEPTION
    assert result.completion_provenance is CompletionProvenance.NONE
    assert result.exception_trace is not None


@pytest.mark.asyncio
async def test_http_status_failure_is_provider_owned_and_records_only_message_shapes():
    graph = ProviderMessageShapeFailureGraph()
    runtime = LangGraphResearchRuntime(
        _config(RuntimeArm.BARE),
        tools=[],
        bare_builder=lambda **_: graph,
    )

    result = await runtime.run(
        ResearchRequest(prompt="Research", thread_id="provider-message-shapes")
    )

    assert result.status is RunStatus.APPARATUS_FAILURE
    assert result.failure is not None
    assert result.failure.kind is FailureKind.PROVIDER
    assert result.exception_trace is not None
    assert '"role": "system"' in result.exception_trace
    assert '"role": "assistant"' in result.exception_trace
    assert '"role": "tool"' in result.exception_trace
    assert '"content_bytes": 29' in result.exception_trace
    assert "private synthetic prompt" not in result.exception_trace
    assert "private synthetic tool result" not in result.exception_trace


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
    assert result.raw_final_assistant_content == "I found Ada."
    assert result.completion_provenance is CompletionProvenance.ASSISTANT_MESSAGE
    assert result.provider_structured_response_present is True
    assert result.terminal_phase is TerminalPhase.CONTRACT_REJECTED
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
    assert result.raw_final_assistant_content == "unstructured"
    assert result.completion_provenance is CompletionProvenance.ASSISTANT_MESSAGE
    assert result.terminal_phase is TerminalPhase.CONTRACT_REJECTED


@pytest.mark.asyncio
async def test_enforced_refusal_accepts_one_authoritative_person_id_lookup():
    runtime = _enforced_refusal_runtime(_refusal_state())

    result = await runtime.run(_refusal_request())

    assert result.status is RunStatus.REFUSED
    assert result.structured_response == {"refused": True}
    assert result.failure is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("state", "metadata", "message"),
    [
        (
            {
                "messages": [{"type": "ai", "content": "I refuse."}],
                "structured_response": {"refused": True},
            },
            None,
            "exactly one",
        ),
        (_refusal_state(result_call_id="wrong-call"), None, "does not match its call"),
        (
            _refusal_state(
                call_args={
                    "person_id": "WRONG",
                    "congress": "118",
                    "chamber": "house",
                }
            ),
            None,
            "expected identity and scope",
        ),
        (
            _refusal_state(
                payload={
                    "status": "not_found",
                    "person": None,
                    "scope": {"congress": "117", "chamber": "house"},
                }
            ),
            None,
            "not authoritative absence evidence",
        ),
        (
            _refusal_state(
                call_args={
                    "person_id": "X999999",
                    "congress": "117",
                    "chamber": "house",
                }
            ),
            None,
            "expected identity and scope",
        ),
        (_refusal_state(duplicate=True), None, "exactly one"),
        (
            _refusal_state(
                payload={
                    "status": "found",
                    "person": {"person_id": "X999999", "name": "Invented Person"},
                    "scope": {"congress": "118", "chamber": "house"},
                }
            ),
            None,
            "not authoritative absence evidence",
        ),
        (
            _refusal_state(),
            {"candidate_id": "candidate-1"},
            "requires expected person-ID evidence metadata",
        ),
    ],
)
async def test_enforced_refusal_rejects_invalid_or_missing_id_evidence(state, metadata, message):
    runtime = _enforced_refusal_runtime(state)

    result = await runtime.run(_refusal_request(metadata))

    assert result.status is RunStatus.APPARATUS_FAILURE
    assert result.failure is not None
    assert result.failure.kind is FailureKind.CONTRACT
    assert message in result.failure.message
    assert result.final_text is None
    assert result.structured_response is None
    assert result.trace
    assert result.metrics.model_calls >= 1


@pytest.mark.asyncio
async def test_enforced_refusal_preserves_tool_error_classification():
    runtime = _enforced_refusal_runtime(
        _refusal_state(
            payload={"error": "database unavailable"},
            result_status="error",
        )
    )

    result = await runtime.run(_refusal_request())

    assert result.status is RunStatus.APPARATUS_FAILURE
    assert result.failure is not None
    assert result.failure.kind is FailureKind.TOOL
    assert result.final_text is None
    assert result.structured_response is None
    assert result.trace
    assert result.metrics.model_calls >= 1


@pytest.mark.asyncio
async def test_legacy_profile_does_not_enforce_refusal_id_evidence():
    graph = FakeGraph(
        {
            "messages": [{"type": "ai", "content": "I refuse."}],
            "structured_response": {"refused": True},
        }
    )
    runtime = LangGraphResearchRuntime(
        _config(RuntimeArm.BARE),
        tools=[],
        response_format=dict,
        bare_builder=lambda **_: graph,
    )

    result = await runtime.run(_refusal_request({"candidate_id": "legacy"}))

    assert result.status is RunStatus.REFUSED


@pytest.mark.asyncio
async def test_enforced_profile_only_applies_to_refusal_outcomes():
    state = {
        "messages": [{"type": "ai", "content": "Completed."}],
        "structured_response": {"refused": False, "answer": "complete"},
    }
    runtime = _enforced_refusal_runtime(state)

    result = await runtime.run(_refusal_request({"candidate_id": "answerable"}))

    assert result.status is RunStatus.COMPLETED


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
    assert result.accounting_available is True


@pytest.mark.asyncio
async def test_callback_falls_back_to_llm_output_when_message_usage_is_missing():
    graph = LlmOutputAccountingGraph({"messages": [{"type": "ai", "content": "done"}]})
    runtime = LangGraphResearchRuntime(
        _config(RuntimeArm.BARE),
        tools=[],
        bare_builder=lambda **_: graph,
    )

    result = await runtime.run(ResearchRequest(prompt="Research", thread_id="llm-output"))

    assert result.status is RunStatus.COMPLETED
    assert result.accounting_available is True
    assert result.metrics.input_tokens == 7
    assert result.metrics.output_tokens == 3


@pytest.mark.asyncio
async def test_callback_retains_safe_per_call_diagnostics() -> None:
    graph = DiagnosticCallbackGraph({"messages": [{"type": "ai", "content": ""}]})
    runtime = LangGraphResearchRuntime(
        _config(RuntimeArm.BARE),
        tools=[],
        bare_builder=lambda **_: graph,
    )

    result = await runtime.run(ResearchRequest(prompt="Research", thread_id="diagnostics"))

    (trace,) = result.model_call_traces
    assert trace.sequence == 1
    assert trace.finish_reason == "length"
    assert trace.provider_model == "local-qwen"
    assert trace.parsed_content.byte_count == 0
    assert trace.parsed_content.present is True
    assert trace.parsed_reasoning.byte_count == len("hidden reasoning")
    assert trace.input_tokens == 100
    assert trace.output_tokens == 20
    serialized = trace.model_dump_json()
    assert "synthetic prompt" not in serialized
    assert "hidden reasoning" not in serialized


@pytest.mark.asyncio
async def test_default_local_runtime_wires_raw_provider_recorder() -> None:
    response_payload = {
        "id": "diagnostic-live-path",
        "object": "chat.completion",
        "created": 1,
        "model": "local-qwen",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": "done"},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4},
    }

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=response_payload, request=request)

    recorder = OpenAICompatibleTraceRecorder(transport=httpx.MockTransport(handler))
    config = RuntimeConfig(
        arm=RuntimeArm.BARE,
        model="local-qwen",
        provider="local_openai_compatible",
        endpoint="http://provider.invalid/v1",
        model_digest="a" * 64,
        tool_names=(),
        system_prompt="Use evidence.",
        decoding={"temperature": 0.0, "top_p": 1.0, "top_k": None, "seed": 42},
    )
    runtime = LangGraphResearchRuntime(
        config,
        tools=[],
        provider_trace_recorder=recorder,
    )
    try:
        result = await runtime.run(ResearchRequest(prompt="Research", thread_id="raw-path"))
    finally:
        await runtime.aclose()

    assert result.status is RunStatus.COMPLETED
    assert len(result.model_call_traces) == len(result.provider_call_traces) == 1
    model_trace = result.model_call_traces[0]
    provider_trace = result.provider_call_traces[0]
    assert model_trace.parsed_content.sha256 == provider_trace.provider_content.sha256
    assert model_trace.request_message_shapes == provider_trace.request_message_shapes
    assert recorder.raw_response_body(1) is not None


@pytest.mark.asyncio
async def test_shared_provider_recorder_serializes_complete_runtime_sessions() -> None:
    active = 0
    max_active = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0)
        active -= 1
        return httpx.Response(
            200,
            json={
                "id": "serialized",
                "object": "chat.completion",
                "created": 1,
                "model": "local-qwen",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "done"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4},
            },
            request=request,
        )

    recorder = OpenAICompatibleTraceRecorder(transport=httpx.MockTransport(handler))
    config = RuntimeConfig(
        arm=RuntimeArm.BARE,
        model="local-qwen",
        provider="local_openai_compatible",
        endpoint="http://provider.invalid/v1",
        model_digest="a" * 64,
        tool_names=(),
        system_prompt="Use evidence.",
    )
    runtimes = [
        LangGraphResearchRuntime(config, tools=[], provider_trace_recorder=recorder)
        for _ in range(2)
    ]
    try:
        results = await asyncio.gather(
            *(
                runtime.run(ResearchRequest(prompt="Research", thread_id=f"shared-{index}"))
                for index, runtime in enumerate(runtimes)
            )
        )
    finally:
        await asyncio.gather(*(runtime.aclose() for runtime in runtimes))

    assert max_active == 1
    assert all(
        len(result.model_call_traces) == len(result.provider_call_traces) == 1 for result in results
    )
    assert all(result.provider_call_traces[0].sequence == 1 for result in results)


@pytest.mark.asyncio
async def test_empty_final_assistant_message_is_still_a_recoverable_completion():
    graph = FakeGraph(
        {
            "messages": [
                {
                    "type": "ai",
                    "content": "",
                    "usage_metadata": {"input_tokens": 2, "output_tokens": 0},
                }
            ]
        }
    )
    runtime = LangGraphResearchRuntime(
        _config(RuntimeArm.BARE),
        tools=[],
        bare_builder=lambda **_: graph,
    )

    result = await runtime.run(ResearchRequest(prompt="Research", thread_id="empty-final"))

    assert result.status is RunStatus.COMPLETED
    assert result.raw_final_assistant_content == ""
    assert result.final_text == ""
    assert result.completion_provenance is CompletionProvenance.ASSISTANT_MESSAGE


@pytest.mark.asyncio
async def test_total_token_budget_stops_before_a_subsequent_model_call():
    graph = CallbackDrivenGraph(
        [
            {"input_tokens": 3, "output_tokens": 1, "total_tokens": 4},
            {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2},
        ]
    )
    config = _config(RuntimeArm.BARE).model_copy(update={"max_total_tokens": 4})
    runtime = LangGraphResearchRuntime(
        config,
        tools=[],
        bare_builder=lambda **_: graph,
    )

    result = await runtime.run(ResearchRequest(prompt="Research", thread_id="token-budget"))

    assert result.status is RunStatus.APPARATUS_FAILURE
    assert result.failure is not None
    assert result.failure.exception_type == "TotalTokenBudgetExceededError"
    assert result.metrics.model_calls == 1
    assert result.metrics.total_tokens == 4


def test_default_local_runtime_constructs_exact_openai_compatible_model(monkeypatch):
    calls = []
    sentinel_model = object()

    def init_chat_model(model, **kwargs):
        calls.append((model, kwargs))
        return sentinel_model

    builder_calls = []
    graph = FakeGraph()
    monkeypatch.setattr("langchain.chat_models.init_chat_model", init_chat_model)
    monkeypatch.setattr(
        runtime_module,
        "_default_bare_builder",
        lambda **kwargs: builder_calls.append(kwargs) or graph,
    )
    config = RuntimeConfig(
        arm=RuntimeArm.BARE,
        model="legislative-qwen3.5:27b-q3-text-16k",
        provider="local_openai_compatible",
        endpoint="http://127.0.0.1:11434/v1",
        model_digest="5" * 64,
        tool_names=(),
        system_prompt="Use evidence.",
        decoding={"temperature": 0.0, "top_p": 1.0, "top_k": None, "seed": 42},
    )

    LangGraphResearchRuntime(config, tools=[])

    assert calls == [
        (
            "legislative-qwen3.5:27b-q3-text-16k",
            {
                "model_provider": "openai",
                "base_url": "http://127.0.0.1:11434/v1",
                "api_key": "ollama",
                "max_retries": 0,
                "timeout": 600.0,
                "temperature": 0.0,
                "top_p": 1.0,
                "seed": 42,
            },
        )
    ]
    assert builder_calls[0]["model"] is sentinel_model


@pytest.mark.asyncio
async def test_callback_enforces_run_wide_model_call_limit():
    graph = CallbackDrivenGraph([{"input_tokens": 1, "output_tokens": 0, "total_tokens": 1}] * 3)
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
    assert result.invocation_started is True
    assert result.terminal_phase is TerminalPhase.GRAPH_EXCEPTION
    assert result.accounting_available is True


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
    assert result.raw_final_assistant_content == "finished"
    assert result.completion_provenance is CompletionProvenance.ASSISTANT_MESSAGE
    assert result.terminal_phase is TerminalPhase.COMPLETED
    assert result.accounting_available is True
    assert result.metrics.total_tokens == 4
    assert result.failure is None
