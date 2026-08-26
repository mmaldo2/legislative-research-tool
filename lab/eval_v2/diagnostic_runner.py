"""Execute one preregistered diagnostic coordinate with fail-closed instrumentation."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from lab.eval_v2.bill_case_brief import LegislativeCaseBrief
from lab.eval_v2.bill_case_brief_gold import VerdictValue, score_case_brief
from lab.eval_v2.bill_case_brief_tools import build_case_tools, validate_raw_tool_results
from lab.eval_v2.diagnostic_experiments import (
    InstrumentCaptureStart,
    abort_diagnostic_attempt,
    append_diagnostic_record,
    begin_diagnostic_attempt,
    begin_instrument_capture,
    end_instrument_capture,
    preflight_diagnostic_spec,
    reconcile_diagnostic_run,
)
from lab.eval_v2.successor_case_brief import PreparedCase, PreparedRun, preflight_run_spec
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
    {"capacity-cliff-v1", "capacity-cliff-v2", "capacity-cliff-v3"}
)
_RUNTIME_CLOSE_TIMEOUT_SECONDS = 10.0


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


def _runtime_for_arm(prepared: PreparedRun, arm: Mapping[str, Any]) -> RuntimeConfig:
    config = prepared.runtime_config.model_copy(
        update={
            "model": arm["model"],
            "model_digest": arm["model_digest"],
            "context_window_tokens": arm["requested_context_tokens"],
        }
    )
    if config.fingerprint != arm.get("runtime_fingerprint"):
        raise ValueError(f"diagnostic arm {arm.get('arm_id')} runtime fingerprint mismatch")
    return config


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
) -> dict[str, bytes]:
    artifacts = dict(instruments or {})
    if started is not None:
        artifacts.setdefault("gpu_before.csv", started.gpu_before)
        artifacts.setdefault("instrumentation_probe.json", started.instrumentation_probe)
        artifacts.setdefault("provider_identity.txt", started.provider_identity)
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
    config = _runtime_for_arm(prepared, arm)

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
        stage = "instrumentation_begin"
        started = await begin_instrument_capture(
            config.endpoint or "",
            provider_stderr,
            attempt["reference"],
        )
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
