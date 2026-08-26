import json

import httpx
import pytest

from src.research_runtime.contracts import (
    ContentFingerprint,
    ModelCallTrace,
    ProviderCallTrace,
)
from src.research_runtime.provider_trace import (
    DiagnosticFailureMode,
    OpenAICompatibleTraceRecorder,
    classify_diagnostic_failure,
    probe_openai_compatible_trace_path,
    trace_sufficiency_errors,
)


def _fingerprint(text: str | None) -> ContentFingerprint:
    return ContentFingerprint.from_text(text)


@pytest.mark.asyncio
async def test_openai_compatible_recorder_captures_raw_boundary_and_safe_metadata() -> None:
    response_payload = {
        "id": "chatcmpl-test",
        "model": "local-qwen",
        "choices": [
            {
                "finish_reason": "stop",
                "message": {
                    "role": "assistant",
                    "content": '{"answer":"private model text"}',
                    "reasoning_content": "private chain of thought",
                    "tool_calls": [],
                },
            }
        ],
        "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
        "prompt_eval_duration": 2_000_000_000,
        "eval_duration": 4_000_000_000,
    }
    raw_response = json.dumps(response_payload).encode()

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=raw_response, request=request)

    recorder = OpenAICompatibleTraceRecorder()
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        event_hooks=recorder.event_hooks,
    ) as client:
        await client.post(
            "http://127.0.0.1:11434/v1/chat/completions",
            json={
                "model": "local-qwen",
                "messages": [{"role": "user", "content": "private prompt"}],
            },
        )

    (trace,) = recorder.snapshot()
    assert trace.sequence == 1
    assert trace.response_received is True
    assert trace.status_code == 200
    assert trace.request_model == "local-qwen"
    assert trace.request_message_shapes[0].content_bytes == len("private prompt")
    assert trace.provider_content == _fingerprint('{"answer":"private model text"}')
    assert trace.provider_reasoning == _fingerprint("private chain of thought")
    assert trace.finish_reason == "stop"
    assert trace.input_tokens == 100
    assert trace.output_tokens == 20
    assert trace.eval_duration_ns == 4_000_000_000
    assert trace.response_body.byte_count == len(raw_response)
    assert recorder.raw_response_body(1) == raw_response
    serialized = trace.model_dump_json()
    assert "private prompt" not in serialized
    assert "private model text" not in serialized
    assert "private chain of thought" not in serialized

    recorder.reset()
    assert recorder.snapshot() == ()
    assert recorder.raw_response_body(1) is None


def test_trace_gate_requires_unambiguous_provider_adapter_correlation() -> None:
    model_trace = ModelCallTrace(
        sequence=1,
        request_message_shapes=(),
        parsed_content=_fingerprint("answer"),
        parsed_reasoning=_fingerprint(None),
        tool_call_count=0,
        finish_reason="stop",
        input_tokens=10,
        output_tokens=2,
        latency_ms=5,
    )
    provider_trace = ProviderCallTrace(
        sequence=1,
        method="POST",
        url_path="/v1/chat/completions",
        request_body=_fingerprint("request"),
        request_message_shapes=(),
        request_model="local-qwen",
        response_received=True,
        status_code=200,
        response_body=_fingerprint("response"),
        response_json_valid=True,
        provider_content=_fingerprint("answer"),
        provider_reasoning=_fingerprint(None),
        tool_call_count=0,
        finish_reason="stop",
        input_tokens=10,
        output_tokens=2,
        total_tokens=12,
        latency_ms=4,
    )

    assert trace_sufficiency_errors((model_trace,), (provider_trace,)) == ()
    assert trace_sufficiency_errors((model_trace,), ()) == (
        "model/provider call count mismatch: 1 != 0",
    )
    assert trace_sufficiency_errors(
        (model_trace.model_copy(update={"overlapped_call": True}),),
        (provider_trace,),
    ) == ("model call 1 overlapped another call; ordinal correlation is ambiguous",)


@pytest.mark.parametrize(
    (
        "provider_content",
        "provider_reasoning",
        "parsed_content",
        "finish_reason",
        "parser_error",
        "expected",
    ),
    [
        ("answer", None, None, "stop", None, DiagnosticFailureMode.ADAPTER_CONTENT_LOSS),
        (None, "reasoning", None, "stop", None, DiagnosticFailureMode.REASONING_ONLY),
        (
            "truncated",
            None,
            "truncated",
            "length",
            None,
            DiagnosticFailureMode.CAPACITY_TERMINATION,
        ),
        (
            "not json",
            None,
            "not json",
            "stop",
            "JSONDecodeError",
            DiagnosticFailureMode.PARSER_REJECTION,
        ),
        (None, None, None, "stop", None, DiagnosticFailureMode.EMPTY_PROVIDER_COMPLETION),
        ("{}", None, "{}", "stop", None, DiagnosticFailureMode.CORRELATED_COMPLETION),
    ],
)
def test_failure_classifier_separates_boundaries(
    provider_content,
    provider_reasoning,
    parsed_content,
    finish_reason,
    parser_error,
    expected,
) -> None:
    model_trace = ModelCallTrace(
        sequence=1,
        request_message_shapes=(),
        parsed_content=_fingerprint(parsed_content),
        parsed_reasoning=_fingerprint(provider_reasoning),
        tool_call_count=0,
        finish_reason=finish_reason,
        input_tokens=10,
        output_tokens=2,
        latency_ms=5,
    )
    provider_trace = ProviderCallTrace(
        sequence=1,
        method="POST",
        url_path="/v1/chat/completions",
        request_body=_fingerprint("request"),
        request_message_shapes=(),
        request_model="local-qwen",
        response_received=True,
        status_code=200,
        response_body=_fingerprint("response"),
        response_json_valid=True,
        provider_content=_fingerprint(provider_content),
        provider_reasoning=_fingerprint(provider_reasoning),
        tool_call_count=0,
        finish_reason=finish_reason,
        input_tokens=10,
        output_tokens=2,
        total_tokens=12,
        latency_ms=4,
    )

    diagnosis = classify_diagnostic_failure(
        (model_trace,),
        (provider_trace,),
        parser_error=parser_error,
    )

    assert diagnosis.mode is expected
    assert diagnosis.trace_sufficient is True


def test_failure_classifier_fails_closed_when_trace_is_incomplete() -> None:
    diagnosis = classify_diagnostic_failure((), (), parser_error=None)

    assert diagnosis.mode is DiagnosticFailureMode.INSUFFICIENT_TRACE
    assert diagnosis.trace_sufficient is False
    assert diagnosis.reasons == ("no model calls were observed",)


def test_capacity_and_adapter_loss_are_retained_as_independent_signals() -> None:
    model_trace = ModelCallTrace(
        sequence=1,
        request_message_shapes=(),
        parsed_content=_fingerprint(None),
        parsed_reasoning=_fingerprint(None),
        tool_call_count=0,
        finish_reason="length",
        input_tokens=10,
        output_tokens=2,
        latency_ms=5,
    )
    provider_trace = ProviderCallTrace(
        sequence=1,
        method="POST",
        url_path="/v1/chat/completions",
        request_body=_fingerprint("request"),
        request_message_shapes=(),
        response_received=True,
        status_code=200,
        response_body=_fingerprint("response"),
        response_json_valid=True,
        provider_content=_fingerprint("partial"),
        provider_reasoning=_fingerprint(None),
        tool_call_count=0,
        finish_reason="length",
        input_tokens=10,
        output_tokens=2,
        total_tokens=12,
        latency_ms=4,
    )

    diagnosis = classify_diagnostic_failure(
        (model_trace,),
        (provider_trace,),
        parser_error=None,
    )

    assert diagnosis.mode is DiagnosticFailureMode.ADAPTER_CONTENT_LOSS
    assert diagnosis.coincident_modes == (DiagnosticFailureMode.CAPACITY_TERMINATION,)


def test_trace_sufficient_http_4xx_is_transport_evidence() -> None:
    model_trace = ModelCallTrace(
        sequence=1,
        request_message_shapes=(),
        parsed_content=_fingerprint(None),
        parsed_reasoning=_fingerprint(None),
        tool_call_count=0,
        latency_ms=5,
        error_type="BadRequestError",
        error_message="unsupported response format",
    )
    provider_trace = ProviderCallTrace(
        sequence=1,
        method="POST",
        url_path="/v1/chat/completions",
        request_body=_fingerprint("request"),
        request_message_shapes=(),
        response_received=True,
        status_code=400,
        response_body=_fingerprint("response"),
        response_json_valid=True,
        provider_content=_fingerprint(None),
        provider_reasoning=_fingerprint(None),
        tool_call_count=0,
        latency_ms=4,
    )

    diagnosis = classify_diagnostic_failure(
        (model_trace,),
        (provider_trace,),
        parser_error=None,
    )

    assert diagnosis.mode is DiagnosticFailureMode.TRANSPORT_REJECTION
    assert diagnosis.trace_sufficient is True


@pytest.mark.asyncio
async def test_instrumentation_probe_exercises_installed_openai_adapter_path() -> None:
    probe = await probe_openai_compatible_trace_path()

    assert probe["valid"] is True
    assert probe["checks"] == {
        "adapter_content_matches_provider": True,
        "finish_reason_captured": True,
        "per_call_usage_captured": True,
        "raw_response_captured": True,
    }
    assert probe["versions"]["httpx"]
    assert probe["versions"]["langchain-openai"]
    assert "probe-ok" not in json.dumps(probe)
