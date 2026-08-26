import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from lab.eval_v2.diagnostic_runner import (
    DiagnosticExecutionError,
    execute_next_diagnostic_coordinate,
)
from src.research_runtime.contracts import (
    CompletionProvenance,
    ContentFingerprint,
    ModelCallTrace,
    ProviderCallTrace,
    ResearchRequest,
    ResearchRunResult,
    RunMetrics,
    RunStatus,
    RuntimeArm,
    RuntimeConfig,
    TerminalPhase,
)

_RAW_RESPONSE = b'{"choices":[{"message":{"content":"{}"},"finish_reason":"stop"}]}'


def _config() -> RuntimeConfig:
    return RuntimeConfig(
        arm=RuntimeArm.BARE,
        model="local-qwen",
        provider="local_openai_compatible",
        provider_implementation="ollama",
        endpoint="http://127.0.0.1:11434/v1",
        model_digest="a" * 64,
        tool_names=(),
        system_prompt="Use evidence.",
        decoding={"temperature": 0.0, "top_p": 1.0, "top_k": None, "seed": 42},
        max_model_calls=6,
        max_total_tokens=32768,
        context_window_tokens=16384,
        timeout_seconds=900.0,
    )


def _result(config: RuntimeConfig) -> ResearchRunResult:
    model_trace = ModelCallTrace(
        sequence=1,
        request_message_shapes=(),
        parsed_content=ContentFingerprint.from_text("{}"),
        parsed_reasoning=ContentFingerprint.from_text(None),
        tool_call_count=0,
        finish_reason="stop",
        provider_model=config.model,
        input_tokens=10,
        output_tokens=2,
        latency_ms=5,
    )
    provider_trace = ProviderCallTrace(
        sequence=1,
        method="POST",
        url_path="/v1/chat/completions",
        request_body=ContentFingerprint.from_text("request"),
        request_message_shapes=(),
        request_model=config.model,
        response_received=True,
        status_code=200,
        response_body=ContentFingerprint.from_bytes(_RAW_RESPONSE),
        response_json_valid=True,
        provider_content=ContentFingerprint.from_text("{}"),
        provider_reasoning=ContentFingerprint.from_text(None),
        tool_call_count=0,
        finish_reason="stop",
        response_model=config.model,
        input_tokens=10,
        output_tokens=2,
        total_tokens=12,
        eval_duration_ns=1_000_000_000,
        latency_ms=4,
    )
    return ResearchRunResult(
        status=RunStatus.COMPLETED,
        config=config,
        request=ResearchRequest(prompt="Research", thread_id="diagnostic"),
        final_text="{}",
        metrics=RunMetrics(model_calls=1, input_tokens=10, output_tokens=2, total_tokens=12),
        invocation_started=True,
        terminal_phase=TerminalPhase.COMPLETED,
        raw_final_assistant_content="{}",
        completion_provenance=CompletionProvenance.ASSISTANT_MESSAGE,
        accounting_available=True,
        model_call_traces=(model_trace,),
        provider_call_traces=(provider_trace,),
    )


@pytest.mark.parametrize(
    ("append_stopped", "expected_qualification"),
    [(False, True), (True, False)],
)
@pytest.mark.asyncio
async def test_qualification_claims_captures_invokes_and_finalizes_in_order(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    append_stopped: bool,
    expected_qualification: bool,
) -> None:
    import lab.eval_v2.diagnostic_runner as runner

    events: list[str] = []
    config = _config()
    result = _result(config)
    case = SimpleNamespace(
        case_id="case-1",
        position=9,
        prompt="Research",
        context=object(),
        gold=object(),
    )
    spec_reference = {"path": "diagnostic.json", "sha256": "b" * 64}
    attempt_reference = {"path": "attempt.json", "sha256": "c" * 64}
    preflight = {
        "admissible": True,
        "spec_reference": spec_reference,
        "spec": {
            "experiment_id": "capacity-cliff-v1",
            "official_run_spec": {"path": "official.json", "sha256": "d" * 64},
            "arms": [
                {
                    "arm_id": "ctx16k",
                    "model": config.model,
                    "model_digest": config.model_digest,
                    "requested_context_tokens": 16384,
                    "runtime_fingerprint": config.fingerprint,
                }
            ],
        },
        "execution_schedule": [
            {
                "case_id": case.case_id,
                "arm_id": "ctx16k",
                "repetition": 0,
                "excluded_from_analysis": True,
            }
        ],
    }
    states = iter(
        [
            {
                "record_count": 0,
                "complete": False,
                "stopped": False,
                "next_coordinate": "case-1|ctx16k|0",
            },
            {
                "record_count": 1,
                "complete": False,
                "stopped": append_stopped,
                "next_coordinate": None,
            },
        ]
    )

    monkeypatch.setattr(runner, "preflight_diagnostic_spec", lambda *a, **k: preflight)
    monkeypatch.setattr(
        runner,
        "preflight_run_spec",
        lambda *a, **k: SimpleNamespace(
            runtime_config=config,
            cases=(case,),
            max_total_tokens=32768,
        ),
    )
    monkeypatch.setattr(runner, "reconcile_diagnostic_run", lambda *a, **k: next(states))

    def begin_attempt(*args: Any, **kwargs: Any) -> dict[str, Any]:
        events.append("claim")
        return {
            "sequence": 1,
            "case_id": case.case_id,
            "arm_id": "ctx16k",
            "repetition": 0,
            "coordinate": "case-1|ctx16k|0",
            "reference": attempt_reference,
        }

    async def begin_capture(*args: Any, **kwargs: Any) -> object:
        events.append("capture_begin")
        return object()

    async def end_capture(*args: Any, **kwargs: Any) -> dict[str, bytes]:
        events.append("capture_end")
        return {"captured": b"yes"}

    class Recorder:
        def snapshot(self) -> tuple[ProviderCallTrace, ...]:
            return result.provider_call_traces

        def raw_response_body(self, sequence: int) -> bytes | None:
            return _RAW_RESPONSE if sequence == 1 else None

    class Runtime:
        async def run(self, request: ResearchRequest) -> ResearchRunResult:
            events.append("invoke")
            return result

        async def aclose(self) -> None:
            events.append("runtime_close")

    monkeypatch.setattr(runner, "begin_diagnostic_attempt", begin_attempt)
    monkeypatch.setattr(runner, "begin_instrument_capture", begin_capture)
    monkeypatch.setattr(runner, "end_instrument_capture", end_capture)
    monkeypatch.setattr(runner, "OpenAICompatibleTraceRecorder", Recorder)
    monkeypatch.setattr(runner, "build_case_tools", lambda context: ())
    monkeypatch.setattr(
        runner,
        "_evaluate_result",
        lambda *a, **k: (
            result,
            "bad json",
            {
                "schema_valid": False,
                "factual_score": 0,
                "evidence_score": 0,
                "output_tps": 2.0,
            },
        ),
    )
    monkeypatch.setattr(runner, "LangGraphResearchRuntime", lambda *a, **k: Runtime())

    def append_record(*args: Any, **kwargs: Any) -> dict[str, Any]:
        events.append("append")
        assert kwargs["attempt_reference"] == attempt_reference
        assert kwargs["raw_provider_bodies"] == {1: _RAW_RESPONSE}
        assert json.loads(kwargs["runtime_result_bytes"])["config"]["model"] == config.model
        return {"sequence": 1, "stopped": append_stopped}

    monkeypatch.setattr(runner, "append_diagnostic_record", append_record)

    receipt = await execute_next_diagnostic_coordinate(
        Path("diagnostic.json"),
        repo_root=tmp_path,
        provider_stderr=tmp_path / "ollama-stderr.log",
        qualification_only=True,
    )

    assert events == [
        "claim",
        "capture_begin",
        "invoke",
        "runtime_close",
        "capture_end",
        "append",
    ]
    assert receipt["coordinate"] == "case-1|ctx16k|0"
    assert receipt["apparatus_qualified"] is expected_qualification


@pytest.mark.asyncio
async def test_instrument_failure_durably_aborts_and_never_invokes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    import lab.eval_v2.diagnostic_runner as runner

    config = _config()
    case = SimpleNamespace(case_id="case-1", position=9, prompt="Research", context=object())
    spec_reference = {"path": "diagnostic.json", "sha256": "b" * 64}
    attempt_reference = {"path": "attempt.json", "sha256": "c" * 64}
    preflight = {
        "admissible": True,
        "spec_reference": spec_reference,
        "spec": {
            "experiment_id": "capacity-cliff-v1",
            "official_run_spec": {"path": "official.json", "sha256": "d" * 64},
            "arms": [
                {
                    "arm_id": "ctx16k",
                    "model": config.model,
                    "model_digest": config.model_digest,
                    "requested_context_tokens": 16384,
                    "runtime_fingerprint": config.fingerprint,
                }
            ],
        },
        "execution_schedule": [
            {
                "case_id": case.case_id,
                "arm_id": "ctx16k",
                "repetition": 0,
                "excluded_from_analysis": True,
            }
        ],
    }
    aborted: dict[str, object] = {}

    monkeypatch.setattr(runner, "preflight_diagnostic_spec", lambda *a, **k: preflight)
    monkeypatch.setattr(
        runner,
        "preflight_run_spec",
        lambda *a, **k: SimpleNamespace(
            runtime_config=config,
            cases=(case,),
            max_total_tokens=32768,
        ),
    )
    monkeypatch.setattr(
        runner,
        "reconcile_diagnostic_run",
        lambda *a, **k: {
            "record_count": 0,
            "complete": False,
            "stopped": False,
            "next_coordinate": "case-1|ctx16k|0",
        },
    )
    monkeypatch.setattr(
        runner,
        "begin_diagnostic_attempt",
        lambda *a, **k: {
            "sequence": 1,
            "case_id": case.case_id,
            "arm_id": "ctx16k",
            "repetition": 0,
            "coordinate": "case-1|ctx16k|0",
            "reference": attempt_reference,
        },
    )

    async def fail_capture(*args: Any, **kwargs: Any) -> object:
        raise RuntimeError("nvidia-smi unavailable")

    def abort(*args: Any, **kwargs: Any) -> dict[str, Any]:
        aborted.update(kwargs)
        return {"stage": kwargs["stage"], "error": kwargs["error"]}

    monkeypatch.setattr(runner, "begin_instrument_capture", fail_capture)
    monkeypatch.setattr(runner, "abort_diagnostic_attempt", abort)
    monkeypatch.setattr(
        runner,
        "LangGraphResearchRuntime",
        lambda *a, **k: pytest.fail("runtime must not be constructed after capture failure"),
    )

    with pytest.raises(DiagnosticExecutionError, match="instrumentation_begin"):
        await execute_next_diagnostic_coordinate(
            Path("diagnostic.json"),
            repo_root=tmp_path,
            provider_stderr=tmp_path / "ollama-stderr.log",
            qualification_only=True,
        )

    assert aborted["attempt_reference"] == attempt_reference
    assert aborted["stage"] == "instrumentation_begin"
    assert "nvidia-smi unavailable" in str(aborted["error"])


@pytest.mark.asyncio
async def test_cancellation_seals_partial_evidence_before_propagating(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    import lab.eval_v2.diagnostic_runner as runner

    config = _config()
    case = SimpleNamespace(case_id="case-1", position=9, prompt="Research", context=object())
    spec_reference = {"path": "diagnostic.json", "sha256": "b" * 64}
    attempt_reference = {"path": "attempt.json", "sha256": "c" * 64}
    preflight = {
        "admissible": True,
        "spec_reference": spec_reference,
        "spec": {
            "experiment_id": "capacity-cliff-v1",
            "official_run_spec": {"path": "official.json", "sha256": "d" * 64},
            "arms": [
                {
                    "arm_id": "ctx16k",
                    "model": config.model,
                    "model_digest": config.model_digest,
                    "requested_context_tokens": 16384,
                    "runtime_fingerprint": config.fingerprint,
                }
            ],
        },
        "execution_schedule": [
            {
                "case_id": case.case_id,
                "arm_id": "ctx16k",
                "repetition": 0,
                "excluded_from_analysis": True,
            }
        ],
    }
    started = SimpleNamespace(
        attempt_reference=attempt_reference,
        started_ns=1,
        stderr_path=tmp_path / "ollama-stderr.log",
        stderr_offset=12,
        stderr_prefix_sha256="e" * 64,
        gpu_before=b"gpu-before",
        instrumentation_probe=b"probe",
        provider_identity=b"identity",
        provider_process_before=b"process-before",
        stderr_startup_attestation=b"startup",
    )
    aborted: dict[str, Any] = {}
    closed = False

    monkeypatch.setattr(runner, "preflight_diagnostic_spec", lambda *a, **k: preflight)
    monkeypatch.setattr(
        runner,
        "preflight_run_spec",
        lambda *a, **k: SimpleNamespace(
            runtime_config=config,
            cases=(case,),
            max_total_tokens=32768,
        ),
    )
    monkeypatch.setattr(
        runner,
        "reconcile_diagnostic_run",
        lambda *a, **k: {
            "record_count": 0,
            "complete": False,
            "stopped": False,
            "next_coordinate": "case-1|ctx16k|0",
        },
    )
    monkeypatch.setattr(
        runner,
        "begin_diagnostic_attempt",
        lambda *a, **k: {
            "sequence": 1,
            "case_id": case.case_id,
            "arm_id": "ctx16k",
            "repetition": 0,
            "coordinate": "case-1|ctx16k|0",
            "reference": attempt_reference,
        },
    )

    async def begin_capture(*args: Any, **kwargs: Any) -> object:
        return started

    async def end_capture(*args: Any, **kwargs: Any) -> dict[str, bytes]:
        return {"capture_binding.json": b"sealed"}

    class Recorder:
        def snapshot(self) -> tuple[ProviderCallTrace, ...]:
            return ()

        def raw_response_body(self, sequence: int) -> bytes | None:
            return None

    class Runtime:
        async def run(self, request: ResearchRequest) -> ResearchRunResult:
            raise asyncio.CancelledError

        async def aclose(self) -> None:
            nonlocal closed
            closed = True

    def abort(*args: Any, **kwargs: Any) -> dict[str, Any]:
        aborted.update(kwargs)
        return {"stage": kwargs["stage"], "error": kwargs["error"]}

    monkeypatch.setattr(runner, "begin_instrument_capture", begin_capture)
    monkeypatch.setattr(runner, "end_instrument_capture", end_capture)
    monkeypatch.setattr(runner, "OpenAICompatibleTraceRecorder", Recorder)
    monkeypatch.setattr(runner, "build_case_tools", lambda context: ())
    monkeypatch.setattr(runner, "LangGraphResearchRuntime", lambda *a, **k: Runtime())
    monkeypatch.setattr(runner, "abort_diagnostic_attempt", abort)

    with pytest.raises(asyncio.CancelledError):
        await execute_next_diagnostic_coordinate(
            Path("diagnostic.json"),
            repo_root=tmp_path,
            provider_stderr=tmp_path / "ollama-stderr.log",
            qualification_only=True,
        )

    assert closed is True
    assert aborted["stage"] == "model_invocation"
    assert "CancelledError" in str(aborted["error"])
    artifacts = aborted["partial_artifacts"]
    assert isinstance(artifacts, dict)
    assert artifacts["gpu_before.csv"] == b"gpu-before"
    assert artifacts["capture_binding.json"] == b"sealed"


@pytest.mark.parametrize(
    ("stopped", "excluded", "message"),
    [
        (True, True, "diagnostic run is stopped"),
        (False, False, "not an excluded qualification warmup"),
    ],
)
@pytest.mark.asyncio
async def test_qualification_rejects_before_claim(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    stopped: bool,
    excluded: bool,
    message: str,
) -> None:
    import lab.eval_v2.diagnostic_runner as runner

    monkeypatch.setattr(
        runner,
        "preflight_diagnostic_spec",
        lambda *args, **kwargs: {
            "admissible": True,
            "spec_reference": {"path": "diagnostic.json", "sha256": "b" * 64},
            "spec": {"experiment_id": "capacity-cliff-v1"},
            "execution_schedule": [
                {
                    "case_id": "case-1",
                    "arm_id": "ctx16k",
                    "repetition": 1,
                    "excluded_from_analysis": excluded,
                }
            ],
        },
    )
    monkeypatch.setattr(
        runner,
        "reconcile_diagnostic_run",
        lambda *args, **kwargs: {
            "record_count": 0,
            "complete": False,
            "stopped": stopped,
            "stop_reason": "apparatus stop" if stopped else None,
            "next_coordinate": "case-1|ctx16k|1",
        },
    )
    monkeypatch.setattr(
        runner,
        "begin_diagnostic_attempt",
        lambda *args, **kwargs: pytest.fail("qualification rejection must precede claim"),
    )

    with pytest.raises(ValueError, match=message):
        await execute_next_diagnostic_coordinate(
            Path("diagnostic.json"),
            repo_root=tmp_path,
            provider_stderr=tmp_path / "ollama-stderr.log",
            qualification_only=True,
        )


def test_partial_artifacts_preserve_armed_instrument_evidence() -> None:
    import lab.eval_v2.diagnostic_runner as runner

    started = SimpleNamespace(
        attempt_reference={"path": "attempt.json", "sha256": "a" * 64},
        started_ns=1,
        stderr_path=Path("ollama-stderr.log"),
        stderr_offset=12,
        stderr_prefix_sha256="b" * 64,
        gpu_before=b"gpu-before",
        instrumentation_probe=b"probe",
        provider_identity=b"identity",
        provider_process_before=b"process-before",
        stderr_startup_attestation=b"startup",
    )

    artifacts = runner._partial_artifacts(
        stage="instrumentation_end",
        error="snapshot failed",
        result=None,
        recorder=None,
        started=started,
        instruments=None,
    )

    assert artifacts["gpu_before.csv"] == b"gpu-before"
    assert artifacts["instrumentation_probe.json"] == b"probe"
    assert artifacts["provider_identity.txt"] == b"identity"
    assert artifacts["provider_process_before.json"] == b"process-before"
    assert artifacts["provider_startup_attestation.log"] == b"startup"
    assert json.loads(artifacts["capture_start.json"])["stderr_offset"] == 12
