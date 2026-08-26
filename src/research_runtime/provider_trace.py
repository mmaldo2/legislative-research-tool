"""Raw-boundary tracing for diagnostic OpenAI-compatible model experiments.

Model-authored bodies remain untrusted bytes. Public trace records carry only lengths and
digests; callers that need forensic retention can persist ``raw_response_body`` separately in
an immutable diagnostic namespace.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from enum import StrEnum
from importlib.metadata import PackageNotFoundError, version
from threading import Lock
from time import perf_counter_ns
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict

from src.research_runtime.contracts import (
    ContentFingerprint,
    ModelCallTrace,
    ProviderCallTrace,
    RequestMessageShape,
)


class DiagnosticFailureMode(StrEnum):
    INSUFFICIENT_TRACE = "insufficient_trace"
    PROVIDER_ERROR = "provider_error"
    TRANSPORT_REJECTION = "transport_rejection"
    CAPACITY_TERMINATION = "capacity_termination"
    ADAPTER_CONTENT_LOSS = "adapter_content_loss"
    ADAPTER_CONTENT_MISMATCH = "adapter_content_mismatch"
    REASONING_ONLY = "reasoning_only"
    PARSER_REJECTION = "parser_rejection"
    EMPTY_PROVIDER_COMPLETION = "empty_provider_completion"
    CORRELATED_COMPLETION = "correlated_completion"


class DiagnosticClassification(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    mode: DiagnosticFailureMode
    trace_sufficient: bool
    reasons: tuple[str, ...] = ()
    coincident_modes: tuple[DiagnosticFailureMode, ...] = ()


def _value(value: Any, key: str, default: Any = None) -> Any:
    if isinstance(value, dict):
        return value.get(key, default)
    return getattr(value, key, default)


def _text_content(content: Any) -> str | None:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return None
    parts: list[str] = []
    saw_text = False
    for block in content:
        if isinstance(block, str):
            parts.append(block)
            saw_text = True
        elif isinstance(block, dict) and block.get("type") in {
            "text",
            "output_text",
            "reasoning",
            "reasoning_content",
        }:
            parts.append(str(block.get("text", block.get("content", ""))))
            saw_text = True
    return "".join(parts) if saw_text else None


def _message_shapes(messages: Any) -> tuple[RequestMessageShape, ...]:
    if not isinstance(messages, list):
        return ()
    shapes = []
    for message in messages:
        if not isinstance(message, dict):
            continue
        content = _text_content(message.get("content"))
        tool_calls = message.get("tool_calls") or ()
        shapes.append(
            RequestMessageShape(
                role=str(message.get("role") or "unknown").casefold(),
                content_bytes=len(content.encode("utf-8")) if content is not None else 0,
                tool_call_count=len(tool_calls),
                tool_call_id_present=bool(message.get("tool_call_id")),
            )
        )
    return tuple(shapes)


def _optional_nonnegative_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


class OpenAICompatibleTraceRecorder:
    """Observe each request and response before the OpenAI/LangChain adapters parse it."""

    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._lock = Lock()
        self._session_lock = asyncio.Lock()
        self._transport = transport
        self._traces: dict[int, ProviderCallTrace] = {}
        self._raw_response_bodies: dict[int, bytes] = {}
        self._next_sequence = 0

    @property
    def event_hooks(self) -> dict[str, list[Any]]:
        return {"request": [self.on_request], "response": [self.on_response]}

    def create_async_client(self, *, timeout_seconds: float) -> httpx.AsyncClient:
        """Create the exact client whose raw boundary this recorder observes."""

        return httpx.AsyncClient(
            transport=self._transport,
            event_hooks=self.event_hooks,
            trust_env=False,
            timeout=httpx.Timeout(timeout_seconds),
        )

    @asynccontextmanager
    async def capture_session(self) -> AsyncIterator[None]:
        """Serialize and reset runs so ordinal correlation cannot cross run boundaries."""

        async with self._session_lock:
            self.reset()
            yield

    async def on_request(self, request: httpx.Request) -> None:
        raw = request.content
        try:
            payload = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError, TypeError):
            payload = None
        with self._lock:
            self._next_sequence += 1
            sequence = self._next_sequence
        request.extensions["legislative_trace_sequence"] = sequence
        request.extensions["legislative_trace_started_ns"] = perf_counter_ns()
        trace = ProviderCallTrace(
            sequence=sequence,
            method=request.method,
            url_path=request.url.path,
            request_body=ContentFingerprint.from_bytes(raw),
            request_message_shapes=_message_shapes(_value(payload, "messages", [])),
            request_model=(
                str(_value(payload, "model")) if _value(payload, "model") is not None else None
            ),
            response_received=False,
            response_body=ContentFingerprint.from_bytes(None),
            response_json_valid=None,
            provider_content=ContentFingerprint.from_text(None),
            provider_reasoning=ContentFingerprint.from_text(None),
            tool_call_count=0,
            latency_ms=0,
        )
        with self._lock:
            self._traces[sequence] = trace

    async def on_response(self, response: httpx.Response) -> None:
        await response.aread()
        sequence = response.request.extensions.get("legislative_trace_sequence")
        if not isinstance(sequence, int):
            return
        started_ns = response.request.extensions.get("legislative_trace_started_ns")
        latency_ms = (
            max(0, perf_counter_ns() - started_ns) / 1_000_000 if isinstance(started_ns, int) else 0
        )
        raw = response.content
        try:
            payload = json.loads(raw)
            json_valid = True
        except (json.JSONDecodeError, UnicodeDecodeError, TypeError):
            payload = None
            json_valid = False
        choices = _value(payload, "choices", [])
        choice = choices[0] if isinstance(choices, list) and choices else {}
        message = _value(choice, "message", {}) or {}
        content = _text_content(_value(message, "content"))
        reasoning = _text_content(
            _value(
                message,
                "reasoning_content",
                _value(message, "reasoning", _value(payload, "reasoning_content")),
            )
        )
        tool_calls = _value(message, "tool_calls", ()) or ()
        usage = _value(payload, "usage", {}) or {}
        with self._lock:
            pending = self._traces[sequence]
            self._raw_response_bodies[sequence] = raw
            self._traces[sequence] = pending.model_copy(
                update={
                    "response_received": True,
                    "status_code": response.status_code,
                    "response_body": ContentFingerprint.from_bytes(raw),
                    "response_json_valid": json_valid,
                    "provider_content": ContentFingerprint.from_text(content),
                    "provider_reasoning": ContentFingerprint.from_text(reasoning),
                    "tool_call_count": len(tool_calls),
                    "finish_reason": (
                        str(_value(choice, "finish_reason"))
                        if _value(choice, "finish_reason") is not None
                        else None
                    ),
                    "response_model": (
                        str(_value(payload, "model"))
                        if _value(payload, "model") is not None
                        else None
                    ),
                    "system_fingerprint": (
                        str(_value(payload, "system_fingerprint"))
                        if _value(payload, "system_fingerprint") is not None
                        else None
                    ),
                    "request_id": response.headers.get("x-request-id")
                    or (str(_value(payload, "id")) if _value(payload, "id") else None),
                    "input_tokens": _optional_nonnegative_int(
                        _value(usage, "prompt_tokens", _value(usage, "input_tokens"))
                    ),
                    "output_tokens": _optional_nonnegative_int(
                        _value(usage, "completion_tokens", _value(usage, "output_tokens"))
                    ),
                    "total_tokens": _optional_nonnegative_int(_value(usage, "total_tokens")),
                    "prompt_eval_duration_ns": _optional_nonnegative_int(
                        _value(payload, "prompt_eval_duration")
                    ),
                    "eval_duration_ns": _optional_nonnegative_int(_value(payload, "eval_duration")),
                    "latency_ms": latency_ms,
                }
            )

    def snapshot(self) -> tuple[ProviderCallTrace, ...]:
        with self._lock:
            return tuple(self._traces[key] for key in sorted(self._traces))

    def reset(self) -> None:
        """Release the previous run's raw bodies before arming the next run."""

        with self._lock:
            self._traces.clear()
            self._raw_response_bodies.clear()
            self._next_sequence = 0

    def raw_response_body(self, sequence: int) -> bytes | None:
        with self._lock:
            return self._raw_response_bodies.get(sequence)


def _package_version(package: str) -> str:
    try:
        return version(package)
    except PackageNotFoundError:
        return "unavailable"


async def probe_openai_compatible_trace_path() -> dict[str, Any]:
    """Exercise the installed httpx -> OpenAI SDK -> LangChain adapter chain without a model."""

    from langchain_core.messages import HumanMessage
    from langchain_openai import ChatOpenAI

    response_payload = {
        "id": "trace-probe",
        "object": "chat.completion",
        "created": 1,
        "model": "trace-probe",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": "probe-ok"},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 2, "completion_tokens": 1, "total_tokens": 3},
    }

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=response_payload, request=request)

    recorder = OpenAICompatibleTraceRecorder()
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        event_hooks=recorder.event_hooks,
        trust_env=False,
    ) as client:
        model = ChatOpenAI(
            model="trace-probe",
            api_key="local-probe",
            base_url="http://trace-probe.invalid/v1",
            http_async_client=client,
            max_retries=0,
        )
        message = await model.ainvoke([HumanMessage(content="probe")])
    traces = recorder.snapshot()
    trace = traces[0] if len(traces) == 1 else None
    adapter_content = _text_content(getattr(message, "content", None))
    adapter_fingerprint = ContentFingerprint.from_text(adapter_content)
    response_metadata = getattr(message, "response_metadata", None) or {}
    usage_metadata = getattr(message, "usage_metadata", None) or {}
    checks = {
        "adapter_content_matches_provider": bool(
            trace is not None
            and trace.provider_content.present
            and trace.provider_content.sha256 == adapter_fingerprint.sha256
        ),
        "finish_reason_captured": bool(
            trace is not None
            and trace.finish_reason == "stop"
            and response_metadata.get("finish_reason") == "stop"
        ),
        "per_call_usage_captured": bool(
            trace is not None
            and trace.input_tokens == 2
            and trace.output_tokens == 1
            and usage_metadata.get("input_tokens") == 2
            and usage_metadata.get("output_tokens") == 1
        ),
        "raw_response_captured": bool(
            trace is not None
            and trace.response_body.sha256 is not None
            and recorder.raw_response_body(trace.sequence) is not None
        ),
    }
    return {
        "schema_version": "openai-compatible-instrumentation-probe/v1",
        "valid": all(checks.values()),
        "checks": checks,
        "versions": {
            package: _package_version(package)
            for package in ("httpx", "openai", "langchain-core", "langchain-openai")
        },
        "provider_trace": trace.model_dump(mode="json") if trace is not None else None,
        "adapter_content": adapter_fingerprint.model_dump(mode="json"),
    }


def trace_sufficiency_errors(
    model_traces: tuple[ModelCallTrace, ...],
    provider_traces: tuple[ProviderCallTrace, ...],
) -> tuple[str, ...]:
    errors: list[str] = []
    if not model_traces:
        errors.append("no model calls were observed")
    if len(model_traces) != len(provider_traces):
        errors.append(
            f"model/provider call count mismatch: {len(model_traces)} != {len(provider_traces)}"
        )
        return tuple(errors)
    for model_trace, provider_trace in zip(model_traces, provider_traces):
        if model_trace.sequence != provider_trace.sequence:
            errors.append(
                f"model/provider call sequence mismatch: {model_trace.sequence} != "
                f"{provider_trace.sequence}"
            )
            continue
        sequence = model_trace.sequence
        if model_trace.overlapped_call:
            errors.append(
                f"model call {sequence} overlapped another call; ordinal correlation is ambiguous"
            )
        if model_trace.request_message_shapes != provider_trace.request_message_shapes:
            errors.append(f"model/provider request shapes differ for call {sequence}")
        if (
            model_trace.provider_model is not None
            and provider_trace.response_model is not None
            and model_trace.provider_model != provider_trace.response_model
        ):
            errors.append(f"model/provider response model differs for call {sequence}")
        if (
            model_trace.finish_reason is not None
            and provider_trace.finish_reason is not None
            and model_trace.finish_reason != provider_trace.finish_reason
        ):
            errors.append(f"model/provider finish reason differs for call {sequence}")
        if model_trace.tool_call_count != provider_trace.tool_call_count:
            errors.append(f"model/provider tool-call count differs for call {sequence}")
        if (
            model_trace.input_tokens is not None
            and provider_trace.input_tokens is not None
            and model_trace.input_tokens != provider_trace.input_tokens
        ):
            errors.append(f"model/provider input-token count differs for call {sequence}")
        if (
            model_trace.output_tokens is not None
            and provider_trace.output_tokens is not None
            and model_trace.output_tokens != provider_trace.output_tokens
        ):
            errors.append(f"model/provider output-token count differs for call {sequence}")
        if not provider_trace.response_received:
            errors.append(f"provider call {sequence} has no captured response")
        elif provider_trace.response_body.sha256 is None:
            errors.append(f"provider call {sequence} has no raw response digest")
        elif (
            provider_trace.status_code is not None
            and provider_trace.status_code < 400
            and provider_trace.response_json_valid is not True
        ):
            errors.append(f"provider call {sequence} success body is not captured JSON")
        if model_trace.error_type is None and provider_trace.finish_reason is None:
            errors.append(f"provider call {sequence} has no finish reason")
        if model_trace.error_type is None and (
            provider_trace.input_tokens is None or provider_trace.output_tokens is None
        ):
            errors.append(f"provider call {sequence} has incomplete per-call token usage")
    return tuple(errors)


def classify_diagnostic_failure(
    model_traces: tuple[ModelCallTrace, ...],
    provider_traces: tuple[ProviderCallTrace, ...],
    *,
    parser_error: str | None,
) -> DiagnosticClassification:
    errors = trace_sufficiency_errors(model_traces, provider_traces)
    if errors:
        return DiagnosticClassification(
            mode=DiagnosticFailureMode.INSUFFICIENT_TRACE,
            trace_sufficient=False,
            reasons=errors,
        )
    model_trace = model_traces[-1]
    provider_trace = provider_traces[-1]
    if provider_trace.status_code is not None and provider_trace.status_code >= 400:
        mode = (
            DiagnosticFailureMode.TRANSPORT_REJECTION
            if provider_trace.status_code < 500
            else DiagnosticFailureMode.PROVIDER_ERROR
        )
        return DiagnosticClassification(
            mode=mode,
            trace_sufficient=True,
            reasons=(f"provider returned HTTP {provider_trace.status_code}",),
        )
    finish_reason = (provider_trace.finish_reason or model_trace.finish_reason or "").casefold()
    capacity_terminated = finish_reason in {
        "length",
        "max_tokens",
        "context_length",
        "context_window",
    }
    capacity_signal = (DiagnosticFailureMode.CAPACITY_TERMINATION,) if capacity_terminated else ()
    provider_content = provider_trace.provider_content
    parsed_content = model_trace.parsed_content
    if provider_content.byte_count and not parsed_content.byte_count:
        return DiagnosticClassification(
            mode=DiagnosticFailureMode.ADAPTER_CONTENT_LOSS,
            trace_sufficient=True,
            reasons=("provider content was nonempty but adapter content was empty",),
            coincident_modes=capacity_signal,
        )
    if (
        provider_content.present
        and parsed_content.present
        and provider_content.sha256 != parsed_content.sha256
    ):
        return DiagnosticClassification(
            mode=DiagnosticFailureMode.ADAPTER_CONTENT_MISMATCH,
            trace_sufficient=True,
            reasons=("provider and adapter content digests differ",),
            coincident_modes=capacity_signal,
        )
    if capacity_terminated:
        return DiagnosticClassification(
            mode=DiagnosticFailureMode.CAPACITY_TERMINATION,
            trace_sufficient=True,
            reasons=(f"provider finish reason was {finish_reason}",),
        )
    if not provider_content.byte_count and provider_trace.provider_reasoning.byte_count:
        return DiagnosticClassification(
            mode=DiagnosticFailureMode.REASONING_ONLY,
            trace_sufficient=True,
            reasons=("provider returned reasoning bytes without answer content",),
        )
    if parser_error is not None:
        return DiagnosticClassification(
            mode=DiagnosticFailureMode.PARSER_REJECTION,
            trace_sufficient=True,
            reasons=(parser_error,),
        )
    if not provider_content.byte_count:
        return DiagnosticClassification(
            mode=DiagnosticFailureMode.EMPTY_PROVIDER_COMPLETION,
            trace_sufficient=True,
            reasons=("provider returned no answer or reasoning bytes",),
        )
    return DiagnosticClassification(
        mode=DiagnosticFailureMode.CORRELATED_COMPLETION,
        trace_sufficient=True,
    )


__all__ = [
    "DiagnosticClassification",
    "DiagnosticFailureMode",
    "OpenAICompatibleTraceRecorder",
    "classify_diagnostic_failure",
    "probe_openai_compatible_trace_path",
    "trace_sufficiency_errors",
]
