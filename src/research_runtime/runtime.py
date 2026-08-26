"""Thin LangGraph/Deep Agents implementation of the research-runtime contract."""

from __future__ import annotations

import asyncio
import json
import traceback
from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from threading import Lock
from time import perf_counter
from typing import Any, Protocol

import httpx
import openai
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.outputs import LLMResult

from src.research_runtime.contracts import (
    ApparatusFailure,
    CompletionProvenance,
    ContentFingerprint,
    FailureKind,
    ModelCallTrace,
    ProviderCallTrace,
    RefusalEvidencePolicy,
    ResearchRequest,
    ResearchRunResult,
    RunMetrics,
    RunStatus,
    RuntimeArm,
    RuntimeConfig,
    TerminalPhase,
    TraceEvent,
    TraceEventType,
)

LEGISLATIVE_RESEARCH_POLICY = """
Every material factual claim must be supported by a legislative research tool result. Distinguish
an answer from a refusal and from missing or incomplete evidence. Never invent a vote, count,
member identity, bill fact, or source. Complete the requested structured response only after using
the available evidence tools; preserve uncertainty when the evidence is incomplete.
""".strip()

GraphBuilder = Callable[..., Any]


class ProviderTraceRecorder(Protocol):
    def create_async_client(self, *, timeout_seconds: float) -> httpx.AsyncClient: ...

    def capture_session(self) -> AbstractAsyncContextManager[None]: ...

    def snapshot(self) -> tuple[ProviderCallTrace, ...]: ...


@dataclass
class _ActiveModelCall:
    sequence: int
    request_message_shapes: tuple[dict[str, Any], ...]
    started: float
    overlapped_call: bool


class ModelCallBudgetExceededError(RuntimeError):
    """Raised before a run starts more model calls than its contract allows."""


class TotalTokenBudgetExceededError(RuntimeError):
    """Raised before another call, or after one unavoidable over-budget response."""


class _RunAccountingCallback(BaseCallbackHandler):
    """Aggregate model calls and usage across the whole graph, including subagents."""

    raise_error = True
    run_inline = True

    def __init__(self, max_model_calls: int, max_total_tokens: int | None) -> None:
        self._max_model_calls = max_model_calls
        self._max_total_tokens = max_total_tokens
        self._lock = Lock()
        self.model_calls = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.accounting_available = False
        self.last_assistant_content: str | None = None
        self.last_request_message_shapes: tuple[dict[str, Any], ...] = ()
        self._active_calls: dict[Any, _ActiveModelCall] = {}
        self._model_call_traces: list[ModelCallTrace] = []

    def on_chat_model_start(
        self,
        serialized: dict[str, Any],
        messages: list[list[Any]],
        **kwargs: Any,
    ) -> None:
        del serialized
        if len(messages) != 1:
            raise RuntimeError("batched model callbacks cannot be correlated safely")
        run_id = kwargs.get("run_id")
        batch = messages[0]
        shapes = tuple(_request_message_shape(message) for message in batch)
        with self._lock:
            self.last_request_message_shapes = shapes
            if (
                self._max_total_tokens is not None
                and self.input_tokens + self.output_tokens >= self._max_total_tokens
            ):
                raise TotalTokenBudgetExceededError(
                    "total-token limit reached before another model call: "
                    f"{self.input_tokens + self.output_tokens} >= {self._max_total_tokens}"
                )
            self.model_calls += 1
            if self.model_calls > self._max_model_calls:
                raise ModelCallBudgetExceededError(
                    f"model-call limit exceeded: {self.model_calls} > {self._max_model_calls}"
                )
            overlapped = bool(self._active_calls)
            if overlapped:
                for state in self._active_calls.values():
                    state.overlapped_call = True
            self._active_calls[run_id] = _ActiveModelCall(
                sequence=self.model_calls,
                request_message_shapes=shapes,
                started=perf_counter(),
                overlapped_call=overlapped,
            )

    def on_llm_end(self, response: LLMResult, **kwargs: Any) -> None:
        if len(response.generations) != 1 or len(response.generations[0]) != 1:
            raise RuntimeError("batched model generations cannot be correlated safely")
        run_id = kwargs.get("run_id")
        input_tokens = output_tokens = 0
        found_message_usage = False
        call_accounting_available = False
        diagnostic_message = None
        diagnostic_generation = None
        for candidates in response.generations:
            if not candidates:
                continue
            generation = candidates[0]
            message = getattr(generation, "message", None)
            if diagnostic_message is None:
                diagnostic_message = message
                diagnostic_generation = generation
            content = _text_content(getattr(message, "content", None))
            if content is not None and not (getattr(message, "tool_calls", None) or ()):
                self.last_assistant_content = content
            usage = getattr(message, "usage_metadata", None)
            if not isinstance(usage, dict) or not any(
                key in usage for key in ("input_tokens", "output_tokens", "total_tokens")
            ):
                continue
            found_message_usage = True
            call_accounting_available = True
            input_tokens += int(usage.get("input_tokens", 0) or 0)
            output_tokens += int(usage.get("output_tokens", 0) or 0)

        if not found_message_usage:
            token_usage = (response.llm_output or {}).get("token_usage", {})
            if isinstance(token_usage, dict):
                call_accounting_available = bool(token_usage)
                input_tokens = int(
                    token_usage.get("input_tokens", token_usage.get("prompt_tokens", 0)) or 0
                )
                output_tokens = int(
                    token_usage.get("output_tokens", token_usage.get("completion_tokens", 0)) or 0
                )

        with self._lock:
            self.accounting_available = self.accounting_available or call_accounting_available
            self.input_tokens += input_tokens
            self.output_tokens += output_tokens
            total_tokens = self.input_tokens + self.output_tokens
            state = self._active_calls.pop(run_id, None)
            if state is None:
                state = _ActiveModelCall(
                    sequence=len(self._model_call_traces) + 1,
                    request_message_shapes=(),
                    started=perf_counter(),
                    overlapped_call=False,
                )
            self._model_call_traces.append(
                _model_call_trace(
                    state,
                    diagnostic_message,
                    diagnostic_generation,
                    response,
                    input_tokens=input_tokens if call_accounting_available else None,
                    output_tokens=output_tokens if call_accounting_available else None,
                )
            )
        if self._max_total_tokens is not None and total_tokens > self._max_total_tokens:
            raise TotalTokenBudgetExceededError(
                f"total-token limit exceeded: {total_tokens} > {self._max_total_tokens}"
            )

    def on_llm_error(self, error: BaseException, **kwargs: Any) -> None:
        run_id = kwargs.get("run_id")
        with self._lock:
            state = self._active_calls.pop(run_id, None)
            if state is None:
                return
            self._model_call_traces.append(
                ModelCallTrace(
                    sequence=state.sequence,
                    request_message_shapes=state.request_message_shapes,
                    parsed_content=ContentFingerprint.from_text(None),
                    parsed_reasoning=ContentFingerprint.from_text(None),
                    tool_call_count=0,
                    latency_ms=max(0, (perf_counter() - state.started) * 1000),
                    overlapped_call=state.overlapped_call,
                    error_type=type(error).__name__,
                    error_message=str(error),
                )
            )

    def model_call_traces(self) -> tuple[ModelCallTrace, ...]:
        with self._lock:
            return tuple(sorted(self._model_call_traces, key=lambda trace: trace.sequence))

    def metrics(self, latency_ms: float) -> RunMetrics:
        with self._lock:
            return RunMetrics(
                latency_ms=latency_ms,
                model_calls=self.model_calls,
                input_tokens=self.input_tokens,
                output_tokens=self.output_tokens,
                total_tokens=self.input_tokens + self.output_tokens,
            )


def _default_bare_builder(**kwargs: Any) -> Any:
    from langchain.agents import create_agent

    return create_agent(**kwargs)


def _default_deep_builder(**kwargs: Any) -> Any:
    from deepagents import create_deep_agent

    return create_deep_agent(**kwargs)


def _provider_model(
    config: RuntimeConfig,
    *,
    http_async_client: httpx.AsyncClient | None = None,
) -> Any:
    from langchain.chat_models import init_chat_model

    decoding = config.decoding
    if decoding is not None and decoding.top_k is not None:
        raise ValueError("runtime requests cannot apply decoding.top_k")
    decoding_kwargs = (
        {
            "temperature": decoding.temperature,
            "top_p": decoding.top_p,
            "seed": decoding.seed,
        }
        if decoding is not None
        else {}
    )
    if config.provider == "local_openai_compatible":
        client_kwargs = (
            {"http_async_client": http_async_client} if http_async_client is not None else {}
        )
        return init_chat_model(
            config.model,
            model_provider="openai",
            base_url=config.endpoint,
            api_key="ollama",
            max_retries=0,
            timeout=config.timeout_seconds,
            **client_kwargs,
            **decoding_kwargs,
        )
    provider_kwargs = (
        {} if config.provider in {"auto", "hosted"} else {"model_provider": config.provider}
    )
    return init_chat_model(
        config.model,
        max_retries=0,
        **provider_kwargs,
        **decoding_kwargs,
    )


def _first_string(*values: Any) -> str | None:
    for value in values:
        if value is not None:
            return str(value)
    return None


def _reasoning_content(message: Any) -> str | None:
    if message is None:
        return None
    additional = getattr(message, "additional_kwargs", None) or {}
    metadata = getattr(message, "response_metadata", None) or {}
    return _text_content(
        additional.get(
            "reasoning_content",
            additional.get("reasoning", metadata.get("reasoning_content")),
        )
    )


def _model_call_trace(
    state: _ActiveModelCall,
    message: Any,
    generation: Any,
    response: LLMResult,
    *,
    input_tokens: int | None,
    output_tokens: int | None,
) -> ModelCallTrace:
    content = _text_content(getattr(message, "content", None))
    reasoning = _reasoning_content(message)
    metadata = getattr(message, "response_metadata", None) or {}
    generation_info = getattr(generation, "generation_info", None) or {}
    llm_output = response.llm_output or {}
    tool_calls = getattr(message, "tool_calls", None) or ()
    return ModelCallTrace(
        sequence=state.sequence,
        request_message_shapes=state.request_message_shapes,
        parsed_content=ContentFingerprint.from_text(content),
        parsed_reasoning=ContentFingerprint.from_text(reasoning),
        tool_call_count=len(tool_calls),
        finish_reason=_first_string(
            metadata.get("finish_reason"),
            generation_info.get("finish_reason"),
            llm_output.get("finish_reason"),
        ),
        provider_model=_first_string(
            metadata.get("model_name"),
            metadata.get("model"),
            llm_output.get("model_name"),
            llm_output.get("model"),
        ),
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        latency_ms=max(0, (perf_counter() - state.started) * 1000),
        overlapped_call=state.overlapped_call,
    )


def _value(message: Any, key: str, default: Any = None) -> Any:
    if isinstance(message, dict):
        return message.get(key, default)
    return getattr(message, key, default)


def _message_type(message: Any) -> str:
    value = _value(message, "type", "")
    return str(value).casefold()


def _request_message_shape(message: Any) -> dict[str, Any]:
    message_type = _message_type(message)
    role = str(_value(message, "role", "") or message_type).casefold()
    role = {"human": "user", "ai": "assistant"}.get(role, role or "unknown")
    content = _text_content(_value(message, "content"))
    tool_calls = _value(message, "tool_calls", ()) or ()
    return {
        "role": role,
        "content_bytes": len(content.encode("utf-8")) if content is not None else 0,
        "tool_call_count": len(tool_calls),
        "tool_call_id_present": bool(_value(message, "tool_call_id")),
    }


def _text_content(content: Any) -> str | None:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        saw_text = False
        for block in content:
            if isinstance(block, str):
                parts.append(block)
                saw_text = True
            elif isinstance(block, dict) and block.get("type") in {"text", "output_text"}:
                parts.append(str(block.get("text", "")))
                saw_text = True
        return "".join(parts) if saw_text else None
    return None


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    try:
        json.dumps(value)
    except TypeError:
        return str(value)
    return value


def _failure_kind(exc: Exception) -> FailureKind:
    if isinstance(exc, (ModelCallBudgetExceededError, TotalTokenBudgetExceededError)):
        return FailureKind.CONTRACT
    name = type(exc).__name__.casefold()
    if (
        isinstance(exc, (TimeoutError, ConnectionError))
        or isinstance(exc, (openai.OpenAIError, httpx.HTTPError))
        or isinstance(getattr(exc, "status_code", None), int)
        or any(token in name for token in ("api", "auth", "ratelimit", "http", "provider"))
    ):
        return FailureKind.PROVIDER
    return FailureKind.RUNTIME


class LangGraphResearchRuntime:
    """Keep LangChain and Deep Agents behind one stable application-owned seam."""

    def __init__(
        self,
        config: RuntimeConfig,
        *,
        tools: Sequence[Any],
        response_format: Any = None,
        model: Any = None,
        provider_trace_recorder: ProviderTraceRecorder | None = None,
        bare_builder: GraphBuilder | None = None,
        deep_builder: GraphBuilder | None = None,
    ) -> None:
        self.config = config
        self._provider_trace_recorder = provider_trace_recorder
        self._provider_http_client: httpx.AsyncClient | None = None
        self._expects_structured_response = response_format is not None
        default_builder_selected = (config.arm is RuntimeArm.BARE and bare_builder is None) or (
            config.arm is not RuntimeArm.BARE and deep_builder is None
        )
        if provider_trace_recorder is not None:
            if config.provider != "local_openai_compatible":
                raise ValueError("provider tracing requires a local OpenAI-compatible provider")
            if model is not None or not default_builder_selected:
                raise ValueError(
                    "provider tracing requires the default local provider model construction"
                )
            self._provider_http_client = provider_trace_recorder.create_async_client(
                timeout_seconds=config.timeout_seconds
            )
        effective_model = (
            _provider_model(config, http_async_client=self._provider_http_client)
            if model is None and default_builder_selected
            else (model if model is not None else config.model)
        )
        self._graph = self._build_graph(
            tools=tools,
            response_format=response_format,
            model=effective_model,
            bare_builder=bare_builder or _default_bare_builder,
            deep_builder=deep_builder or _default_deep_builder,
        )

    def _build_graph(
        self,
        *,
        tools: Sequence[Any],
        response_format: Any,
        model: Any,
        bare_builder: GraphBuilder,
        deep_builder: GraphBuilder,
    ) -> Any:
        from langchain.agents.middleware import ModelCallLimitMiddleware

        system_prompt = self.config.system_prompt
        if self.config.arm is RuntimeArm.DEEP_LEGISLATIVE:
            system_prompt = f"{system_prompt.rstrip()}\n\n{LEGISLATIVE_RESEARCH_POLICY}"
        kwargs = {
            "model": model,
            "tools": list(tools),
            "system_prompt": system_prompt,
            "middleware": [
                ModelCallLimitMiddleware(
                    run_limit=self.config.max_model_calls,
                    exit_behavior="end",
                )
            ],
        }
        if response_format is not None:
            kwargs["response_format"] = response_format
        if self.config.arm is RuntimeArm.BARE:
            return bare_builder(**kwargs)
        return deep_builder(**kwargs)

    async def run(self, request: ResearchRequest) -> ResearchRunResult:
        if self._provider_trace_recorder is not None:
            async with self._provider_trace_recorder.capture_session():
                return await self._run_once(request)
        return await self._run_once(request)

    async def _run_once(self, request: ResearchRequest) -> ResearchRunResult:
        started = perf_counter()
        accounting = _RunAccountingCallback(
            self.config.max_model_calls,
            self.config.max_total_tokens,
        )
        try:
            state = await asyncio.wait_for(
                self._graph.ainvoke(
                    {"messages": [{"role": "user", "content": request.prompt}]},
                    config={
                        "configurable": {"thread_id": request.thread_id},
                        "callbacks": [accounting],
                    },
                ),
                timeout=self.config.timeout_seconds,
            )
            return self._result_from_state(request, state, started, accounting)
        except Exception as exc:  # the total outcome contract records, rather than hides, failure
            latency_ms = (perf_counter() - started) * 1000
            raw_content = accounting.last_assistant_content
            exception_trace = traceback.format_exc()
            if accounting.last_request_message_shapes:
                exception_trace += "\nProvider request message shapes:\n" + json.dumps(
                    accounting.last_request_message_shapes,
                    indent=2,
                    sort_keys=True,
                )
            return ResearchRunResult(
                status=RunStatus.APPARATUS_FAILURE,
                config=self.config,
                request=request,
                metrics=accounting.metrics(latency_ms),
                failure=ApparatusFailure(
                    kind=_failure_kind(exc),
                    message=str(exc),
                    exception_type=type(exc).__name__,
                ),
                invocation_started=True,
                terminal_phase=TerminalPhase.GRAPH_EXCEPTION,
                raw_final_assistant_content=raw_content,
                completion_provenance=(
                    CompletionProvenance.CALLBACK_GENERATION
                    if raw_content is not None
                    else CompletionProvenance.NONE
                ),
                accounting_available=accounting.accounting_available,
                exception_trace=exception_trace,
                model_call_traces=accounting.model_call_traces(),
                provider_call_traces=self._provider_call_traces(),
            )

    async def aclose(self) -> None:
        """Close the owned provider client after a traced runtime is no longer needed."""

        if self._provider_http_client is not None:
            await self._provider_http_client.aclose()
            self._provider_http_client = None

    def _provider_call_traces(self) -> tuple[ProviderCallTrace, ...]:
        if self._provider_trace_recorder is None:
            return ()
        return tuple(self._provider_trace_recorder.snapshot())

    def _result_from_state(
        self,
        request: ResearchRequest,
        state: dict[str, Any],
        started: float,
        accounting: _RunAccountingCallback,
    ) -> ResearchRunResult:
        messages = list(state.get("messages", ()))
        trace: list[TraceEvent] = []
        final_text: str | None = None
        input_tokens = output_tokens = model_calls = 0
        message_accounting_available = False

        for message in messages:
            message_type = _message_type(message)
            raw_usage = _value(message, "usage_metadata")
            usage = raw_usage or {}
            if isinstance(usage, dict) and any(
                key in usage for key in ("input_tokens", "output_tokens", "total_tokens")
            ):
                message_accounting_available = True
                input_tokens += int(usage.get("input_tokens", 0) or 0)
                output_tokens += int(usage.get("output_tokens", 0) or 0)

            tool_calls = _value(message, "tool_calls", ()) or ()
            if message_type in {"ai", "assistant"}:
                model_calls += 1
                for tool_call in tool_calls:
                    call_id = _value(tool_call, "id")
                    name = _value(tool_call, "name")
                    arguments = _value(tool_call, "args", {}) or {}
                    trace.append(
                        TraceEvent(
                            sequence=len(trace),
                            type=TraceEventType.TOOL_CALL,
                            call_id=str(call_id) if call_id is not None else None,
                            name=str(name) if name is not None else None,
                            arguments=dict(arguments),
                        )
                    )
                text = _text_content(_value(message, "content"))
                if text is not None and not tool_calls:
                    final_text = text
            elif message_type == "tool":
                status = _value(message, "status")
                trace.append(
                    TraceEvent(
                        sequence=len(trace),
                        type=TraceEventType.TOOL_RESULT,
                        call_id=_value(message, "tool_call_id"),
                        name=_value(message, "name"),
                        content=_jsonable(_value(message, "content")),
                        error="tool error" if status == "error" else None,
                    )
                )

        if final_text is not None:
            trace.append(
                TraceEvent(
                    sequence=len(trace),
                    type=TraceEventType.FINAL_RESPONSE,
                    content=final_text,
                )
            )

        latency_ms = (perf_counter() - started) * 1000
        message_metrics = RunMetrics(
            latency_ms=latency_ms,
            model_calls=model_calls,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=input_tokens + output_tokens,
        )
        callback_metrics = accounting.metrics(latency_ms)
        metrics = callback_metrics if callback_metrics.model_calls else message_metrics
        structured = _jsonable(state.get("structured_response"))
        structured_present = structured is not None
        completion_provenance = (
            CompletionProvenance.ASSISTANT_MESSAGE
            if final_text is not None
            else (
                CompletionProvenance.PROVIDER_STRUCTURED_RESPONSE
                if structured_present
                else CompletionProvenance.NONE
            )
        )
        observables = {
            "invocation_started": True,
            "raw_final_assistant_content": final_text,
            "completion_provenance": completion_provenance,
            "provider_structured_response_present": structured_present,
            "accounting_available": (
                accounting.accounting_available or message_accounting_available
            ),
            "model_call_traces": accounting.model_call_traces(),
            "provider_call_traces": self._provider_call_traces(),
        }
        tool_error = next((event for event in trace if event.error is not None), None)
        if tool_error is not None:
            tool_identity = tool_error.name or tool_error.call_id or "unknown tool"
            return ResearchRunResult(
                status=RunStatus.APPARATUS_FAILURE,
                config=self.config,
                request=request,
                trace=tuple(trace),
                metrics=metrics,
                failure=ApparatusFailure(
                    kind=FailureKind.TOOL,
                    message=f"{tool_identity} returned an error result",
                ),
                terminal_phase=TerminalPhase.CONTRACT_REJECTED,
                **observables,
            )
        if (
            _is_refusal(structured)
            and self.config.refusal_evidence_policy is RefusalEvidencePolicy.AUTHORITATIVE_PERSON_ID
        ):
            refusal_error = _authoritative_person_id_refusal_error(request, trace)
            if refusal_error is not None:
                return ResearchRunResult(
                    status=RunStatus.APPARATUS_FAILURE,
                    config=self.config,
                    request=request,
                    trace=tuple(trace),
                    metrics=metrics,
                    failure=ApparatusFailure(
                        kind=FailureKind.CONTRACT,
                        message=refusal_error,
                    ),
                    terminal_phase=TerminalPhase.CONTRACT_REJECTED,
                    **observables,
                )
        if self._expects_structured_response and structured is None:
            return ResearchRunResult(
                status=RunStatus.APPARATUS_FAILURE,
                config=self.config,
                request=request,
                trace=tuple(trace),
                metrics=metrics,
                failure=ApparatusFailure(
                    kind=FailureKind.CONTRACT,
                    message="runtime did not produce the required structured response",
                ),
                terminal_phase=TerminalPhase.CONTRACT_REJECTED,
                **observables,
            )
        status = RunStatus.REFUSED if _is_refusal(structured) else RunStatus.COMPLETED
        return ResearchRunResult(
            status=status,
            config=self.config,
            request=request,
            final_text=final_text,
            structured_response=structured,
            trace=tuple(trace),
            metrics=metrics,
            terminal_phase=TerminalPhase.COMPLETED,
            **observables,
        )


def _is_refusal(structured: Any) -> bool:
    return isinstance(structured, dict) and structured.get("refused") is True


def _authoritative_person_id_refusal_error(
    request: ResearchRequest,
    trace: Sequence[TraceEvent],
) -> str | None:
    expected = request.metadata.get("expected_refusal_evidence")
    if not isinstance(expected, dict):
        return "refusal requires expected person-ID evidence metadata"
    expected_person_id = expected.get("person_id")
    expected_congress = expected.get("congress")
    expected_chamber = expected.get("chamber")
    if not all(
        isinstance(value, str) and bool(value)
        for value in (expected_person_id, expected_congress, expected_chamber)
    ):
        return "refusal requires complete expected person-ID evidence metadata"

    calls = [
        event
        for event in trace
        if event.type is TraceEventType.TOOL_CALL and event.name == "get_person_by_id"
    ]
    results = [
        event
        for event in trace
        if event.type is TraceEventType.TOOL_RESULT and event.name == "get_person_by_id"
    ]
    if len(calls) != 1 or len(results) != 1:
        return "refusal requires exactly one get_person_by_id call and result"

    call = calls[0]
    result = results[0]
    if not call.call_id or result.call_id != call.call_id:
        return "refusal get_person_by_id result does not match its call"
    if call.arguments is None or any(
        call.arguments.get(key) != value
        for key, value in (
            ("person_id", expected_person_id),
            ("congress", expected_congress),
            ("chamber", expected_chamber),
        )
    ):
        return "refusal get_person_by_id call does not match the expected identity and scope"
    if result.error is not None:
        return "refusal get_person_by_id returned a tool error"

    payload = _json_object(result.content)
    if payload is None:
        return "refusal get_person_by_id result is not a JSON object"
    if (
        payload.get("status") != "not_found"
        or payload.get("person", object()) is not None
        or payload.get("scope") != {"congress": expected_congress, "chamber": expected_chamber}
        or payload.get("error") is not None
    ):
        return "refusal get_person_by_id result is not authoritative absence evidence"
    return None


def _json_object(content: Any) -> dict[str, Any] | None:
    if isinstance(content, dict):
        return content
    if not isinstance(content, str):
        return None
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


__all__ = [
    "LEGISLATIVE_RESEARCH_POLICY",
    "LangGraphResearchRuntime",
    "ModelCallBudgetExceededError",
    "TotalTokenBudgetExceededError",
]
