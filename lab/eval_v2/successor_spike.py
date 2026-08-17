"""Preregistered comparison surface for the clean successor research runtime."""

from __future__ import annotations

import argparse
import json
import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from inspect_ai import Task
from inspect_ai import eval as inspect_eval
from inspect_ai.model import (
    ChatMessage,
    ChatMessageAssistant,
    ChatMessageTool,
    ModelOutput,
    ModelUsage,
)
from inspect_ai.solver import Generate, Solver, TaskState, solver
from inspect_ai.tool import ToolCall
from pydantic import BaseModel, ConfigDict, model_validator

from lab.eval_v2.inspect_task import (
    deterministic_pairwise_model,
    pairwise_dataset,
    scientific_components,
)
from lab.eval_v2.pairwise import (
    PairwiseAudit,
    PairwiseAuditRow,
    SourceSnapshot,
    load_pairwise_audit,
)
from src.llm.tool_payloads import encode_position_records, person_name_query_tokens
from src.research_runtime.contracts import (
    ResearchRequest,
    RunStatus,
    RuntimeArm,
    RuntimeConfig,
    TraceEvent,
    TraceEventType,
)
from src.research_runtime.runtime import LangGraphResearchRuntime
from src.research_runtime.tools import build_langchain_tools

REQUIRED_ARMS = tuple(arm.value for arm in RuntimeArm)
REQUIRED_TIERS = ("anthropic", "openai", "open_weight")
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SPEC = REPO_ROOT / "lab/eval_v2/specs/successor_runtime_spike_v1.json"
TOOL_NAMES = ("find_people", "get_member_vote_positions")
REQUIRED_CREDENTIALS = {
    "anthropic": "ANTHROPIC_API_KEY",
    "openai": "OPENAI_API_KEY",
    "open_weight": "OPENROUTER_API_KEY",
}

SYSTEM_PROMPT = """You are a legislative research agent comparing two members' voting records.
Resolve each named member with find_people, retrieve both complete records with
get_member_vote_positions, and compute agreements over shared vote events. Never count events
where only one member has a record. Refuse when either identity or a complete voting record is
unavailable. Return only the requested structured response."""


class PairwiseResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    refused: bool
    agreements: int | None = None
    shared_events: int | None = None

    @model_validator(mode="after")
    def _valid_shape(self) -> PairwiseResponse:
        if self.refused:
            if self.agreements is not None or self.shared_events is not None:
                raise ValueError("refusals cannot include answer counts")
        elif self.agreements is None or self.shared_events is None:
            raise ValueError("answers require agreements and shared_events")
        elif self.agreements < 0 or self.shared_events < 0:
            raise ValueError("answer counts cannot be negative")
        return self


@dataclass(frozen=True, slots=True)
class MatrixCell:
    cell_id: str
    arm: RuntimeArm
    tier: str
    model: str
    max_model_calls: int


def load_spike_spec(path: Path) -> dict[str, Any]:
    spec = json.loads(path.read_text(encoding="utf-8"))
    if spec.get("schema_version") != "successor-runtime-spike/v1":
        raise ValueError("unsupported successor spike schema_version")
    if spec.get("status") != "preregistered":
        raise ValueError("successor spike status must be preregistered")
    if spec.get("retry_policy") != "none":
        raise ValueError("successor spike retry_policy must be none")
    if spec.get("substitutions") is not False or spec.get("fallbacks") is not False:
        raise ValueError("successor spike substitutions and fallbacks must be false")
    if spec.get("tool_names") != list(TOOL_NAMES):
        raise ValueError(f"successor spike tool_names must be {TOOL_NAMES!r}")
    if not isinstance(spec.get("run_root"), str) or not spec["run_root"]:
        raise ValueError("successor spike run_root must be a non-empty string")
    if tuple(spec.get("arms", ())) != REQUIRED_ARMS:
        raise ValueError(f"successor spike arms must be {REQUIRED_ARMS!r}")
    models = spec.get("models")
    if (
        not isinstance(models, list)
        or tuple(model.get("tier") for model in models) != REQUIRED_TIERS
    ):
        raise ValueError(f"successor spike model tiers must be {REQUIRED_TIERS!r}")
    if not all(isinstance(model.get("model"), str) and model["model"] for model in models):
        raise ValueError("every successor spike model must have an identity")
    max_calls = spec.get("max_model_calls_per_cell")
    if not isinstance(max_calls, int) or isinstance(max_calls, bool) or not 1 <= max_calls <= 50:
        raise ValueError("max_model_calls_per_cell must be an integer from 1 to 50")
    samples = spec.get("samples")
    if (
        not isinstance(samples, list)
        or not samples
        or not all(isinstance(sample, dict) and sample.get("candidate_id") for sample in samples)
    ):
        raise ValueError("successor spike samples must identify at least one candidate")
    candidate_ids = [sample["candidate_id"] for sample in samples]
    if len(set(candidate_ids)) != len(candidate_ids):
        raise ValueError("successor spike sample candidate IDs must be unique")
    expected_trajectories = len(REQUIRED_ARMS) * len(REQUIRED_TIERS) * len(samples)
    if spec.get("trajectory_count") != expected_trajectories:
        raise ValueError(
            f"successor spike trajectory_count must be {expected_trajectories}"
        )
    return spec


def matrix_cells(spec: dict[str, Any]) -> tuple[MatrixCell, ...]:
    cells = []
    for arm_value in spec["arms"]:
        for model in spec["models"]:
            arm = RuntimeArm(arm_value)
            cells.append(
                MatrixCell(
                    cell_id=f"{arm.value}__{model['tier']}",
                    arm=arm,
                    tier=model["tier"],
                    model=model["model"],
                    max_model_calls=spec["max_model_calls_per_cell"],
                )
            )
    return tuple(cells)


def _json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def snapshot_tool_executor(
    source: SourceSnapshot,
) -> Callable[[str, dict[str, Any]], Any]:
    """Serve canonical product tool shapes from the frozen evaluation snapshot."""

    async def execute(name: str, arguments: dict[str, Any]) -> str:
        congress = str(arguments.get("congress", ""))
        chamber = str(arguments.get("chamber", ""))

        if name == "find_people":
            query = str(arguments.get("name", ""))
            tokens = person_name_query_tokens(query)
            people = []
            if congress == "118" and chamber == "house" and tokens:
                people = [
                    {"person_id": person_id, "name": person_name}
                    for person_id, person_name in source.people.items()
                    if source.votes.get(person_id)
                    and all(token in person_name.lower() for token in tokens)
                ]
            return json.dumps({"people": people, "count": len(people)})

        if name == "get_member_vote_positions":
            person_id = str(arguments.get("person_id", ""))
            rows = (
                [
                    (record.event_id, record.option)
                    for record in source.votes.get(person_id, ())
                ]
                if congress == "118" and chamber == "house"
                else []
            )
            if not rows:
                return json.dumps(
                    {
                        "error": (
                            f"Member '{person_id}' not found in {chamber} "
                            f"Congress {congress}."
                        )
                    }
                )
            return encode_position_records(person_id, congress, chamber, rows)

        raise ValueError(f"snapshot executor does not expose {name!r}")

    return execute


def trace_to_inspect_messages(trace: tuple[TraceEvent, ...]) -> list[ChatMessage]:
    """Translate the neutral trace at the Inspect boundary, not inside the runtime."""

    messages: list[ChatMessage] = []
    for event in trace:
        if event.type is TraceEventType.TOOL_CALL:
            if not event.call_id or not event.name or event.arguments is None:
                raise ValueError("tool_call trace event is incomplete")
            messages.append(
                ChatMessageAssistant(
                    content="",
                    tool_calls=[
                        ToolCall(
                            id=event.call_id,
                            function=event.name,
                            arguments=event.arguments,
                        )
                    ],
                )
            )
        elif event.type is TraceEventType.TOOL_RESULT:
            if not event.call_id or not event.name:
                raise ValueError("tool_result trace event is incomplete")
            content = event.content if isinstance(event.content, str) else _json(event.content)
            messages.append(
                ChatMessageTool(
                    content=content,
                    tool_call_id=event.call_id,
                    function=event.name,
                )
            )
        elif event.type is TraceEventType.FINAL_RESPONSE and event.content is not None:
            messages.append(ChatMessageAssistant(content=str(event.content)))
    return messages


def successor_inspect_task(
    rows: Sequence[PairwiseAuditRow],
    runtime: Any,
    *,
    scientific_scorer: Any = None,
) -> Task:
    """Run the serving runtime inside Inspect while preserving the existing scorer."""

    rows_by_id = {row.candidate.candidate_id: row for row in rows}
    if not rows_by_id or len(rows_by_id) != len(rows):
        raise ValueError("successor task rows must have unique candidate IDs")

    @solver(name=f"successor_{runtime.config.arm.value}")
    def successor_solver() -> Solver:
        async def solve(state: TaskState, generate: Generate) -> TaskState:
            del generate
            candidate_id = str(state.metadata["candidate_id"])
            row = rows_by_id[candidate_id]
            result = await runtime.run(
                ResearchRequest(
                    prompt=row.candidate.prompt,
                    thread_id=f"{runtime.config.fingerprint[:12]}-{row.candidate.candidate_id}",
                    metadata={"candidate_id": row.candidate.candidate_id},
                )
            )
            if result.status is RunStatus.APPARATUS_FAILURE:
                assert result.failure is not None
                raise RuntimeError(
                    f"{result.failure.kind.value}: {result.failure.exception_type}: "
                    f"{result.failure.message}"
                )
            state.messages.extend(trace_to_inspect_messages(result.trace))
            completion = _json(result.structured_response)
            output = ModelOutput.from_content(runtime.config.model, completion)
            output.usage = ModelUsage(
                input_tokens=result.metrics.input_tokens,
                output_tokens=result.metrics.output_tokens,
                total_tokens=result.metrics.total_tokens,
                total_cost=result.metrics.cost_usd,
            )
            output.time = result.metrics.latency_ms / 1000
            output.metadata = {
                "runtime_status": result.status.value,
                "runtime_metrics": result.metrics.model_dump(mode="json"),
                "runtime_config_hash": result.config.fingerprint,
            }
            state.output = output
            return state

        return solve

    return Task(
        dataset=pairwise_dataset(tuple(rows)),
        solver=successor_solver(),
        scorer=scientific_scorer or scientific_components(tuple(rows)),
        turn_limit=1,
        fail_on_error=False,
        name=f"successor_runtime_{runtime.config.arm.value}",
        version="1",
        metadata={
            "scientific_contract": "eval-v2",
            "runtime_config": runtime.config.model_dump(mode="json"),
            "runtime_config_hash": runtime.config.fingerprint,
        },
    )


def build_cell_runtime(cell: MatrixCell, source: SourceSnapshot) -> LangGraphResearchRuntime:
    from langchain.chat_models import init_chat_model

    executor = snapshot_tool_executor(source)
    tools = build_langchain_tools(TOOL_NAMES, executor)
    model = init_chat_model(cell.model, max_retries=0)
    return LangGraphResearchRuntime(
        RuntimeConfig(
            arm=cell.arm,
            model=cell.model,
            tool_names=TOOL_NAMES,
            system_prompt=SYSTEM_PROMPT,
            max_model_calls=cell.max_model_calls,
        ),
        tools=tools,
        response_format=PairwiseResponse,
        model=model,
    )


def _selected_rows(
    spec: dict[str, Any], audit: PairwiseAudit
) -> tuple[PairwiseAuditRow, ...]:
    rows = {row.candidate.candidate_id: row for row in audit.rows}
    selected = []
    for sample in spec["samples"]:
        candidate_id = str(sample["candidate_id"])
        if candidate_id not in rows:
            raise ValueError(f"successor spike candidate not found: {candidate_id}")
        row = rows[candidate_id]
        if "logical_position" in sample and row.candidate.position != sample["logical_position"]:
            raise ValueError(f"successor spike position changed for {candidate_id}")
        expected = "refusal" if row.candidate.is_refusal else "answerable"
        if "expected_behavior" in sample and sample["expected_behavior"] != expected:
            raise ValueError(f"successor spike behavior changed for {candidate_id}")
        selected.append(row)
    return tuple(selected)


def _require_credentials() -> None:
    missing = [name for name in REQUIRED_CREDENTIALS.values() if not os.environ.get(name)]
    if missing:
        raise RuntimeError(f"live successor matrix missing credentials: {', '.join(missing)}")


def _sample_summary(sample: Any) -> dict[str, Any]:
    error = getattr(sample, "error", None)
    scores = getattr(sample, "scores", None) or {}
    scientific = scores.get("scientific_components")
    output = getattr(sample, "output", None)
    output_metadata = (getattr(output, "metadata", None) or {}) if output else {}
    return {
        "candidate_id": str(sample.id),
        "operational_status": "APPARATUS_FAILURE" if error is not None else "MODEL_OUTCOME",
        "error": str(error) if error is not None else None,
        "scores": dict(scientific.value) if scientific is not None else None,
        "runtime_status": output_metadata.get("runtime_status"),
        "metrics": output_metadata.get("runtime_metrics"),
        "runtime_config_hash": output_metadata.get("runtime_config_hash"),
    }


def _cell_summary(cell: MatrixCell, logs: list[Any], expected_samples: int) -> dict[str, Any]:
    if len(logs) != 1:
        return {
            "cell_id": cell.cell_id,
            "arm": cell.arm.value,
            "tier": cell.tier,
            "model": cell.model,
            "operational_status": "APPARATUS_FAILURE",
            "error": f"expected one Inspect log, found {len(logs)}",
        }
    samples = list(logs[0].samples or ())
    sample_summaries = [_sample_summary(sample) for sample in samples]
    complete = (
        len(samples) == expected_samples
        and all(sample["operational_status"] == "MODEL_OUTCOME" for sample in sample_summaries)
        and all(sample["scores"] is not None for sample in sample_summaries)
    )
    score_totals = {
        key: sum(int(sample["scores"][key]) for sample in sample_summaries)
        for key in ("answer_pass", "evidence_pass", "corpus_admit")
        if complete
    }
    runtime_rows = [sample["metrics"] for sample in sample_summaries if sample["metrics"]]
    metrics = {
        "model_calls": sum(row["model_calls"] for row in runtime_rows),
        "input_tokens": sum(row["input_tokens"] for row in runtime_rows),
        "output_tokens": sum(row["output_tokens"] for row in runtime_rows),
        "total_tokens": sum(row["total_tokens"] for row in runtime_rows),
        "latency_ms": sum(row["latency_ms"] for row in runtime_rows),
    }
    return {
        "cell_id": cell.cell_id,
        "arm": cell.arm.value,
        "tier": cell.tier,
        "model": cell.model,
        "runtime_config_hash": next(
            (
                sample["runtime_config_hash"]
                for sample in sample_summaries
                if sample["runtime_config_hash"]
            ),
            None,
        ),
        "operational_status": "COMPLETED" if complete else "APPARATUS_FAILURE",
        "score_totals": score_totals if complete else None,
        "metrics": metrics,
        "samples": sample_summaries,
        "log_location": str(getattr(logs[0], "location", "")),
    }


def _trial_decision(cells: Sequence[dict[str, Any]]) -> dict[str, Any]:
    by_key = {(cell["arm"], cell["tier"]): cell for cell in cells}
    reasons = []
    advance = True
    for tier in REQUIRED_TIERS:
        bare = by_key.get((RuntimeArm.BARE.value, tier))
        candidate = by_key.get((RuntimeArm.DEEP_LEGISLATIVE.value, tier))
        if not bare or not candidate or any(
            cell["operational_status"] != "COMPLETED" for cell in (bare, candidate)
        ):
            advance = False
            reasons.append(f"{tier}: incomplete apparatus path")
            continue
        bare_scores = bare["score_totals"]
        candidate_scores = candidate["score_totals"]
        if not (
            candidate_scores["evidence_pass"] > bare_scores["evidence_pass"]
            and candidate_scores["corpus_admit"] > bare_scores["corpus_admit"]
        ):
            advance = False
            reasons.append(f"{tier}: no strict evidence and admission lift over bare")
        bare_tokens = bare["metrics"].get("total_tokens")
        candidate_tokens = candidate["metrics"].get("total_tokens")
        if not all(
            isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0
            for value in (bare_tokens, candidate_tokens)
        ):
            advance = False
            reasons.append(f"{tier}: token measurement unavailable")
        elif candidate_tokens > bare_tokens * 2:
            advance = False
            reasons.append(f"{tier}: token use exceeded the 2x ceiling")
        bare_latency = bare["metrics"].get("latency_ms")
        candidate_latency = candidate["metrics"].get("latency_ms")
        if not all(
            isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0
            for value in (bare_latency, candidate_latency)
        ):
            advance = False
            reasons.append(f"{tier}: latency measurement unavailable")
        elif candidate_latency > bare_latency * 2:
            advance = False
            reasons.append(f"{tier}: latency exceeded the 2x ceiling")
    return {
        "verdict": "ADVANCE_TO_LARGER_TRIAL" if advance else "STOP_OR_REVISE",
        "reasons": reasons,
    }


def execute_live_matrix(
    spec_path: Path = DEFAULT_SPEC,
    *,
    runtime_factory: Callable[[MatrixCell, SourceSnapshot], Any] = build_cell_runtime,
    display: str = "plain",
) -> dict[str, Any]:
    """Execute every preregistered cell once; failures never authorize retries."""

    spec = load_spike_spec(spec_path)
    _require_credentials()
    candidate_ids = tuple(str(sample["candidate_id"]) for sample in spec["samples"])
    audit = load_pairwise_audit(candidate_ids)
    rows = _selected_rows(spec, audit)
    source = audit.source
    shared_scorer = scientific_components(rows)
    evaluator_model = deterministic_pairwise_model(rows)
    run_root = (REPO_ROOT / str(spec["run_root"])).resolve()
    if REPO_ROOT not in run_root.parents:
        raise ValueError("successor spike run_root escapes repository")
    run_root.mkdir(parents=True, exist_ok=False)

    summaries = []
    for cell in matrix_cells(spec):
        try:
            runtime = runtime_factory(cell, source)
            logs = inspect_eval(
                successor_inspect_task(rows, runtime, scientific_scorer=shared_scorer),
                model=evaluator_model,
                trace=False,
                log_dir=str(run_root / cell.cell_id),
                log_format="eval",
                log_realtime=False,
                display=display,
                max_samples=1,
                retry_on_error=0,
                time_limit=int(runtime.config.timeout_seconds * len(rows)),
            )
            summaries.append(_cell_summary(cell, logs, len(rows)))
        except Exception as exc:
            summaries.append(
                {
                    "cell_id": cell.cell_id,
                    "arm": cell.arm.value,
                    "tier": cell.tier,
                    "model": cell.model,
                    "operational_status": "APPARATUS_FAILURE",
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )

    report = {
        "schema_version": "successor-runtime-spike-result/v1",
        "spec": str(spec_path),
        "sample_count_per_cell": len(rows),
        "cell_count": len(summaries),
        "cells": summaries,
        "decision": _trial_decision(summaries),
    }
    (run_root / "result.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return report


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", type=Path, default=DEFAULT_SPEC)
    parser.add_argument(
        "--execute-live-matrix",
        action="store_true",
        help="Required acknowledgement for the preregistered provider calls.",
    )
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    if not args.execute_live_matrix:
        raise SystemExit("NOT_EXECUTED: pass --execute-live-matrix after configuring credentials")
    print(json.dumps(execute_live_matrix(args.spec), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "MatrixCell",
    "load_spike_spec",
    "matrix_cells",
    "build_cell_runtime",
    "execute_live_matrix",
    "snapshot_tool_executor",
    "successor_inspect_task",
    "trace_to_inspect_messages",
]
