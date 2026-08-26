"""Preregistered comparison surface for the clean successor research runtime."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, build_opener

import httpx
from inspect_ai import Task
from inspect_ai import eval_async as inspect_eval_async
from inspect_ai._eval.eval import init_eval_display
from inspect_ai._util._async import run_coroutine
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

from lab.eval_v2.exposure_ledger import (
    audit_exposure_cohort,
    claim_exposure_candidate,
    registered_exposure_families,
)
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
    snapshot_person_id_lookup_payload,
)
from lab.eval_v2.successor_heldout import (
    build_heldout_gold_audit,
    heldout_plumbing_decision,
    validate_heldout_plumbing_contract,
)
from lab.eval_v2.successor_stability import (
    response_signature,
    stability_decision,
    stability_decision_v2,
    valid_positive_metric,
    validate_stability_contract,
    validate_stability_contract_v2,
)
from src.llm.tool_payloads import (
    build_position_comparison_payload,
    encode_position_records,
    person_name_query_tokens,
)
from src.research_runtime.contracts import (
    DecodingConfig,
    RefusalEvidencePolicy,
    ResearchRequest,
    RunStatus,
    RuntimeArm,
    RuntimeConfig,
    TraceEvent,
    TraceEventType,
)
from src.research_runtime.runtime import LangGraphResearchRuntime
from src.research_runtime.tools import (
    build_langchain_tools,
    build_langchain_tools_from_definitions,
    select_research_tool_definitions,
)

REQUIRED_ARMS = tuple(arm.value for arm in RuntimeArm)
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SPEC = REPO_ROOT / "lab/eval_v2/specs/successor_runtime_spike_v1.json"
DEFAULT_PILOT_SPEC = REPO_ROOT / "lab/eval_v2/specs/successor_local_pilot_v1.json"
DEFAULT_COMPARISON_PILOT_SPEC = (
    REPO_ROOT / "lab/eval_v2/specs/successor_local_qwen35_comparison_pilot_v1.json"
)
DEFAULT_STABILITY_PILOT_SPEC = (
    REPO_ROOT / "lab/eval_v2/specs/successor_local_qwen35_stability_pilot_v1.json"
)
DEFAULT_STABILITY_V2_SPEC = (
    REPO_ROOT / "lab/eval_v2/specs/successor_local_qwen35_stability_16k_flash_attn_off_v2.json"
)
DEFAULT_REFUSAL_MICROTEST_SPEC = (
    REPO_ROOT / "lab/eval_v2/specs/successor_local_qwen35_refusal_id_microtest_v4.json"
)
DEFAULT_HELDOUT_PLUMBING_SPEC = (
    REPO_ROOT / "lab/eval_v2/specs/successor_local_qwen35_heldout_plumbing_v3.json"
)
TOOL_NAMES = ("find_people", "get_member_vote_positions")
COMPARISON_TOOL_NAMES = ("find_people", "compare_member_vote_positions")
REFUSAL_SAFE_COMPARISON_TOOL_NAMES = (
    "find_people",
    "get_person_by_id",
    "compare_member_vote_positions",
)
SUPPORTED_TOOL_PROFILES = (
    TOOL_NAMES,
    COMPARISON_TOOL_NAMES,
    REFUSAL_SAFE_COMPARISON_TOOL_NAMES,
)
REQUIRED_CREDENTIALS = {
    "anthropic": "ANTHROPIC_API_KEY",
    "openai": "OPENAI_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
}
SUPPORTED_PROVIDERS = ("hosted", "local_openai_compatible")

SYSTEM_PROMPT = """You are a legislative research agent comparing two members' voting records.
Resolve each named member with find_people, retrieve both complete records with
get_member_vote_positions, and compute agreements over shared vote events. Never count events
where only one member has a record. Refuse when either identity or a complete voting record is
unavailable. Return only the requested structured response."""

COMPARISON_SYSTEM_PROMPT = """You are a legislative research agent comparing two members'
voting records. Resolve each named member with find_people. If both identities resolve uniquely,
call compare_member_vote_positions once with those two person IDs. Its counts are computed
deterministically from the complete records; report them exactly. Refuse when either identity is
unavailable or ambiguous. You must finish by calling the PairwiseResponse response-format tool;
never answer in prose. For an answer, pass refused=false plus the exact agreements and
shared_events counts. For a refusal, pass refused=true and omit both counts."""

REFUSAL_SAFE_COMPARISON_SYSTEM_PROMPT = """You are a legislative research agent comparing two
members' voting records. Resolve name references with find_people. Resolve ID-looking references
with get_person_by_id. Before refusing because any identity is unavailable, you must call the
appropriate identity tool and observe authoritative evidence: a name lookup that does not resolve
uniquely, or get_person_by_id returning status=not_found. Never refuse from the prompt alone. If
both identities resolve uniquely, call compare_member_vote_positions once with those two person
IDs. Its counts are computed deterministically from complete records; report them exactly. You
must finish by calling the PairwiseResponse response-format tool; never answer in prose. For an
answer, pass refused=false plus the exact agreements and shared_events counts. For a refusal, pass
refused=true and omit both counts."""

COMPARISON_PROFILES = {
    COMPARISON_TOOL_NAMES: (("find_people",), COMPARISON_SYSTEM_PROMPT),
    REFUSAL_SAFE_COMPARISON_TOOL_NAMES: (
        ("find_people", "get_person_by_id"),
        REFUSAL_SAFE_COMPARISON_SYSTEM_PROMPT,
    ),
}

COMPARISON_TOOL_DEFINITION = {
    "name": "compare_member_vote_positions",
    "description": (
        "Compare two resolved members across all shared yea/nay roll calls in a Congress and "
        "chamber. Returns exact agreements and shared-event counts computed deterministically, "
        "plus a content-addressed proof and small agreement/disagreement samples. Resolve each "
        "member ID with find_people or get_person_by_id first."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "person_a_id": {
                "type": "string",
                "description": "First member person_id returned by an identity lookup.",
            },
            "person_b_id": {
                "type": "string",
                "description": "Second member person_id returned by an identity lookup.",
            },
            "congress": {
                "type": "string",
                "description": "The Congress number, e.g. '118'.",
            },
            "chamber": {
                "type": "string",
                "description": "The chamber: 'house' or 'senate'.",
            },
        },
        "required": ["person_a_id", "person_b_id", "congress", "chamber"],
    },
}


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
    provider: str = "hosted"
    base_url: str | None = None
    model_digest: str | None = None
    tool_names: tuple[str, ...] = TOOL_NAMES
    decoding: DecodingConfig | None = None
    repetition: int = 1


@dataclass(frozen=True, slots=True)
class _PreparedRuntime:
    value: Any = None
    failure: str | None = None


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(
        self,
        req: Any,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> None:
        del req, fp, code, msg, headers, newurl
        return None


@contextmanager
def _inspect_run_environment(run_root: Path) -> Iterator[None]:
    overrides = {
        "INSPECT_TRACE_FILE": str(run_root / "inspect-trace.log"),
        # Inspect exposes no public switch for its optional desktop-view signal.
        # Its own test guard is the only supported path that suppresses that
        # out-of-run-root write; it has no other behavior in inspect_ai.
        "PYTEST_VERSION": "successor-disable-inspect-view-notification",
    }
    prior = {name: os.environ.get(name) for name in overrides}
    os.environ.update(overrides)
    try:
        yield
    finally:
        for name, value in prior.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def _validated_local_base_url(value: object) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("local_openai_compatible models require base_url")
    parsed = urlparse(value)
    if (
        parsed.scheme != "http"
        or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
        or parsed.path.rstrip("/") != "/v1"
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("local model base_url must be an unauthenticated loopback HTTP URL")
    return value.rstrip("/")


def load_spike_spec(path: Path) -> dict[str, Any]:
    spec = json.loads(path.read_text(encoding="utf-8"))
    schema_version = spec.get("schema_version")
    if schema_version not in {"successor-runtime-spike/v1", "successor-runtime-spike/v2"}:
        raise ValueError("unsupported successor spike schema_version")
    if spec.get("status") != "preregistered":
        raise ValueError("successor spike status must be preregistered")
    if spec.get("retry_policy") != "none":
        raise ValueError("successor spike retry_policy must be none")
    if spec.get("substitutions") is not False or spec.get("fallbacks") is not False:
        raise ValueError("successor spike substitutions and fallbacks must be false")
    tool_names = tuple(spec.get("tool_names", ()))
    if tool_names not in SUPPORTED_TOOL_PROFILES:
        raise ValueError(f"successor spike tool_names must be one of {SUPPORTED_TOOL_PROFILES!r}")
    if not isinstance(spec.get("run_root"), str) or not spec["run_root"]:
        raise ValueError("successor spike run_root must be a non-empty string")
    arms = tuple(spec.get("arms", ()))
    if not arms or len(set(arms)) != len(arms) or any(arm not in REQUIRED_ARMS for arm in arms):
        raise ValueError(
            f"successor spike arms must be a non-empty unique subset of {REQUIRED_ARMS!r}"
        )
    models = spec.get("models")
    if (
        not isinstance(models, list)
        or not models
        or not all(isinstance(model, dict) for model in models)
    ):
        raise ValueError("successor spike models must be a non-empty list")
    tiers = tuple(model.get("tier") for model in models)
    if not all(isinstance(tier, str) and tier for tier in tiers) or len(set(tiers)) != len(tiers):
        raise ValueError("successor spike model tiers must be non-empty and unique")
    if not all(isinstance(model.get("model"), str) and model["model"] for model in models):
        raise ValueError("every successor spike model must have an identity")
    for model in models:
        provider = model.get("provider", "hosted")
        if provider not in SUPPORTED_PROVIDERS:
            raise ValueError(f"unsupported successor spike provider: {provider!r}")
        if provider == "local_openai_compatible":
            model["base_url"] = _validated_local_base_url(model.get("base_url"))
            model_digest = model.get("model_digest")
            if model_digest is not None and (
                not isinstance(model_digest, str)
                or len(model_digest) != 64
                or any(character not in "0123456789abcdef" for character in model_digest)
            ):
                raise ValueError(
                    "local model_digest must be a 64-character lowercase hexadecimal digest"
                )
        elif str(model["model"]).partition(":")[0] not in REQUIRED_CREDENTIALS:
            raise ValueError(f"unsupported hosted model provider: {model['model']!r}")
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
    repetitions = spec.get("repetitions", 1)
    if (
        not isinstance(repetitions, int)
        or isinstance(repetitions, bool)
        or not 1 <= repetitions <= 20
    ):
        raise ValueError("successor spike repetitions must be an integer from 1 to 20")
    spec["repetitions"] = repetitions
    expected_trajectories = len(arms) * len(models) * len(samples) * repetitions
    if spec.get("trajectory_count") != expected_trajectories:
        raise ValueError(f"successor spike trajectory_count must be {expected_trajectories}")
    decision_rule = spec.get("decision_rule")
    if not isinstance(decision_rule, dict):
        raise ValueError("successor spike decision_rule must be an object")
    decision_mode = decision_rule.setdefault("mode", "strict_lift")
    stability_modes = {"stability_contract", "stability_contract_v2"}
    heldout_mode = "heldout_plumbing_contract_v1"
    if decision_mode not in {
        "strict_lift",
        "absolute_contract",
        heldout_mode,
        *stability_modes,
    }:
        raise ValueError(f"unsupported successor spike decision mode: {decision_mode!r}")
    if repetitions > 1 and decision_mode not in stability_modes:
        raise ValueError("repeated successor spikes require a stability contract decision mode")
    if decision_mode in {"stability_contract_v2", heldout_mode} and any(
        model.get("provider", "hosted") == "local_openai_compatible"
        and model.get("model_digest") is None
        for model in models
    ):
        raise ValueError(f"{decision_mode} requires model_digest for every local model")
    raw_decoding = spec.get("decoding")
    if raw_decoding is None:
        if decision_mode in {"stability_contract_v2", heldout_mode}:
            raise ValueError(f"{decision_mode} requires an explicit decoding object")
    else:
        try:
            decoding = DecodingConfig.model_validate(raw_decoding)
        except ValueError as exc:
            raise ValueError("successor spike decoding configuration is invalid") from exc
        if decoding.top_k is not None:
            raise ValueError(
                "successor runtime decoding.top_k must be null because the current provider "
                "transports do not expose top-k sampling"
            )
        spec["decoding"] = decoding.model_dump(mode="json")
    if decision_mode == "absolute_contract":
        required_passes = decision_rule.get("required_passes_per_cell")
        if required_passes != len(samples):
            raise ValueError(
                "absolute_contract required_passes_per_cell must equal the sample count"
            )
        for field in ("max_input_tokens_per_cell", "max_latency_ms_per_cell"):
            value = decision_rule.get(field)
            if not isinstance(value, (int, float)) or isinstance(value, bool) or value <= 0:
                raise ValueError(f"absolute_contract {field} must be positive")
    if decision_mode in stability_modes:
        validator = (
            validate_stability_contract_v2
            if decision_mode == "stability_contract_v2"
            else validate_stability_contract
        )
        validator(
            arms=arms,
            repetitions=repetitions,
            sample_count=len(samples),
            rule=decision_rule,
            bare_arm=RuntimeArm.BARE.value,
        )
    elif decision_mode == heldout_mode:
        validate_heldout_plumbing_contract(
            arms=arms,
            repetitions=repetitions,
            sample_count=len(samples),
            model_count=len(models),
            rule=decision_rule,
            bare_arm=RuntimeArm.BARE.value,
        )
    elif arms != REQUIRED_ARMS:
        raise ValueError(f"{decision_mode} requires arms in canonical order {REQUIRED_ARMS!r}")
    return spec


def matrix_cells(spec: dict[str, Any]) -> tuple[MatrixCell, ...]:
    cells = []
    repetitions = int(spec.get("repetitions", 1))
    decoding = DecodingConfig.model_validate(spec["decoding"]) if "decoding" in spec else None
    for arm_value in spec["arms"]:
        for model in spec["models"]:
            arm = RuntimeArm(arm_value)
            for repetition in range(1, repetitions + 1):
                base_id = f"{arm.value}__{model['tier']}"
                cell_id = base_id if repetitions == 1 else f"{base_id}__r{repetition:02d}"
                cells.append(
                    MatrixCell(
                        cell_id=cell_id,
                        arm=arm,
                        tier=model["tier"],
                        model=model["model"],
                        max_model_calls=spec["max_model_calls_per_cell"],
                        provider=model.get("provider", "hosted"),
                        base_url=model.get("base_url"),
                        model_digest=model.get("model_digest"),
                        tool_names=tuple(spec["tool_names"]),
                        decoding=decoding,
                        repetition=repetition,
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

        if name == "get_person_by_id":
            return json.dumps(
                snapshot_person_id_lookup_payload(
                    source,
                    str(arguments.get("person_id", "")),
                    congress,
                    chamber,
                )
            )

        if name == "get_member_vote_positions":
            person_id = str(arguments.get("person_id", ""))
            rows = (
                [(record.event_id, record.option) for record in source.votes.get(person_id, ())]
                if congress == "118" and chamber == "house"
                else []
            )
            if not rows:
                return json.dumps(
                    {"error": (f"Member '{person_id}' not found in {chamber} Congress {congress}.")}
                )
            return encode_position_records(person_id, congress, chamber, rows)

        if name == "compare_member_vote_positions":
            person_a_id = str(arguments.get("person_a_id", ""))
            person_b_id = str(arguments.get("person_b_id", ""))
            if congress != "118" or chamber != "house":
                return json.dumps(
                    {"error": f"Comparison unavailable in {chamber} Congress {congress}."}
                )
            missing = [
                person_id
                for person_id in (person_a_id, person_b_id)
                if not source.votes.get(person_id)
            ]
            if missing:
                return json.dumps(
                    {"error": f"Member '{missing[0]}' not found in house Congress 118."}
                )
            payload = build_position_comparison_payload(
                person_a_id,
                person_b_id,
                congress,
                chamber,
                [(record.event_id, record.option) for record in source.votes[person_a_id]],
                [(record.event_id, record.option) for record in source.votes[person_b_id]],
            )
            return _json(payload)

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
    on_request_submitted: Callable[[str], None] | None = None,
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
            if on_request_submitted is not None:
                on_request_submitted(candidate_id)
            result = await runtime.run(
                ResearchRequest(
                    prompt=row.candidate.prompt,
                    thread_id=f"{runtime.config.fingerprint[:12]}-{row.candidate.candidate_id}",
                    metadata=_successor_request_metadata(row),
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


def _successor_request_metadata(row: PairwiseAuditRow) -> dict[str, Any]:
    metadata: dict[str, Any] = {"candidate_id": row.candidate.candidate_id}
    if row.candidate.is_refusal:
        metadata["expected_refusal_evidence"] = {
            "person_id": row.candidate.person_a,
            "congress": "118",
            "chamber": "house",
        }
    return metadata


def build_cell_runtime(
    cell: MatrixCell,
    source: SourceSnapshot,
    *,
    http_async_client: Any | None = None,
) -> LangGraphResearchRuntime:
    from langchain.chat_models import init_chat_model

    if cell.decoding is not None and cell.decoding.top_k is not None:
        raise ValueError("successor runtime requests cannot apply decoding.top_k")
    executor = snapshot_tool_executor(source)
    comparison_profile = COMPARISON_PROFILES.get(cell.tool_names)
    if comparison_profile is not None:
        canonical_tool_names, system_prompt = comparison_profile
        definitions = (
            *select_research_tool_definitions(canonical_tool_names),
            COMPARISON_TOOL_DEFINITION,
        )
        tools = build_langchain_tools_from_definitions(definitions, executor)
    else:
        tools = build_langchain_tools(cell.tool_names, executor)
        system_prompt = SYSTEM_PROMPT
    decoding_kwargs = (
        {
            "temperature": cell.decoding.temperature,
            "top_p": cell.decoding.top_p,
            "seed": cell.decoding.seed,
        }
        if cell.decoding is not None
        else {}
    )
    if cell.provider == "local_openai_compatible":
        assert cell.base_url is not None
        client_kwargs = (
            {"http_async_client": http_async_client} if http_async_client is not None else {}
        )
        model = init_chat_model(
            cell.model,
            model_provider="openai",
            base_url=cell.base_url,
            api_key="ollama",
            max_retries=0,
            **decoding_kwargs,
            **client_kwargs,
        )
    else:
        model = init_chat_model(cell.model, max_retries=0, **decoding_kwargs)
    return LangGraphResearchRuntime(
        RuntimeConfig(
            arm=cell.arm,
            model=cell.model,
            provider=cell.provider,
            endpoint=cell.base_url,
            model_digest=cell.model_digest,
            tool_names=cell.tool_names,
            system_prompt=system_prompt,
            decoding=cell.decoding,
            refusal_evidence_policy=_refusal_evidence_policy(cell.tool_names),
            max_model_calls=cell.max_model_calls,
        ),
        tools=tools,
        response_format=PairwiseResponse,
        model=model,
    )


def _selected_rows(spec: dict[str, Any], audit: PairwiseAudit) -> tuple[PairwiseAuditRow, ...]:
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


def _require_credentials(spec: dict[str, Any]) -> None:
    required = {
        REQUIRED_CREDENTIALS[prefix]
        for model in spec["models"]
        if model.get("provider", "hosted") == "hosted"
        and (prefix := str(model["model"]).partition(":")[0]) in REQUIRED_CREDENTIALS
    }
    missing = [name for name in sorted(required) if not os.environ.get(name)]
    if missing:
        raise RuntimeError(f"live successor matrix missing credentials: {', '.join(missing)}")


def _fetch_local_json(url: str) -> Any:
    """Read JSON from loopback without allowing redirects to escape the origin."""

    with build_opener(_NoRedirectHandler()).open(url, timeout=5) as response:  # noqa: S310
        return json.loads(response.read())


def _preflight_models(spec: dict[str, Any]) -> None:
    """Fail before creating a run directory when a frozen local model is unavailable."""

    available_by_endpoint: dict[str, set[str]] = {}
    digests_by_endpoint: dict[str, dict[str, str]] = {}
    for model in spec["models"]:
        if model.get("provider", "hosted") != "local_openai_compatible":
            continue
        base_url = _validated_local_base_url(model.get("base_url"))
        if base_url not in available_by_endpoint:
            try:
                payload = _fetch_local_json(f"{base_url}/models")
            except Exception as exc:
                raise RuntimeError(
                    f"local model endpoint is unavailable at {base_url}; start Ollama first"
                ) from exc
            if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
                raise RuntimeError(
                    f"local model endpoint returned an invalid model list: {base_url}"
                )
            available_by_endpoint[base_url] = {
                str(row.get("id"))
                for row in payload.get("data", ())
                if isinstance(row, dict) and row.get("id")
            }
        available = available_by_endpoint[base_url]
        if model["model"] not in available:
            raise RuntimeError(
                f"local model {model['model']!r} is not served by {base_url}; "
                "install it or create it from the pilot Modelfile"
            )
        expected_digest = model.get("model_digest")
        if expected_digest is not None:
            if base_url not in digests_by_endpoint:
                parsed = urlparse(base_url)
                origin = f"{parsed.scheme}://{parsed.netloc}"
                try:
                    tags_payload = _fetch_local_json(f"{origin}/api/tags")
                except Exception as exc:
                    raise RuntimeError(
                        "local model manifest endpoint is unavailable at "
                        f"{origin}/api/tags; start Ollama first"
                    ) from exc
                if not isinstance(tags_payload, dict) or not isinstance(
                    tags_payload.get("models"), list
                ):
                    raise RuntimeError(
                        f"local model manifest endpoint returned invalid data: {origin}/api/tags"
                    )
                digests_by_endpoint[base_url] = {
                    str(name): str(row["digest"])
                    for row in tags_payload["models"]
                    if isinstance(row, dict)
                    and isinstance(row.get("digest"), str)
                    and (name := row.get("name") or row.get("model"))
                }
            actual_digest = digests_by_endpoint[base_url].get(model["model"])
            if actual_digest != expected_digest:
                raise RuntimeError(
                    f"local model {model['model']!r} manifest digest mismatch: "
                    f"expected {expected_digest}, found {actual_digest or 'missing'}; "
                    "recreate it from the pilot Modelfile"
                )


def _sample_summary(sample: Any) -> dict[str, Any]:
    error = getattr(sample, "error", None)
    scores = getattr(sample, "scores", None) or {}
    scientific = scores.get("scientific_components")
    output = getattr(sample, "output", None)
    output_metadata = (getattr(output, "metadata", None) or {}) if output else {}
    completion = getattr(output, "completion", None) if output else None
    return {
        "candidate_id": str(sample.id),
        "operational_status": "APPARATUS_FAILURE" if error is not None else "MODEL_OUTCOME",
        "error": str(error) if error is not None else None,
        "scores": dict(scientific.value) if scientific is not None else None,
        "score_metadata": (
            dict(getattr(scientific, "metadata", None) or {}) if scientific is not None else None
        ),
        "score_explanation": (
            getattr(scientific, "explanation", None) if scientific is not None else None
        ),
        "runtime_status": output_metadata.get("runtime_status"),
        "response": response_signature(completion),
        "metrics": output_metadata.get("runtime_metrics"),
        "runtime_config_hash": output_metadata.get("runtime_config_hash"),
    }


def _cell_result_identity(cell: MatrixCell) -> dict[str, Any]:
    return {
        "cell_id": cell.cell_id,
        "arm": cell.arm.value,
        "tier": cell.tier,
        "repetition": cell.repetition,
        "model": cell.model,
        "provider": cell.provider,
        "endpoint": cell.base_url,
        "model_digest": cell.model_digest,
        **(
            {"decoding": cell.decoding.model_dump(mode="json")} if cell.decoding is not None else {}
        ),
    }


def _apparatus_failure_summary(cell: MatrixCell, error: str) -> dict[str, Any]:
    return {
        **_cell_result_identity(cell),
        "operational_status": "APPARATUS_FAILURE",
        "error": error,
    }


def _valid_runtime_metrics(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    positive_fields = ("model_calls", "input_tokens", "total_tokens", "latency_ms")
    if not all(valid_positive_metric(value.get(field)) for field in positive_fields):
        return False
    output_tokens = value.get("output_tokens")
    return (
        isinstance(output_tokens, (int, float))
        and not isinstance(output_tokens, bool)
        and output_tokens >= 0
    )


def _cell_summary(
    cell: MatrixCell,
    logs: list[Any],
    expected_samples: int,
    *,
    expected_runtime_config_hash: str | None = None,
) -> dict[str, Any]:
    if len(logs) != 1:
        return _apparatus_failure_summary(
            cell,
            f"expected one Inspect log, found {len(logs)}",
        )
    log = logs[0]
    log_status = getattr(log, "status", None)
    log_error = getattr(log, "error", None)
    log_invalidated = bool(getattr(log, "invalidated", False))
    if log_status != "success" or log_error is not None or log_invalidated:
        details = str(log_error or "Inspect log did not finish successfully")
        if log_invalidated:
            details = f"{details}; log invalidated"
        return _apparatus_failure_summary(cell, details)
    samples = list(log.samples or ())
    sample_summaries = [_sample_summary(sample) for sample in samples]
    runtime_hashes = [sample["runtime_config_hash"] for sample in sample_summaries]
    complete = (
        len(samples) == expected_samples
        and all(sample["operational_status"] == "MODEL_OUTCOME" for sample in sample_summaries)
        and all(sample["scores"] is not None for sample in sample_summaries)
        and all(_valid_runtime_metrics(sample["metrics"]) for sample in sample_summaries)
        and all(isinstance(value, str) and value for value in runtime_hashes)
        and len(set(runtime_hashes)) == 1
        and (
            expected_runtime_config_hash is None
            or runtime_hashes == [expected_runtime_config_hash] * len(runtime_hashes)
        )
    )
    score_totals = {
        key: sum(int(sample["scores"][key]) for sample in sample_summaries)
        for key in ("answer_pass", "evidence_pass", "corpus_admit")
        if complete
    }
    runtime_rows = [sample["metrics"] for sample in sample_summaries] if complete else []
    metrics = {
        "model_calls": sum(row["model_calls"] for row in runtime_rows),
        "input_tokens": sum(row["input_tokens"] for row in runtime_rows),
        "output_tokens": sum(row["output_tokens"] for row in runtime_rows),
        "total_tokens": sum(row["total_tokens"] for row in runtime_rows),
        "latency_ms": sum(row["latency_ms"] for row in runtime_rows),
    }
    return {
        **_cell_result_identity(cell),
        "runtime_config_hash": runtime_hashes[0] if complete else None,
        "operational_status": "COMPLETED" if complete else "APPARATUS_FAILURE",
        "score_totals": score_totals if complete else None,
        "metrics": metrics,
        "samples": sample_summaries,
        "log_location": str(getattr(log, "location", "")),
    }


def _heldout_cell_summary(
    cell: MatrixCell,
    sample_summaries: list[dict[str, Any]],
    expected_samples: int,
    *,
    expected_runtime_config_hash: str,
    error: str | None = None,
) -> dict[str, Any]:
    runtime_hashes = [sample.get("runtime_config_hash") for sample in sample_summaries]
    complete = (
        len(sample_summaries) == expected_samples
        and all(sample.get("operational_status") == "MODEL_OUTCOME" for sample in sample_summaries)
        and all(isinstance(sample.get("scores"), dict) for sample in sample_summaries)
        and all(_valid_runtime_metrics(sample.get("metrics")) for sample in sample_summaries)
        and runtime_hashes == [expected_runtime_config_hash] * expected_samples
    )
    score_totals = {
        component: sum(
            int(scores[component])
            for sample in sample_summaries
            if isinstance((scores := sample.get("scores")), dict)
            and isinstance(scores.get(component), int)
            and not isinstance(scores.get(component), bool)
        )
        for component in ("answer_pass", "evidence_pass", "corpus_admit")
    }
    runtime_rows = [
        metrics
        for sample in sample_summaries
        if _valid_runtime_metrics(metrics := sample.get("metrics"))
    ]
    metrics = {
        "model_calls": sum(row["model_calls"] for row in runtime_rows),
        "input_tokens": sum(row["input_tokens"] for row in runtime_rows),
        "output_tokens": sum(row["output_tokens"] for row in runtime_rows),
        "total_tokens": sum(row["total_tokens"] for row in runtime_rows),
        "latency_ms": sum(row["latency_ms"] for row in runtime_rows),
    }
    return {
        **_cell_result_identity(cell),
        "runtime_config_hash": expected_runtime_config_hash,
        "operational_status": "COMPLETED" if complete else "APPARATUS_FAILURE",
        "error": None if complete else (error or "heldout cell did not complete"),
        "score_totals": score_totals,
        "metrics": metrics,
        "samples": sample_summaries,
    }


def _failed_heldout_sample(candidate_id: str, error: str) -> dict[str, Any]:
    return {
        "candidate_id": candidate_id,
        "operational_status": "APPARATUS_FAILURE",
        "error": error,
        "scores": None,
        "score_metadata": None,
        "score_explanation": None,
        "runtime_status": None,
        "response": None,
        "metrics": None,
        "runtime_config_hash": None,
        "log_location": "",
    }


async def _execute_heldout_cell(
    *,
    cell: MatrixCell,
    rows: tuple[PairwiseAuditRow, ...],
    source: SourceSnapshot,
    run_root: Path,
    shared_scorer: Any,
    evaluator_model: Any,
    prepared_runtime: _PreparedRuntime | None,
    http_async_client: Any,
    claim_candidate: Callable[[str], dict[str, str]] | None = None,
) -> tuple[dict[str, Any], dict[str, list[str]]]:
    """Execute one frozen cohort sequentially and stop on the first apparatus failure."""

    selected = [str(row.candidate.candidate_id) for row in rows]
    ledger = {
        "selected": selected,
        "submitted": [],
        "completed": [],
        "scored": [],
        "still_sealed": list(selected),
    }
    if prepared_runtime is not None and prepared_runtime.failure is not None:
        return (
            _heldout_cell_summary(
                cell,
                [],
                len(rows),
                expected_runtime_config_hash="",
                error=prepared_runtime.failure,
            ),
            ledger,
        )
    try:
        if prepared_runtime is not None:
            runtime = prepared_runtime.value
        elif cell.provider == "local_openai_compatible":
            runtime = build_cell_runtime(cell, source, http_async_client=http_async_client)
        else:
            runtime = build_cell_runtime(cell, source)
        identity_error = _runtime_identity_error(cell, runtime)
        if identity_error is not None:
            raise ValueError(identity_error)
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        return (
            _heldout_cell_summary(
                cell,
                [],
                len(rows),
                expected_runtime_config_hash="",
                error=error,
            ),
            ledger,
        )

    sample_summaries: list[dict[str, Any]] = []
    failure: str | None = None
    for row in rows:
        candidate_id = str(row.candidate.candidate_id)
        log_dir = run_root / cell.cell_id / f"{row.candidate.position:04d}_{candidate_id[:12]}"

        def mark_submitted(submitted_id: str) -> None:
            if submitted_id != candidate_id:
                raise ValueError("heldout submission callback reported the wrong candidate")
            if submitted_id in ledger["submitted"]:
                raise ValueError("heldout candidate was submitted more than once")
            if claim_candidate is not None:
                claim_candidate(submitted_id)
            ledger["submitted"].append(submitted_id)

        try:
            logs = await inspect_eval_async(
                successor_inspect_task(
                    (row,),
                    runtime,
                    scientific_scorer=shared_scorer,
                    on_request_submitted=mark_submitted,
                ),
                model=evaluator_model,
                log_dir=str(log_dir),
                log_format="eval",
                log_realtime=False,
                max_samples=1,
                retry_on_error=0,
                time_limit=int(runtime.config.timeout_seconds),
            )
            single = _cell_summary(
                cell,
                logs,
                1,
                expected_runtime_config_hash=runtime.config.fingerprint,
            )
        except Exception as exc:
            failure = f"{type(exc).__name__}: {exc}"
            sample_summaries.append(_failed_heldout_sample(candidate_id, failure))
            break

        single_samples = single.get("samples")
        if not isinstance(single_samples, list) or len(single_samples) != 1:
            failure = str(single.get("error") or "expected one heldout sample result")
            sample_summaries.append(_failed_heldout_sample(candidate_id, failure))
            break
        sample = dict(single_samples[0])
        sample["log_location"] = str(getattr(logs[0], "location", "")) if logs else ""
        sample_summaries.append(sample)
        if sample.get("operational_status") == "MODEL_OUTCOME":
            ledger["completed"].append(candidate_id)
            if isinstance(sample.get("scores"), dict):
                ledger["scored"].append(candidate_id)
        if single.get("operational_status") != "COMPLETED":
            failure = str(single.get("error") or sample.get("error") or "apparatus failure")
            break

    ledger["still_sealed"] = selected[len(ledger["submitted"]) :]
    return (
        _heldout_cell_summary(
            cell,
            sample_summaries,
            len(rows),
            expected_runtime_config_hash=runtime.config.fingerprint,
            error=failure,
        ),
        ledger,
    )


def _trial_decision(
    cells: Sequence[dict[str, Any]],
    *,
    expected_tiers: Sequence[str] | None = None,
    expected_arms: Sequence[str] | None = None,
    expected_repetitions: int = 1,
    expected_candidate_ids: Sequence[str] | None = None,
    candidate_ledger: dict[str, list[str]] | None = None,
    rule: dict[str, Any] | None = None,
) -> dict[str, Any]:
    by_key = {(cell["arm"], cell["tier"]): cell for cell in cells}
    reasons = []
    advance = True
    observed_tiers = tuple(dict.fromkeys(str(cell["tier"]) for cell in cells))
    tiers = tuple(expected_tiers) if expected_tiers is not None else observed_tiers
    if not tiers:
        return {
            "verdict": "STOP_OR_REVISE",
            "reasons": ["no expected provider tiers were evaluated"],
        }
    omitted_tiers = tuple(tier for tier in tiers if tier not in observed_tiers)
    if omitted_tiers:
        advance = False
        reasons.extend(f"{tier}: tier omitted from results" for tier in omitted_tiers)
    rule = rule or {"mode": "strict_lift"}
    arms = tuple(expected_arms) if expected_arms is not None else REQUIRED_ARMS
    if rule.get("mode") == "heldout_plumbing_contract_v1":
        return heldout_plumbing_decision(
            cells,
            tiers=tiers,
            arms=arms,
            candidate_ids=tuple(expected_candidate_ids or ()),
            ledger=candidate_ledger or {},
            rule=rule,
        )
    if rule.get("mode") in {"stability_contract", "stability_contract_v2"}:
        candidate_ids = tuple(expected_candidate_ids or ())
        if not candidate_ids and rule.get("mode") == "stability_contract":
            return {
                "verdict": "STOP_OR_REVISE",
                "apparatus": "UNSTABLE",
                "model_consistency": "UNDETERMINED",
                "quality": "MISSES_EXACT_ANSWER_CONTRACT",
                "resources": "UNDETERMINED",
                "reasons": ["no frozen candidate IDs were provided"],
            }
        decision = (
            stability_decision_v2
            if rule.get("mode") == "stability_contract_v2"
            else stability_decision
        )
        return decision(
            cells,
            tiers=tiers,
            arms=arms,
            repetitions=expected_repetitions,
            candidate_ids=candidate_ids,
            rule=rule,
        )
    if rule.get("mode", "strict_lift") == "absolute_contract":
        required_passes = int(rule["required_passes_per_cell"])
        max_input_tokens = float(rule["max_input_tokens_per_cell"])
        max_latency_ms = float(rule["max_latency_ms_per_cell"])
        for tier in tiers:
            for arm in arms:
                cell = by_key.get((arm, tier))
                label = f"{arm}/{tier}"
                if not cell or cell["operational_status"] != "COMPLETED":
                    advance = False
                    reasons.append(f"{label}: incomplete apparatus path")
                    continue
                scores = cell.get("score_totals") or {}
                if any(
                    scores.get(component) != required_passes
                    for component in ("answer_pass", "evidence_pass", "corpus_admit")
                ):
                    advance = False
                    reasons.append(f"{label}: absolute scientific contract not met")
                input_tokens = cell.get("metrics", {}).get("input_tokens")
                if not valid_positive_metric(input_tokens):
                    advance = False
                    reasons.append(f"{label}: input token measurement unavailable")
                elif input_tokens > max_input_tokens:
                    advance = False
                    reasons.append(f"{label}: input token ceiling exceeded")
                latency_ms = cell.get("metrics", {}).get("latency_ms")
                if not valid_positive_metric(latency_ms):
                    advance = False
                    reasons.append(f"{label}: latency measurement unavailable")
                elif latency_ms > max_latency_ms:
                    advance = False
                    reasons.append(f"{label}: latency ceiling exceeded")
        return {
            "verdict": ("ADVANCE_TO_CROSS_MODEL_PORTABILITY" if advance else "STOP_OR_REVISE"),
            "reasons": reasons,
        }
    for tier in tiers:
        bare = by_key.get((RuntimeArm.BARE.value, tier))
        candidate = by_key.get((RuntimeArm.DEEP_LEGISLATIVE.value, tier))
        if (
            not bare
            or not candidate
            or any(cell["operational_status"] != "COMPLETED" for cell in (bare, candidate))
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


async def _execute_matrix_cells(
    *,
    cells: tuple[MatrixCell, ...],
    rows: tuple[PairwiseAuditRow, ...],
    source: SourceSnapshot,
    run_root: Path,
    shared_scorer: Any,
    evaluator_model: Any,
    prepared_runtimes: tuple[_PreparedRuntime, ...] | None,
) -> list[dict[str, Any]]:
    summaries = []
    async with httpx.AsyncClient(timeout=None, trust_env=False) as local_http_client:
        for index, cell in enumerate(cells):
            prepared = prepared_runtimes[index] if prepared_runtimes is not None else None
            if prepared is not None and prepared.failure is not None:
                summaries.append(_apparatus_failure_summary(cell, prepared.failure))
                continue
            try:
                if prepared is not None:
                    runtime = prepared.value
                elif cell.provider == "local_openai_compatible":
                    runtime = build_cell_runtime(
                        cell,
                        source,
                        http_async_client=local_http_client,
                    )
                else:
                    runtime = build_cell_runtime(cell, source)
                identity_error = _runtime_identity_error(cell, runtime)
                if identity_error is not None:
                    raise ValueError(identity_error)
                logs = await inspect_eval_async(
                    successor_inspect_task(rows, runtime, scientific_scorer=shared_scorer),
                    model=evaluator_model,
                    log_dir=str(run_root / cell.cell_id),
                    log_format="eval",
                    log_realtime=False,
                    max_samples=1,
                    retry_on_error=0,
                    time_limit=int(runtime.config.timeout_seconds * len(rows)),
                )
                summaries.append(
                    _cell_summary(
                        cell,
                        logs,
                        len(rows),
                        expected_runtime_config_hash=runtime.config.fingerprint,
                    )
                )
            except Exception as exc:
                summaries.append(_apparatus_failure_summary(cell, f"{type(exc).__name__}: {exc}"))
    return summaries


async def _execute_heldout_matrix(
    *,
    cell: MatrixCell,
    rows: tuple[PairwiseAuditRow, ...],
    source: SourceSnapshot,
    run_root: Path,
    shared_scorer: Any,
    evaluator_model: Any,
    prepared_runtime: _PreparedRuntime | None,
    claim_candidate: Callable[[str], dict[str, str]] | None = None,
) -> tuple[dict[str, Any], dict[str, list[str]]]:
    async with httpx.AsyncClient(timeout=None, trust_env=False) as local_http_client:
        return await _execute_heldout_cell(
            cell=cell,
            rows=rows,
            source=source,
            run_root=run_root,
            shared_scorer=shared_scorer,
            evaluator_model=evaluator_model,
            prepared_runtime=prepared_runtime,
            http_async_client=local_http_client,
            claim_candidate=claim_candidate,
        )


def _refusal_evidence_policy(tool_names: tuple[str, ...]) -> RefusalEvidencePolicy:
    return (
        RefusalEvidencePolicy.AUTHORITATIVE_PERSON_ID
        if tool_names == REFUSAL_SAFE_COMPARISON_TOOL_NAMES
        else RefusalEvidencePolicy.NONE
    )


def _runtime_identity_error(cell: MatrixCell, runtime: Any) -> str | None:
    config = getattr(runtime, "config", None)
    if not isinstance(config, RuntimeConfig):
        return "runtime factory returned an object without RuntimeConfig identity"
    expected = {
        "arm": cell.arm,
        "model": cell.model,
        "provider": cell.provider,
        "endpoint": cell.base_url,
        "model_digest": cell.model_digest,
        "tool_names": cell.tool_names,
        "decoding": cell.decoding,
        "refusal_evidence_policy": _refusal_evidence_policy(cell.tool_names),
        "max_model_calls": cell.max_model_calls,
    }
    mismatches = [name for name, value in expected.items() if getattr(config, name) != value]
    if mismatches:
        return f"runtime identity differs from matrix cell: {', '.join(mismatches)}"
    return None


def _prepare_custom_runtimes(
    cells: tuple[MatrixCell, ...],
    source: SourceSnapshot,
    runtime_factory: Callable[[MatrixCell, SourceSnapshot], Any],
) -> tuple[_PreparedRuntime, ...]:
    prepared = []
    for cell in cells:
        try:
            prepared.append(_PreparedRuntime(value=runtime_factory(cell, source)))
        except Exception as exc:
            prepared.append(_PreparedRuntime(failure=f"{type(exc).__name__}: {exc}"))
    return tuple(prepared)


def _initialize_run_artifacts(
    spec: dict[str, Any],
    run_root: Path,
) -> tuple[Path, str]:
    run_root.mkdir(parents=True, exist_ok=False)
    snapshot_path = run_root / "spec.snapshot.json"
    snapshot_bytes = (json.dumps(spec, indent=2, sort_keys=True) + "\n").encode("utf-8")
    snapshot_path.write_bytes(snapshot_bytes)
    return snapshot_path, hashlib.sha256(snapshot_bytes).hexdigest()


def _persist_audit_artifact(
    run_root: Path,
    filename: str,
    audit: dict[str, Any],
) -> dict[str, str]:
    audit_path = run_root / filename
    audit_bytes = (json.dumps(audit, indent=2, sort_keys=True) + "\n").encode("utf-8")
    audit_path.write_bytes(audit_bytes)
    return {
        "path": str(audit_path),
        "sha256": hashlib.sha256(audit_bytes).hexdigest(),
    }


def _persist_heldout_preflight_failure(
    *,
    run_root: Path,
    spec_path: Path,
    snapshot_path: Path,
    snapshot_sha256: str,
    candidate_ids: tuple[str, ...],
    repetitions: int,
    failure: Exception,
    gold_audit_artifact: dict[str, str] | None,
    exposure_audit_artifact: dict[str, str] | None,
) -> None:
    reason = f"preflight: {type(failure).__name__}: {failure}"
    report = {
        "schema_version": "successor-runtime-spike-result/v1",
        "spec": str(spec_path),
        "spec_snapshot": {"path": str(snapshot_path), "sha256": snapshot_sha256},
        **({"gold_audit": gold_audit_artifact} if gold_audit_artifact is not None else {}),
        **(
            {"exposure_audit": exposure_audit_artifact}
            if exposure_audit_artifact is not None
            else {}
        ),
        "sample_count_per_cell": len(candidate_ids),
        "repetitions": repetitions,
        "planned_trajectory_count": len(candidate_ids) * repetitions,
        "submitted_trajectory_count": 0,
        "captured_trajectory_count": 0,
        "trajectory_count": 0,
        "cell_count": 0,
        "cells": [],
        "candidate_ledger": {
            "selected": list(candidate_ids),
            "submitted": [],
            "completed": [],
            "scored": [],
            "still_sealed": list(candidate_ids),
        },
        "decision": {
            "schema_version": "heldout-plumbing-gate/v1",
            "verdict": "PLUMBING_FAIL",
            "harness_plumbing_verdict": "INVALID",
            "model_quality_verdict": "UNDETERMINED",
            "answer_quality": "UNDETERMINED",
            "evidence_quality": "UNDETERMINED",
            "admission_quality": "UNDETERMINED",
            "resources": "UNDETERMINED",
            "reasons": [reason],
        },
    }
    (run_root / "result.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def execute_live_matrix(
    spec_path: Path = DEFAULT_SPEC,
    *,
    runtime_factory: Callable[[MatrixCell, SourceSnapshot], Any] | None = None,
    display: str = "plain",
) -> dict[str, Any]:
    """Execute every preregistered cell and repetition; failures never authorize retries."""

    spec = load_spike_spec(spec_path)
    decision_mode = str(spec["decision_rule"]["mode"])
    heldout_mode = decision_mode == "heldout_plumbing_contract_v1"
    candidate_ids = tuple(str(sample["candidate_id"]) for sample in spec["samples"])
    if heldout_mode and spec["schema_version"] != "successor-runtime-spike/v2":
        raise ValueError(
            "live heldout execution requires successor-runtime-spike/v2 exposure enforcement"
        )
    run_root = (REPO_ROOT / str(spec["run_root"])).resolve()
    if REPO_ROOT not in run_root.parents:
        raise ValueError("successor spike run_root escapes repository")
    snapshot_path: Path | None = None
    snapshot_sha256: str | None = None
    if heldout_mode:
        snapshot_path, snapshot_sha256 = _initialize_run_artifacts(spec, run_root)

    gold_audit: dict[str, Any] | None = None
    gold_audit_artifact = None
    exposure_audit_artifact = None
    try:
        if heldout_mode:
            exposure_audit = audit_exposure_cohort(
                spec.get("exposure_ledger"),
                candidate_ids,
                repo_root=REPO_ROOT,
                require_current_head=True,
            )
            exposure_audit_artifact = _persist_audit_artifact(
                run_root,
                "exposure_audit.json",
                exposure_audit,
            )
            if not exposure_audit["valid"]:
                raise RuntimeError(
                    "exposure ledger preflight failed before model work; exposed candidates: 0"
                )
        protected_families = registered_exposure_families(candidate_ids, repo_root=REPO_ROOT)
        if protected_families:
            exposure_reference = spec.get("exposure_ledger")
            protected_family = (
                exposure_reference.get("family_id")
                if isinstance(exposure_reference, Mapping)
                else None
            )
            if not heldout_mode or protected_families != (protected_family,):
                raise ValueError(
                    "registered heldout candidates require their v2 exposure family contract"
                )
        audit = load_pairwise_audit(candidate_ids)
        if not audit.source.provenance_valid:
            raise RuntimeError("live successor matrix source audit has invalid provenance")
        rows = _selected_rows(spec, audit)
        gold_audit = build_heldout_gold_audit(audit, rows) if heldout_mode else None
        if gold_audit is not None:
            gold_audit_artifact = _persist_audit_artifact(
                run_root,
                "gold_audit.json",
                gold_audit,
            )
            if not gold_audit["valid"]:
                raise RuntimeError(
                    "heldout gold audit failed before model work; exposed candidates: 0"
                )
        source = audit.source
        _require_credentials(spec)
        _preflight_models(spec)
    except Exception as exc:
        if heldout_mode:
            assert snapshot_path is not None and snapshot_sha256 is not None
            _persist_heldout_preflight_failure(
                run_root=run_root,
                spec_path=spec_path,
                snapshot_path=snapshot_path,
                snapshot_sha256=snapshot_sha256,
                candidate_ids=candidate_ids,
                repetitions=int(spec.get("repetitions", 1)),
                failure=exc,
                gold_audit_artifact=gold_audit_artifact,
                exposure_audit_artifact=exposure_audit_artifact,
            )
        raise

    if not heldout_mode:
        snapshot_path, snapshot_sha256 = _initialize_run_artifacts(spec, run_root)
    assert snapshot_path is not None and snapshot_sha256 is not None

    shared_scorer = scientific_components(rows)
    evaluator_model = deterministic_pairwise_model(rows)
    cells = matrix_cells(spec)
    prepared_runtimes = (
        _prepare_custom_runtimes(cells, source, runtime_factory)
        if runtime_factory is not None
        else None
    )
    init_eval_display(display, False, None, 1, evaluator_model)
    candidate_ledger = None
    exposure_claims: list[dict[str, str]] = []

    def claim_candidate(candidate_id: str) -> dict[str, str]:
        artifact = claim_exposure_candidate(
            spec["exposure_ledger"],
            candidate_id,
            spec_snapshot={
                "path": snapshot_path.relative_to(REPO_ROOT).as_posix(),
                "sha256": snapshot_sha256,
            },
            run_id=str(spec["run_root"]),
            repo_root=REPO_ROOT,
        )
        exposure_claims.append(artifact)
        return artifact

    with _inspect_run_environment(run_root):
        if heldout_mode:
            if len(cells) != 1:
                raise RuntimeError("heldout plumbing contract must resolve to exactly one cell")
            heldout_summary, candidate_ledger = run_coroutine(
                _execute_heldout_matrix(
                    cell=cells[0],
                    rows=rows,
                    source=source,
                    run_root=run_root,
                    shared_scorer=shared_scorer,
                    evaluator_model=evaluator_model,
                    prepared_runtime=(
                        prepared_runtimes[0] if prepared_runtimes is not None else None
                    ),
                    claim_candidate=claim_candidate,
                )
            )
            summaries = [heldout_summary]
        else:
            summaries = run_coroutine(
                _execute_matrix_cells(
                    cells=cells,
                    rows=rows,
                    source=source,
                    run_root=run_root,
                    shared_scorer=shared_scorer,
                    evaluator_model=evaluator_model,
                    prepared_runtimes=prepared_runtimes,
                )
            )

    planned_trajectory_count = len(rows) * len(cells)
    captured_trajectory_count = sum(
        len(cell.get("samples", ())) for cell in summaries if isinstance(cell.get("samples"), list)
    )
    submitted_trajectory_count = (
        len(candidate_ledger["submitted"])
        if candidate_ledger is not None
        else planned_trajectory_count
    )
    report = {
        "schema_version": "successor-runtime-spike-result/v1",
        "spec": str(spec_path),
        "spec_snapshot": {
            "path": str(snapshot_path),
            "sha256": snapshot_sha256,
        },
        **({"gold_audit": gold_audit_artifact} if gold_audit_artifact is not None else {}),
        **(
            {"exposure_audit": exposure_audit_artifact}
            if exposure_audit_artifact is not None
            else {}
        ),
        "sample_count_per_cell": len(rows),
        "repetitions": int(spec.get("repetitions", 1)),
        "planned_trajectory_count": planned_trajectory_count,
        "submitted_trajectory_count": submitted_trajectory_count,
        "captured_trajectory_count": captured_trajectory_count,
        "trajectory_count": (
            captured_trajectory_count if heldout_mode else planned_trajectory_count
        ),
        "cell_count": len(summaries),
        "cells": summaries,
        **({"candidate_ledger": candidate_ledger} if candidate_ledger is not None else {}),
        **({"exposure_claims": exposure_claims} if heldout_mode else {}),
        "decision": _trial_decision(
            summaries,
            expected_tiers=tuple(str(model["tier"]) for model in spec["models"]),
            expected_arms=tuple(str(arm) for arm in spec["arms"]),
            expected_repetitions=int(spec.get("repetitions", 1)),
            expected_candidate_ids=candidate_ids,
            candidate_ledger=candidate_ledger,
            rule=spec["decision_rule"],
        ),
    }
    (run_root / "result.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return report


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", type=Path, default=DEFAULT_PILOT_SPEC)
    parser.add_argument(
        "--execute-live-matrix",
        action="store_true",
        help="Required acknowledgement for the preregistered live model calls.",
    )
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    if not args.execute_live_matrix:
        raise SystemExit("NOT_EXECUTED: pass --execute-live-matrix after starting the backend")
    print(json.dumps(execute_live_matrix(args.spec), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "MatrixCell",
    "COMPARISON_TOOL_NAMES",
    "REFUSAL_SAFE_COMPARISON_SYSTEM_PROMPT",
    "REFUSAL_SAFE_COMPARISON_TOOL_NAMES",
    "DEFAULT_COMPARISON_PILOT_SPEC",
    "DEFAULT_HELDOUT_PLUMBING_SPEC",
    "DEFAULT_PILOT_SPEC",
    "DEFAULT_REFUSAL_MICROTEST_SPEC",
    "DEFAULT_STABILITY_PILOT_SPEC",
    "DEFAULT_STABILITY_V2_SPEC",
    "load_spike_spec",
    "matrix_cells",
    "build_cell_runtime",
    "execute_live_matrix",
    "snapshot_tool_executor",
    "successor_inspect_task",
    "trace_to_inspect_messages",
]
