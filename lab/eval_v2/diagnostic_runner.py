"""Execute one preregistered diagnostic coordinate with fail-closed instrumentation."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
import psutil
from pydantic import ValidationError

from lab.eval_v2.bill_case_brief import LegislativeCaseBrief
from lab.eval_v2.bill_case_brief_gold import VerdictValue, score_case_brief
from lab.eval_v2.bill_case_brief_tools import build_case_tools, validate_raw_tool_results
from lab.eval_v2.diagnostic_experiments import (
    InstrumentCaptureStart,
    _diagnostic_runtime_config,
    _provider_api_url,
    abort_diagnostic_attempt,
    append_diagnostic_record,
    begin_diagnostic_attempt,
    begin_instrument_capture,
    end_instrument_capture,
    preflight_diagnostic_spec,
    reconcile_diagnostic_run,
)
from lab.eval_v2.successor_case_brief import PreparedCase, preflight_run_spec
from src.research_runtime.contracts import (
    ApparatusFailure,
    FailureKind,
    ResearchRequest,
    ResearchRunResult,
    RunStatus,
    RuntimeConfig,
    TerminalPhase,
    TraceEventType,
)
from src.research_runtime.provider_trace import OpenAICompatibleTraceRecorder
from src.research_runtime.runtime import LangGraphResearchRuntime

_SUPPORTED_EXPERIMENT_IDS = frozenset(
    {"capacity-cliff-v1", "capacity-cliff-v2", "capacity-cliff-v3", "capacity-cliff-v4"}
)
_RUNTIME_CLOSE_TIMEOUT_SECONDS = 10.0
_PROVIDER_STARTUP_TIMEOUT_SECONDS = 30.0
_PROVIDER_OWNERSHIP_STABLE_FIELDS = {
    "pid",
    "process_create_time_ns",
    "executable",
    "endpoint",
    "listener",
}


class DiagnosticExecutionError(RuntimeError):
    """A claimed coordinate stopped before a valid record could be finalized."""

    def __init__(
        self,
        stage: str,
        error: str,
        *,
        abort_receipt: Mapping[str, Any] | None = None,
        abort_error: str | None = None,
    ) -> None:
        super().__init__(f"diagnostic coordinate failed during {stage}: {error}")
        self.stage = stage
        self.error = error
        self.abort_receipt = dict(abort_receipt) if abort_receipt is not None else None
        self.abort_error = abort_error


def _provider_process_ownership(
    provider_pid: int,
    endpoint: str,
    provider_stderr: Path,
) -> dict[str, Any]:
    """Attest that the named Ollama process owns the pinned loopback listener."""

    _provider_api_url(endpoint, "/api/version", exact_loopback=True)
    parsed = urlsplit(endpoint)
    if provider_pid < 1:
        raise ValueError("dedicated provider PID must be positive")
    try:
        process = psutil.Process(provider_pid)
        with process.oneshot():
            process_name = process.name()
            executable = process.exe()
            command_line = process.cmdline()
            create_time_ns = int(process.create_time() * 1_000_000_000)
            status = process.status()
        listeners = [
            connection
            for connection in psutil.net_connections(kind="tcp")
            if connection.pid == provider_pid
            and connection.status == psutil.CONN_LISTEN
            and connection.laddr
            and connection.laddr.ip == parsed.hostname
            and connection.laddr.port == parsed.port
        ]
    except (psutil.Error, OSError) as exc:
        raise ValueError(f"dedicated provider process attestation failed: {exc}") from exc
    if Path(process_name).name.lower() not in {"ollama", "ollama.exe"}:
        raise ValueError("dedicated provider PID is not an Ollama process")
    if len(command_line) < 2 or command_line[1].lower() != "serve":
        raise ValueError("dedicated provider PID is not an Ollama serve process")
    if status in {psutil.STATUS_DEAD, psutil.STATUS_ZOMBIE}:
        raise ValueError("dedicated provider process is not live")
    if len(listeners) != 1:
        raise ValueError("dedicated provider PID does not uniquely own the pinned listener")
    stderr_path = provider_stderr.resolve()
    stderr_stat = stderr_path.stat()
    if stderr_stat.st_mtime_ns < create_time_ns:
        raise ValueError("dedicated provider startup log predates the provider process")
    return {
        "verified": True,
        "pid": provider_pid,
        "process_create_time_ns": create_time_ns,
        "process_name": process_name,
        "executable": executable,
        "command_line": command_line,
        "status": status,
        "endpoint": endpoint,
        "listener": {
            "ip": listeners[0].laddr.ip,
            "port": listeners[0].laddr.port,
            "status": listeners[0].status,
        },
        "provider_stderr": {
            "path": str(stderr_path),
            "device": stderr_stat.st_dev,
            "inode": stderr_stat.st_ino,
            "size": stderr_stat.st_size,
            "mtime_ns": stderr_stat.st_mtime_ns,
        },
    }


def _provider_ownership_changed(
    before: Mapping[str, Any],
    after: Mapping[str, Any],
) -> bool:
    return any(before.get(field) != after.get(field) for field in _PROVIDER_OWNERSHIP_STABLE_FIELDS)


def _verify_provider_startup_log(
    endpoint: str,
    runtime_pins: Mapping[str, Any],
    startup_log: bytes,
) -> str:
    if runtime_pins.get("endpoint") != endpoint:
        raise ValueError("runtime configuration differs from the pinned provider endpoint")
    parsed = urlsplit(endpoint)
    _provider_api_url(endpoint, "/api/version", exact_loopback=True)
    expected_version = runtime_pins.get("provider_implementation")
    if (
        not isinstance(expected_version, str)
        or not expected_version.startswith("ollama ")
        or not expected_version.removeprefix("ollama ")
    ):
        raise ValueError("diagnostic provider implementation pin is invalid")
    expected_version = expected_version.removeprefix("ollama ")
    ollama_pins = runtime_pins.get("ollama")
    if not isinstance(ollama_pins, dict):
        raise ValueError("diagnostic Ollama runtime pins are missing")
    required_pins = {
        "flash_attention": ollama_pins.get("flash_attention"),
        "kv_cache_type": ollama_pins.get("kv_cache_type"),
        "llm_library": ollama_pins.get("llm_library"),
        "num_parallel": ollama_pins.get("num_parallel"),
        "max_loaded_models": ollama_pins.get("max_loaded_models", 1),
    }
    if (
        not isinstance(required_pins["flash_attention"], bool)
        or not isinstance(required_pins["kv_cache_type"], str)
        or not isinstance(required_pins["llm_library"], str)
        or not isinstance(required_pins["num_parallel"], int)
        or isinstance(required_pins["num_parallel"], bool)
        or not isinstance(required_pins["max_loaded_models"], int)
        or isinstance(required_pins["max_loaded_models"], bool)
    ):
        raise ValueError("diagnostic Ollama runtime pins are invalid")
    try:
        text = startup_log.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("dedicated provider startup log is not UTF-8") from exc
    lowered = text.lower()
    if "bind:" in lowered or "address already in use" in lowered or "only one usage" in lowered:
        raise ValueError("dedicated provider startup contains a bind failure")
    if 'msg="server config"' not in text:
        raise ValueError("dedicated provider startup has no server configuration attestation")
    host = f"http://{parsed.hostname}:{parsed.port}"
    expected_tokens = {
        f"OLLAMA_HOST:{host}",
        f"OLLAMA_FLASH_ATTENTION:{str(required_pins['flash_attention']).lower()}",
        f"OLLAMA_KV_CACHE_TYPE:{required_pins['kv_cache_type']}",
        f"OLLAMA_LLM_LIBRARY:{required_pins['llm_library']}",
        f"OLLAMA_NUM_PARALLEL:{required_pins['num_parallel']}",
        f"OLLAMA_MAX_LOADED_MODELS:{required_pins['max_loaded_models']}",
    }
    missing = sorted(token for token in expected_tokens if token not in text)
    if missing:
        raise ValueError(
            "dedicated provider startup differs from the pinned endpoint or settings: "
            + ", ".join(missing)
        )
    listening = f"Listening on {parsed.hostname}:{parsed.port} (version {expected_version})"
    if listening not in text:
        raise ValueError("dedicated provider did not successfully bind the pinned endpoint")
    if (
        str(required_pins["llm_library"]).lower().startswith("cuda")
        and "library=cuda" not in lowered
    ):
        raise ValueError("dedicated provider did not attest a CUDA inference backend")
    return expected_version


async def _verify_provider_startup_before_claim(
    config: RuntimeConfig,
    runtime_pins: Mapping[str, Any],
    provider_stderr: Path,
    provider_pid: int,
    *,
    http_async_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Prove the dedicated provider owns the endpoint before creating durable state."""

    endpoint = config.endpoint or ""
    startup_log = provider_stderr.resolve().read_bytes()
    expected_version = _verify_provider_startup_log(endpoint, runtime_pins, startup_log)
    ownership = _provider_process_ownership(provider_pid, endpoint, provider_stderr)

    async def fetch(client: httpx.AsyncClient) -> tuple[httpx.Response, httpx.Response]:
        return await asyncio.gather(
            client.get(_provider_api_url(endpoint, "/api/version", exact_loopback=True)),
            client.get(_provider_api_url(endpoint, "/api/ps", exact_loopback=True)),
        )

    try:
        if http_async_client is None:
            async with httpx.AsyncClient(
                timeout=_PROVIDER_STARTUP_TIMEOUT_SECONDS,
                trust_env=False,
            ) as client:
                version_response, process_response = await fetch(client)
        else:
            version_response, process_response = await fetch(http_async_client)
        version_response.raise_for_status()
        process_response.raise_for_status()
        version_payload = version_response.json()
        process_payload = process_response.json()
    except (httpx.HTTPError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        message = f"dedicated provider identity probe failed: {type(exc).__name__}: {exc}"
        raise ValueError(message) from exc
    if not isinstance(version_payload, dict) or version_payload.get("version") != expected_version:
        raise ValueError("live provider version differs from the dedicated startup attestation")
    if not isinstance(process_payload, dict) or not isinstance(process_payload.get("models"), list):
        raise ValueError("live provider process inventory is invalid")
    return {
        **ownership,
        "provider_version": version_payload,
        "provider_process": process_payload,
    }


def _apparatus_result(
    result: ResearchRunResult,
    *,
    kind: FailureKind,
    message: str,
    exception_type: str | None = None,
) -> ResearchRunResult:
    return result.model_copy(
        update={
            "status": RunStatus.APPARATUS_FAILURE,
            "failure": ApparatusFailure(
                kind=kind,
                message=message,
                exception_type=exception_type,
            ),
            "terminal_phase": TerminalPhase.CONTRACT_REJECTED,
        }
    )


def _raw_tool_results(result: ResearchRunResult) -> tuple[Any, ...]:
    return tuple(
        event.content for event in result.trace if event.type is TraceEventType.TOOL_RESULT
    )


def _output_tps(result: ResearchRunResult) -> float:
    traces = result.provider_call_traces
    output_tokens = sum(trace.output_tokens or 0 for trace in traces)
    output_traces = [trace for trace in traces if (trace.output_tokens or 0) > 0]
    eval_duration_ns = sum(trace.eval_duration_ns or 0 for trace in output_traces)
    if output_traces and all((trace.eval_duration_ns or 0) > 0 for trace in output_traces):
        return output_tokens * 1_000_000_000 / eval_duration_ns
    latency_ms = sum(trace.latency_ms for trace in traces)
    return output_tokens * 1_000 / latency_ms if latency_ms > 0 else 0.0


def _evaluate_result(
    result: ResearchRunResult,
    case: PreparedCase,
    *,
    max_total_tokens: int,
) -> tuple[ResearchRunResult, str | None, dict[str, bool | int | float]]:
    """Parse and score without hiding harness failures inside model outcomes."""

    derived: dict[str, bool | int | float] = {
        "schema_valid": False,
        "factual_score": 0,
        "evidence_score": 0,
        "output_tps": _output_tps(result),
    }
    try:
        observations = validate_raw_tool_results(case.context, _raw_tool_results(result))
    except Exception as exc:
        error = f"tool result validation failed: {type(exc).__name__}: {exc}"
        return (
            _apparatus_result(
                result,
                kind=FailureKind.TOOL,
                message=error,
                exception_type=type(exc).__name__,
            ),
            error,
            derived,
        )

    raw_completion = (
        result.raw_final_assistant_content
        if result.raw_final_assistant_content is not None
        else result.final_text
    )
    if raw_completion is None:
        error = "runtime produced no recoverable task completion"
        if result.status is not RunStatus.APPARATUS_FAILURE:
            result = _apparatus_result(result, kind=FailureKind.CONTRACT, message=error)
        return result, error, derived

    try:
        brief = LegislativeCaseBrief.model_validate_json(raw_completion)
    except (ValidationError, TypeError, ValueError) as exc:
        return result, f"{type(exc).__name__}: {exc}", derived

    derived["schema_valid"] = True
    try:
        evaluation = score_case_brief(
            brief,
            case.gold,
            observations,
            expected_source_digest=case.context.source_digest,
            accounting_available=result.accounting_available,
            model_calls=result.metrics.model_calls,
            max_model_calls=result.config.max_model_calls,
            total_tokens=result.metrics.total_tokens,
            max_total_tokens=max_total_tokens,
        )
    except Exception as exc:
        error = f"scorer failed: {type(exc).__name__}: {exc}"
        return (
            _apparatus_result(
                result,
                kind=FailureKind.CONTRACT,
                message=error,
                exception_type=type(exc).__name__,
            ),
            error,
            derived,
        )

    derived["factual_score"] = int(evaluation.factual.verdict is VerdictValue.PASS)
    derived["evidence_score"] = int(evaluation.evidence.verdict is VerdictValue.PASS)
    if evaluation.harness.verdict is not VerdictValue.PASS:
        error = f"harness invalid: {', '.join(evaluation.harness.reasons)}"
        result = _apparatus_result(result, kind=FailureKind.CONTRACT, message=error)
        return result, error, derived
    if not result.accounting_available:
        error = "runtime accounting is unavailable"
        result = _apparatus_result(result, kind=FailureKind.CONTRACT, message=error)
        return result, error, derived
    return result, None, derived


def _partial_artifacts(
    *,
    stage: str,
    error: str,
    result: ResearchRunResult | None,
    recorder: OpenAICompatibleTraceRecorder | None,
    started: InstrumentCaptureStart | None,
    instruments: Mapping[str, bytes] | None,
    provider_ownership: bytes | None = None,
) -> dict[str, bytes]:
    artifacts = dict(instruments or {})
    if started is not None:
        artifacts.setdefault("gpu_before.csv", started.gpu_before)
        artifacts.setdefault("instrumentation_probe.json", started.instrumentation_probe)
        artifacts.setdefault("provider_identity.txt", started.provider_identity)
        artifacts.setdefault(
            "provider_ownership_before.json",
            started.provider_ownership_before,
        )
        artifacts.setdefault("provider_process_before.json", started.provider_process_before)
        artifacts.setdefault(
            "provider_startup_attestation.log",
            started.stderr_startup_attestation,
        )
        artifacts.setdefault(
            "capture_start.json",
            (
                json.dumps(
                    {
                        "attempt": started.attempt_reference,
                        "started_ns": started.started_ns,
                        "stderr_path": str(started.stderr_path),
                        "stderr_offset": started.stderr_offset,
                        "stderr_prefix_sha256": started.stderr_prefix_sha256,
                    },
                    indent=2,
                    sort_keys=True,
                )
                + "\n"
            ).encode(),
        )
    if provider_ownership is not None:
        artifacts["provider_ownership_before.json"] = provider_ownership
    artifacts["runner_failure.json"] = (
        json.dumps(
            {"stage": stage, "error": error},
            indent=2,
            sort_keys=True,
        )
        + "\n"
    ).encode()
    if result is not None:
        artifacts["runtime_result.json"] = (result.model_dump_json(indent=2) + "\n").encode()
    if recorder is not None:
        traces = recorder.snapshot()
        artifacts["provider_traces.json"] = (
            json.dumps(
                [trace.model_dump(mode="json") for trace in traces],
                indent=2,
                sort_keys=True,
            )
            + "\n"
        ).encode()
        for trace in traces:
            raw = recorder.raw_response_body(trace.sequence)
            if raw is not None:
                artifacts[f"provider_response_{trace.sequence:04d}.json"] = raw
    return artifacts


async def _close_runtime(runtime: Any) -> None:
    close = getattr(runtime, "aclose", None)
    if callable(close):
        await asyncio.wait_for(close(), timeout=_RUNTIME_CLOSE_TIMEOUT_SECONDS)


async def execute_next_diagnostic_coordinate(
    spec_path: Path,
    *,
    repo_root: Path,
    provider_stderr: Path,
    provider_pid: int,
    qualification_only: bool = False,
) -> dict[str, Any]:
    """Execute exactly the next coordinate; never skip, retry, or auto-resume."""

    root = repo_root.resolve()
    preflight = preflight_diagnostic_spec(spec_path, repo_root=root)
    if preflight["admissible"] is not True:
        raise ValueError(f"diagnostic spec is blocked: {preflight['blocked_reason']}")
    spec = preflight["spec"]
    experiment_id = str(spec["experiment_id"])
    if experiment_id not in _SUPPORTED_EXPERIMENT_IDS:
        raise ValueError(
            f"diagnostic runner does not yet implement arm treatments for {experiment_id}"
        )
    spec_reference = preflight["spec_reference"]
    state = reconcile_diagnostic_run(
        root,
        experiment_id=experiment_id,
        spec_reference=spec_reference,
    )
    if state["stopped"]:
        raise ValueError(f"diagnostic run is stopped: {state['stop_reason']}")
    if state["complete"]:
        raise ValueError("diagnostic schedule is already complete")
    schedule_item = preflight["execution_schedule"][state["record_count"]]
    coordinate = (
        f"{schedule_item['case_id']}|{schedule_item['arm_id']}|{schedule_item['repetition']}"
    )
    if state["next_coordinate"] != coordinate:
        raise ValueError("diagnostic reconciliation and preregistered schedule disagree")
    if qualification_only and schedule_item.get("excluded_from_analysis") is not True:
        raise ValueError("the next diagnostic coordinate is not an excluded qualification warmup")

    official_reference = spec["official_run_spec"]
    official_spec_path = root / str(official_reference["path"])
    prepared = preflight_run_spec(
        official_spec_path,
        repo_root=root,
        require_all_sealed=False,
    )
    case = next((item for item in prepared.cases if item.case_id == schedule_item["case_id"]), None)
    if case is None:
        raise ValueError("diagnostic coordinate case is absent from the official run")
    arm = next((item for item in spec["arms"] if item["arm_id"] == schedule_item["arm_id"]), None)
    if arm is None:
        raise ValueError("diagnostic coordinate arm is absent from the spec")
    runtime_pins = spec.get("runtime_pins", {})
    if not isinstance(runtime_pins, dict):
        raise ValueError("diagnostic runtime pins are invalid")
    config = _diagnostic_runtime_config(prepared.runtime_config, arm, runtime_pins)
    if config.fingerprint != arm.get("runtime_fingerprint"):
        raise ValueError(f"diagnostic arm {arm.get('arm_id')} runtime fingerprint mismatch")
    ownership_before_claim = await _verify_provider_startup_before_claim(
        config,
        runtime_pins,
        provider_stderr,
        provider_pid,
    )

    attempt = begin_diagnostic_attempt(
        root,
        experiment_id=experiment_id,
        spec_reference=spec_reference,
        expected_coordinate=coordinate,
    )
    stage = "attempt_binding"
    started = None
    runtime = None
    recorder = None
    result = None
    instruments = None
    derived = None
    append_completed = False
    try:
        if attempt["coordinate"] != coordinate:
            raise ValueError("durable diagnostic attempt claimed an unexpected coordinate")
        stage = "provider_ownership_recheck"
        ownership_after_claim = await _verify_provider_startup_before_claim(
            config,
            runtime_pins,
            provider_stderr,
            provider_pid,
        )
        if _provider_ownership_changed(ownership_before_claim, ownership_after_claim):
            raise ValueError("dedicated provider ownership changed across the durable claim")
        provider_ownership = (
            json.dumps(
                {
                    "verified": True,
                    "attempt": attempt["reference"],
                    "before_claim": ownership_before_claim,
                    "after_claim": ownership_after_claim,
                },
                indent=2,
                sort_keys=True,
            )
            + "\n"
        ).encode()
        stage = "instrumentation_begin"
        started = await begin_instrument_capture(
            config.endpoint or "",
            provider_stderr,
            attempt["reference"],
            provider_ownership,
        )
        stage = "provider_ownership_preinvoke"
        ownership_before_invocation = await _verify_provider_startup_before_claim(
            config,
            runtime_pins,
            provider_stderr,
            provider_pid,
        )
        if _provider_ownership_changed(ownership_before_claim, ownership_before_invocation):
            raise ValueError("dedicated provider ownership changed before model invocation")
        provider_ownership = (
            json.dumps(
                {
                    "verified": True,
                    "attempt": attempt["reference"],
                    "before_claim": ownership_before_claim,
                    "after_claim": ownership_after_claim,
                    "before_invocation": ownership_before_invocation,
                },
                indent=2,
                sort_keys=True,
            )
            + "\n"
        ).encode()
        recorder = OpenAICompatibleTraceRecorder()
        stage = "runtime_construction"
        runtime = LangGraphResearchRuntime(
            config,
            tools=build_case_tools(case.context),
            response_format=None,
            provider_trace_recorder=recorder,
        )
        request = ResearchRequest(
            prompt=case.prompt,
            thread_id=(f"diagnostic:{experiment_id}:{attempt['sequence']:04d}:{case.case_id}"),
            metadata={
                "case_id": case.case_id,
                "position": case.position,
                "arm_id": attempt["arm_id"],
                "repetition": attempt["repetition"],
                "qualification_only": qualification_only,
            },
        )
        stage = "model_invocation"
        result = await runtime.run(request)
        stage = "runtime_close"
        await _close_runtime(runtime)
        runtime = None
        stage = "instrumentation_end"
        instruments = await end_instrument_capture(started)
        instruments["provider_ownership_before.json"] = provider_ownership
        stage = "evaluation"
        result, parser_error, derived = _evaluate_result(
            result,
            case,
            max_total_tokens=prepared.max_total_tokens,
        )
        provider_traces = tuple(recorder.snapshot())
        raw_provider_bodies = {
            trace.sequence: raw
            for trace in provider_traces
            if (raw := recorder.raw_response_body(trace.sequence)) is not None
        }
        stage = "record_append"
        append_receipt = append_diagnostic_record(
            root,
            experiment_id=experiment_id,
            spec_reference=spec_reference,
            case_id=attempt["case_id"],
            arm_id=attempt["arm_id"],
            repetition=attempt["repetition"],
            attempt_reference=attempt["reference"],
            model_traces=result.model_call_traces,
            provider_traces=provider_traces,
            raw_provider_bodies=raw_provider_bodies,
            runtime_result_bytes=(result.model_dump_json(indent=2) + "\n").encode(),
            instrument_artifacts=instruments,
            parser_error=parser_error,
            derived=derived,
        )
        append_completed = True
        stage = "reconciliation"
        final_state = reconcile_diagnostic_run(
            root,
            experiment_id=experiment_id,
            spec_reference=spec_reference,
        )
        return {
            "experiment_id": experiment_id,
            "coordinate": coordinate,
            "excluded_from_analysis": schedule_item.get("excluded_from_analysis") is True,
            "apparatus_qualified": (qualification_only and append_receipt["stopped"] is not True),
            "append": append_receipt,
            "derived": derived,
            "state": final_state,
        }
    except (Exception, asyncio.CancelledError) as exc:
        error = f"{type(exc).__name__}: {exc}"
        abort_receipt = None
        abort_error = None
        if stage == "record_append":
            try:
                recovered_state = reconcile_diagnostic_run(
                    root,
                    experiment_id=experiment_id,
                    spec_reference=spec_reference,
                )
            except Exception as reconcile_exc:
                error += (
                    "; append-state reconciliation failed: "
                    f"{type(reconcile_exc).__name__}: {reconcile_exc}"
                )
            else:
                if (
                    recovered_state["record_count"] == state["record_count"] + 1
                    and recovered_state["coordinates"][-1] == coordinate
                ):
                    return {
                        "experiment_id": experiment_id,
                        "coordinate": coordinate,
                        "excluded_from_analysis": (
                            schedule_item.get("excluded_from_analysis") is True
                        ),
                        "apparatus_qualified": (
                            qualification_only and recovered_state["stopped"] is not True
                        ),
                        "append": {
                            "recovered_after_error": True,
                            "error": error,
                            "stopped": recovered_state["stopped"],
                        },
                        "derived": derived,
                        "state": recovered_state,
                    }
        if not append_completed:
            if runtime is not None:
                try:
                    await _close_runtime(runtime)
                except Exception as close_exc:
                    error += f"; runtime close failed: {type(close_exc).__name__}: {close_exc}"
            if started is not None and instruments is None:
                try:
                    instruments = await end_instrument_capture(started)
                except Exception as capture_exc:
                    error += (
                        "; final instrument capture failed: "
                        f"{type(capture_exc).__name__}: {capture_exc}"
                    )
            partial = _partial_artifacts(
                stage=stage,
                error=error,
                result=result,
                recorder=recorder,
                started=started,
                instruments=instruments,
                provider_ownership=provider_ownership,
            )
            try:
                abort_receipt = abort_diagnostic_attempt(
                    root,
                    experiment_id=experiment_id,
                    spec_reference=spec_reference,
                    attempt_reference=attempt["reference"],
                    stage=stage,
                    error=error,
                    partial_artifacts=partial,
                )
            except Exception as abort_exc:
                abort_error = f"{type(abort_exc).__name__}: {abort_exc}"
        diagnostic_error = DiagnosticExecutionError(
            stage,
            error,
            abort_receipt=abort_receipt,
            abort_error=abort_error,
        )
        if isinstance(exc, asyncio.CancelledError):
            raise
        raise diagnostic_error from exc


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    preflight = subcommands.add_parser("preflight")
    preflight.add_argument("--spec", type=Path, required=True)
    preflight.add_argument("--repo-root", type=Path, default=None, help=argparse.SUPPRESS)
    run_next = subcommands.add_parser("run-next")
    run_next.add_argument("--spec", type=Path, required=True)
    run_next.add_argument("--provider-stderr", type=Path, required=True)
    run_next.add_argument("--provider-pid", type=int, required=True)
    run_next.add_argument("--repo-root", type=Path, default=None, help=argparse.SUPPRESS)
    run_next.add_argument("--qualification-only", action="store_true")
    run_next.add_argument("--confirm-live-provider", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    root = (args.repo_root or Path(__file__).resolve().parents[2]).resolve()
    if args.command == "preflight":
        payload = preflight_diagnostic_spec(args.spec, repo_root=root)
        summary = {
            "experiment_id": payload["spec"]["experiment_id"],
            "admissible": payload["admissible"],
            "blocked_reason": payload["blocked_reason"],
            "warmup_count": len(payload["warmup_schedule"]),
            "analyzed_count": len(payload["expanded_schedule"]),
            "execution_count": len(payload["execution_schedule"]),
        }
        print(json.dumps(summary, indent=2, sort_keys=True))
        return 0 if payload["admissible"] else 2
    if not args.confirm_live_provider:
        parser.error("run-next requires --confirm-live-provider")
    try:
        receipt = asyncio.run(
            execute_next_diagnostic_coordinate(
                args.spec,
                repo_root=root,
                provider_stderr=args.provider_stderr,
                provider_pid=args.provider_pid,
                qualification_only=args.qualification_only,
            )
        )
    except DiagnosticExecutionError as exc:
        print(
            json.dumps(
                {
                    "stage": exc.stage,
                    "error": exc.error,
                    "abort": exc.abort_receipt,
                    "abort_error": exc.abort_error,
                },
                indent=2,
                sort_keys=True,
            ),
            file=sys.stderr,
        )
        return 2
    print(json.dumps(receipt, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["DiagnosticExecutionError", "execute_next_diagnostic_coordinate", "main"]
