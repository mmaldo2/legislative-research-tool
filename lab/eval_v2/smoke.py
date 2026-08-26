"""Execute the separately authorized, non-certifying eval-v2 operational smoke."""

from __future__ import annotations

import argparse
import json
import os
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from inspect_ai import Task, eval
from inspect_ai.agent import AgentState
from inspect_ai.model import GenerateConfig, get_model
from inspect_ai.solver import TaskState, generate, solver, use_tools

from lab.eval_v2.claude_model import ClaudeAgentSDKAdapter
from lab.eval_v2.feasibility import assess_feasibility
from lab.eval_v2.inspect_task import (
    MOCK_MODEL_NAME,
    pairwise_dataset,
    pairwise_tools,
    scientific_components,
)
from lab.eval_v2.pairwise import PairwiseAudit, load_pairwise_audit
from lab.eval_v2.tinker_model import (
    native_tinker_runtime_factory,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SPEC = REPO_ROOT / "lab/eval_v2/specs/pairwise_operational_smoke_v1.json"


@contextmanager
def _inspect_trace_file(path: Path):
    name = "INSPECT_TRACE_FILE"
    prior = os.environ.get(name)
    if prior is not None:
        yield
        return
    os.environ[name] = str(path)
    try:
        yield
    finally:
        os.environ.pop(name, None)


def _load_spec(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if value.get("status") != "awaiting_explicit_authorization":
        raise ValueError("smoke specification is not awaiting explicit authorization")
    if value.get("trajectory_count") != 2 or value.get("retry_policy") != "none":
        raise ValueError("smoke specification does not describe the bounded two-route run")
    routes = value.get("routes")
    if not isinstance(routes, list) or [route.get("route") for route in routes] != [
        "claude",
        "tinker",
    ]:
        raise ValueError("smoke route population or order changed")
    return value


def _row(spec: dict[str, Any], audit: PairwiseAudit | None = None):
    candidate_id = str(spec["sample"]["candidate_id"])
    rows = [
        row
        for row in (audit or load_pairwise_audit()).rows
        if row.candidate.candidate_id == candidate_id
    ]
    if len(rows) != 1 or rows[0].candidate.position != spec["sample"]["logical_position"]:
        raise ValueError("smoke sample is absent or ambiguous")
    if rows[0].candidate.is_refusal:
        raise ValueError("operational smoke must use the frozen answerable sample")
    return rows[0]


def _claude_solver(adapter: ClaudeAgentSDKAdapter):
    @solver(name="eval_v2_claude_agent_sdk")
    def route_solver():
        async def solve(state: TaskState, generate):
            del generate
            agent_state = await adapter(AgentState(messages=list(state.messages)))
            state.messages = agent_state.messages
            state.output = agent_state.output
            return state

        return solve

    return route_solver()


def _task(row, route_solver=None, *, turn_limit: int = 6) -> Task:
    tools = pairwise_tools()
    return Task(
        dataset=pairwise_dataset([row]),
        solver=route_solver
        if route_solver is not None
        else [
            use_tools(*tools.values()),
            generate(
                tool_calls="loop",
                max_retries=0,
            ),
        ],
        scorer=scientific_components(),
        turn_limit=turn_limit,
        fail_on_error=False,
        name="lift_pairwise2_118house_eval_v2_operational_smoke",
        version="1",
        metadata={
            "scientific_contract": "eval-v2",
            "non_certifying_operational_smoke": True,
        },
        config=GenerateConfig(max_tool_output=200_000),
    )


def _route_summary(route: str, logs: list[Any]) -> dict[str, Any]:
    if len(logs) != 1:
        return {"route": route, "operational_status": "APPARATUS_FAILURE"}
    log = logs[0]
    samples = log.samples or ()
    completed = (
        len(samples) == 1
        and samples[0].output is not None
        and bool(samples[0].scores)
        and getattr(samples[0], "error", None) is None
    )
    return {
        "route": route,
        "operational_status": ("COMPLETED_MODEL_OUTCOME" if completed else "APPARATUS_FAILURE"),
        "answer_correctness_required": False,
        "tool_call_count_required": False,
        "log_location": str(getattr(log, "location", "")),
    }


def execute_paid_smoke(
    spec_path: Path = DEFAULT_SPEC,
    *,
    claude_adapter_factory: Callable[[dict[str, Any]], Any] | None = None,
    tinker_runtime_factory_override: Callable[[], Any] | None = None,
    display: str = "plain",
    raise_on_error: bool = False,
) -> dict[str, Any]:
    """Run each pre-authorized route at most once; never retry or substitute."""

    spec = _load_spec(spec_path)
    audit = load_pairwise_audit()
    feasibility = assess_feasibility(audit)
    if not feasibility.eligible:
        raise RuntimeError("scientific feasibility is INELIGIBLE; provider execution is blocked")
    row = _row(spec, audit)
    run_root = (REPO_ROOT / str(spec["run_root"])).resolve()
    if REPO_ROOT not in run_root.parents:
        raise ValueError("smoke run root escapes repository")
    if run_root.exists():
        raise FileExistsError("smoke run root already exists; execution will not resume or retry")
    run_root.mkdir(parents=True)

    route_by_name = {route["route"]: route for route in spec["routes"]}
    claude_route = route_by_name["claude"]
    if claude_adapter_factory is None:
        tools = pairwise_tools()
        find_people = tools["find_people"]
        search_vote_events = tools["search_vote_events"]
        claude_adapter = ClaudeAgentSDKAdapter(
            model_name=str(claude_route["model"]),
            tools={
                "find_people": find_people,
                "search_vote_events": search_vote_events,
            },
            max_turns=int(claude_route["max_agent_turns"]),
            max_budget_usd=float(claude_route["hard_cap_usd"]),
        )
    else:
        claude_adapter = claude_adapter_factory(claude_route)
    summaries: list[dict[str, Any]] = []
    try:
        with _inspect_trace_file(run_root / "inspect-trace.log"):
            claude_logs = eval(
                _task(
                    row,
                    _claude_solver(claude_adapter),
                    turn_limit=int(claude_route["max_agent_turns"]),
                ),
                model=get_model(MOCK_MODEL_NAME, memoize=False),
                trace=False,
                log_dir=str(run_root / "claude"),
                log_format="eval",
                log_realtime=False,
                display=display,
                max_samples=1,
                retry_on_error=0,
                time_limit=int(claude_route["time_limit_seconds"]),
            )
        summaries.append(_route_summary("claude", claude_logs))
    except Exception as exc:
        if raise_on_error:
            raise
        summaries.append(
            {
                "route": "claude",
                "operational_status": "APPARATUS_FAILURE",
                "error_type": type(exc).__name__,
            }
        )

    tinker_route = route_by_name["tinker"]
    runtime_factory = tinker_runtime_factory_override or native_tinker_runtime_factory(
        model_name=str(tinker_route["model"]),
        adapter_path=str(tinker_route["adapter_path"]),
    )
    tinker_model = get_model(
        f"eval_v2_tinker/{tinker_route['model']}",
        runtime_factory=runtime_factory,
        adapter_id=str(tinker_route["adapter_id"]),
        config=GenerateConfig(
            max_tokens=int(tinker_route["max_tokens_per_turn"]),
            temperature=float(tinker_route["temperature"]),
            top_p=float(tinker_route["top_p"]),
        ),
        memoize=False,
    )
    try:
        with _inspect_trace_file(run_root / "inspect-trace.log"):
            tinker_logs = eval(
                _task(row, turn_limit=int(tinker_route["max_model_turns"])),
                model=tinker_model,
                trace=False,
                log_dir=str(run_root / "tinker"),
                log_format="eval",
                log_realtime=False,
                display=display,
                max_samples=1,
                retry_on_error=0,
                time_limit=int(tinker_route["time_limit_seconds"]),
            )
        summaries.append(_route_summary("tinker", tinker_logs))
    except Exception as exc:
        if raise_on_error:
            raise
        summaries.append(
            {
                "route": "tinker",
                "operational_status": "APPARATUS_FAILURE",
                "error_type": type(exc).__name__,
            }
        )

    report = {
        "schema_version": "eval-v2-operational-smoke-result/v1",
        "scientific_certification": False,
        "routes": summaries,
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
        "--execute-paid-smoke",
        action="store_true",
        help="Required acknowledgement after fresh explicit user authorization.",
    )
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    if not args.execute_paid_smoke:
        raise SystemExit(
            "NOT_EXECUTED: fresh explicit authorization and --execute-paid-smoke are required"
        )
    print(json.dumps(execute_paid_smoke(args.spec), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["DEFAULT_SPEC", "execute_paid_smoke"]
