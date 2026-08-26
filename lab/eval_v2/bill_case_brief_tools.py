"""Three cutoff-safe, case-bound evidence tools for the case-brief family."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from lab.eval_v2.bill_case_brief import (
    EvidenceRecord,
    EvidenceType,
    ObservationCompleteness,
    ObservationEnvelope,
    canonical_json_bytes,
)
from src.research_runtime.tools import (
    build_langchain_tools_from_definitions,
    effective_tool_registry,
)

ACTIONS_TOOL = "get_historical_bill_actions"
SPONSORSHIP_TOOL = "get_historical_bill_sponsorship"
VOTES_TOOL = "get_historical_bill_roll_calls"
CASE_BRIEF_TOOL_NAMES = (ACTIONS_TOOL, SPONSORSHIP_TOOL, VOTES_TOOL)


def _definition(name: str, description: str) -> dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "input_schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "bill_id": {"type": "string", "minLength": 1},
                "cutoff": {"type": "string", "format": "date"},
            },
            "required": ["bill_id", "cutoff"],
        },
    }


CASE_BRIEF_TOOL_DEFINITIONS = (
    _definition(
        ACTIONS_TOOL,
        "Return dated historical actions and status evidence for the bound bill through cutoff.",
    ),
    _definition(
        SPONSORSHIP_TOOL,
        "Return dated sponsor, cosponsor, withdrawal, and re-sponsorship evidence through cutoff.",
    ),
    _definition(
        VOTES_TOOL,
        "Return bill-linked roll calls and official tallies for the bound bill through cutoff.",
    ),
)


_TOOL_TYPES = {
    ACTIONS_TOOL: frozenset({EvidenceType.ACTION}),
    SPONSORSHIP_TOOL: frozenset(
        {
            EvidenceType.PRIMARY_SPONSOR,
            EvidenceType.COSPONSOR_ADD,
            EvidenceType.COSPONSOR_WITHDRAW,
            EvidenceType.COSPONSOR_RESPONSOR,
        }
    ),
    VOTES_TOOL: frozenset({EvidenceType.VOTE}),
}


@dataclass(frozen=True, slots=True)
class CaseToolContext:
    case_id: str
    bill_id: str
    cutoff: date
    source_digest: str
    records: tuple[EvidenceRecord, ...]

    def __post_init__(self) -> None:
        if not self.case_id or not self.bill_id:
            raise ValueError("case tool context requires case and bill identity")
        if len(self.source_digest) != 64:
            raise ValueError("case tool context requires a source SHA-256")
        for record in self.records:
            if record.bill_id != self.bill_id:
                raise ValueError("case tool context contains a sibling bill record")
            if record.effective_date > self.cutoff:
                raise ValueError("case tool context contains a post-cutoff record")


def _observation_id(
    context: CaseToolContext,
    tool_name: str,
    completeness: ObservationCompleteness,
    records: Sequence[EvidenceRecord],
    error_code: str | None,
) -> str:
    payload = {
        "domain": "legislative-research-tool:case-brief-observation/v1",
        "case_id": context.case_id,
        "bill_id": context.bill_id,
        "cutoff": context.cutoff.isoformat(),
        "source_digest": context.source_digest,
        "tool_name": tool_name,
        "completeness": completeness.value,
        "record_ids": [record.record_id for record in records],
        "error_code": error_code,
    }
    return "bcb_obs_" + hashlib.sha256(canonical_json_bytes(payload)).hexdigest()[:32]


def execute_case_tool(
    context: CaseToolContext,
    tool_name: str,
    arguments: Mapping[str, Any],
) -> ObservationEnvelope:
    """Execute one case tool; wrong scope is a normal data-free model misuse result."""

    if tool_name not in _TOOL_TYPES:
        raise ValueError(f"unregistered case-brief tool: {tool_name}")
    supplied_bill = arguments.get("bill_id")
    supplied_cutoff = arguments.get("cutoff")
    if supplied_bill != context.bill_id or supplied_cutoff != context.cutoff.isoformat():
        completeness = ObservationCompleteness.SCOPED_ERROR
        error_code = "scope_mismatch"
        records: tuple[EvidenceRecord, ...] = ()
    else:
        records = tuple(
            sorted(
                (
                    record
                    for record in context.records
                    if record.record_type in _TOOL_TYPES[tool_name]
                ),
                key=lambda record: (
                    record.effective_date,
                    record.action_order if record.action_order is not None else -1,
                    record.record_id,
                ),
            )
        )
        completeness = (
            ObservationCompleteness.COMPLETE if records else ObservationCompleteness.COMPLETE_EMPTY
        )
        error_code = None
    return ObservationEnvelope(
        observation_id=_observation_id(
            context,
            tool_name,
            completeness,
            records,
            error_code,
        ),
        tool_name=tool_name,
        case_id=context.case_id,
        bill_id=context.bill_id,
        cutoff=context.cutoff,
        source_digest=context.source_digest,
        completeness=completeness,
        records=tuple(record.to_dict() for record in records),
        error_code=error_code,
    )


def _build_case_tools_and_registry(
    context: CaseToolContext,
) -> tuple[tuple[Any, ...], dict[str, Any]]:
    async def executor(name: str, arguments: dict[str, Any]) -> str:
        observation = execute_case_tool(context, name, arguments)
        return observation.model_dump_json()

    tools = build_langchain_tools_from_definitions(CASE_BRIEF_TOOL_DEFINITIONS, executor)
    registry = effective_tool_registry(tools)
    if tuple(tool["name"] for tool in registry["tools"]) != CASE_BRIEF_TOOL_NAMES:
        raise ValueError("effective case-brief registry differs from the frozen three tools")
    return tools, registry


def build_case_tools(context: CaseToolContext) -> tuple[Any, ...]:
    tools, _ = _build_case_tools_and_registry(context)
    return tools


def validate_raw_tool_results(
    context: CaseToolContext,
    raw_results: Iterable[str | Mapping[str, Any]],
) -> tuple[ObservationEnvelope, ...]:
    """Validate every raw result before response parsing or scientific scoring."""

    allowed = {record.record_id: record.to_dict() for record in context.records}
    observations: list[ObservationEnvelope] = []
    canonical_by_observation_id: dict[str, bytes] = {}
    for raw in raw_results:
        value = json.loads(raw) if isinstance(raw, str) else dict(raw)
        observation = ObservationEnvelope.model_validate(value)
        if (
            observation.case_id != context.case_id
            or observation.bill_id != context.bill_id
            or observation.cutoff != context.cutoff
            or observation.source_digest != context.source_digest
        ):
            raise ValueError("raw tool result escaped the frozen case scope")
        if observation.tool_name not in _TOOL_TYPES:
            raise ValueError("raw tool result names an unregistered case tool")
        for record in observation.records:
            record_id = str(record["record_id"])
            if allowed.get(record_id) != record:
                raise ValueError(f"raw tool result contains an unregistered record: {record_id}")
        parsed_records = tuple(EvidenceRecord.from_dict(record) for record in observation.records)
        if any(
            record.record_type not in _TOOL_TYPES[observation.tool_name]
            for record in parsed_records
        ):
            raise ValueError("raw tool result contains a record from another tool family")
        expected_observation_id = _observation_id(
            context,
            observation.tool_name,
            observation.completeness,
            parsed_records,
            observation.error_code,
        )
        if observation.observation_id != expected_observation_id:
            raise ValueError("raw tool result has a noncanonical observation ID")
        canonical = canonical_json_bytes(observation.model_dump(mode="json"))
        previous = canonical_by_observation_id.get(observation.observation_id)
        if previous is not None and previous != canonical:
            raise ValueError("raw tool trace reuses an observation ID with different content")
        canonical_by_observation_id[observation.observation_id] = canonical
        observations.append(observation)
    return tuple(observations)


def case_tool_registry_attestation(context: CaseToolContext) -> dict[str, Any]:
    _, registry = _build_case_tools_and_registry(context)
    return registry
