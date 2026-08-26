"""Black-box, same-tool procedural oracle for the Phase-1 pairwise2 envelope.

The privilege boundary is deliberately serialized.  The algorithm receives canonical JSON bytes
containing only the rendered prompt, the exact public schemas, and frozen budgets.  Gold and item
metadata are not accepted, and gold comparison belongs to the caller after the trace is sealed.
"""

from __future__ import annotations

import asyncio
import copy
import json
import re
from dataclasses import dataclass
from typing import Any, Protocol

from lab.graders import REFUSAL
from lab.qualification.canonical import canonical_json_bytes, sha256_bytes, sha256_digest

_INPUT_KEYS = frozenset({"prompt", "tool_schemas", "budget"})
_BUDGET_KEYS = frozenset(
    {
        "max_tool_calls",
        "max_turns",
        "max_observation_bytes",
        "max_total_observation_bytes",
        "max_submission_bytes",
        "context_window_tokens",
        "usable_context_tokens",
        "timeout_s",
        "max_budget_microusd",
    }
)
_TOOL_NAMES = ("find_people", "get_member_vote_positions", "submit_answer")
_TEMPLATE_ID = "lift.pairwise2_118house"
_ELIGIBLE_OPTIONS = frozenset({"yea", "nay"})
_KNOWN_OPTIONS = frozenset({"yea", "nay", "present", "not_voting"})
_PROMPT_RE = re.compile(
    r"^Across the roll-call votes on bills and resolutions in the "
    r"(?P<congress>[0-9]+)(?:st|nd|rd|th) (?P<chamber>House) of Representatives "
    r"\(any question type\), on how many did both (?P<people>.+) vote yea or nay "
    r"\(shared_events\), and on how many of those did they vote the same way "
    r"\(agreements\)\?$"
)
_DISPLAY_TITLE = r"(?:Rep|Del|Rescom)\."
_DISPLAY_PAIR_RE = re.compile(
    rf"^(?P<a>{_DISPLAY_TITLE} .+?\[[^\]]+\]) and "
    rf"(?P<b>{_DISPLAY_TITLE} .+?\[[^\]]+\])$"
)
_DISPLAY_ENTITY_RE = re.compile(rf"^{_DISPLAY_TITLE} .+")


class OracleInputError(ValueError):
    """The serialized public-only oracle boundary is invalid or privileged."""


class PublicExecutor(Protocol):
    """The only runtime capability visible to the oracle."""

    persisted_answer: Any

    async def execute(self, tool_name: str, arguments: dict[str, Any]) -> object: ...


@dataclass(frozen=True)
class OracleRun:
    outcome: str
    answer: Any
    refusal_reason: str | None
    failure_code: str | None
    trace: dict[str, Any]
    trace_bytes: bytes
    trace_digest: str

    def recompute_bytes(self) -> bytes:
        return canonical_json_bytes(self.trace)

    def recompute_digest(self) -> str:
        return sha256_bytes(self.recompute_bytes())


class _OracleRunError(RuntimeError):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code
        self.detail = detail


def _strict_object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError(f"duplicate JSON key {key!r}")
        value[key] = item
    return value


def _load_json_object(payload: str, *, label: str) -> dict[str, Any]:
    try:
        value = json.loads(payload, object_pairs_hook=_strict_object_pairs)
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ValueError(f"{label} is not strict JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object")
    return value


def _production_schemas() -> list[dict[str, Any]]:
    from lab.solvers import research_tool_for, submit_tool_for

    return [
        copy.deepcopy(research_tool_for("find_people")),
        copy.deepcopy(research_tool_for("get_member_vote_positions")),
        copy.deepcopy(submit_tool_for(_TEMPLATE_ID)),
    ]


def _validate_budget(value: object) -> dict[str, int]:
    if not isinstance(value, dict) or set(value) != _BUDGET_KEYS:
        raise OracleInputError(f"budget keys must be exactly {sorted(_BUDGET_KEYS)!r}")
    budget: dict[str, int] = {}
    for key in sorted(_BUDGET_KEYS):
        item = value[key]
        if isinstance(item, bool) or not isinstance(item, int) or item <= 0:
            raise OracleInputError(f"budget {key!r} must be a positive integer")
        budget[key] = item
    if budget["usable_context_tokens"] > budget["context_window_tokens"]:
        raise OracleInputError("usable_context_tokens cannot exceed context_window_tokens")
    return budget


def _validate_input_value(value: object) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != _INPUT_KEYS:
        raise OracleInputError(
            "oracle input keys must be exactly prompt, tool_schemas, and budget; privileged "
            "params/gold/IDs/labels/metadata are prohibited"
        )
    prompt = value["prompt"]
    if not isinstance(prompt, str) or not prompt:
        raise OracleInputError("prompt must be the non-empty rendered prompt string")
    schemas = value["tool_schemas"]
    if schemas != _production_schemas():
        raise OracleInputError("tool_schemas do not equal the exact production public schemas")
    return {
        "prompt": prompt,
        "tool_schemas": copy.deepcopy(schemas),
        "budget": _validate_budget(value["budget"]),
    }


def build_oracle_input(prompt: str, tool_schemas: list[dict], budget: dict[str, int]) -> bytes:
    """Seal the only accepted oracle inputs into canonical bytes."""
    return canonical_json_bytes(
        _validate_input_value({"prompt": prompt, "tool_schemas": tool_schemas, "budget": budget})
    )


def _parse_serialized_input(payload: bytes) -> dict[str, Any]:
    if not isinstance(payload, bytes):
        raise OracleInputError("oracle boundary accepts bytes only")
    try:
        text = payload.decode("utf-8", errors="strict")
        raw = _load_json_object(text, label="oracle input")
    except (UnicodeDecodeError, ValueError) as exc:
        raise OracleInputError(str(exc)) from exc
    value = _validate_input_value(raw)
    if canonical_json_bytes(value) != payload:
        raise OracleInputError("oracle input must use canonical JSON bytes")
    return value


def _parse_prompt(prompt: str) -> tuple[str, str, str, str]:
    match = _PROMPT_RE.fullmatch(prompt)
    if match is None:
        raise OracleInputError("rendered prompt is not the public pairwise2 prompt contract")
    people = match.group("people")
    pair = _DISPLAY_PAIR_RE.fullmatch(people)
    if pair is not None:
        display_a, display_b = pair.group("a"), pair.group("b")
    else:
        parts = people.rsplit(" and ", 1)
        if len(parts) != 2 or not all(_DISPLAY_ENTITY_RE.fullmatch(part) for part in parts):
            raise OracleInputError("pairwise2 prompt does not contain two displayed entities")
        display_a, display_b = parts
    return (
        _name_query(display_a),
        _name_query(display_b),
        match.group("congress"),
        match.group("chamber").lower(),
    )


def _name_query(display: str) -> str:
    without_title = re.sub(rf"^{_DISPLAY_TITLE} ", "", display)
    query = re.sub(r"\s*\[[^\]]+\]\s*$", "", without_title).strip()
    if not query or not any(character.isalpha() for character in query):
        raise OracleInputError("displayed entity has no public name query")
    return query


def _decode_executor_output(value: object) -> tuple[str, dict[str, Any]]:
    if isinstance(value, bytes):
        try:
            text = value.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise _OracleRunError("malformed_encoding", str(exc)) from exc
    elif isinstance(value, str):
        text = value
    else:
        raise _OracleRunError("malformed_observation", "public executor returned non-text output")
    try:
        parsed = _load_json_object(text, label="tool observation")
    except ValueError as exc:
        raise _OracleRunError("malformed_observation", str(exc)) from exc
    return text, parsed


def _decode_resolution(observation: dict[str, Any]) -> tuple[str | None, int]:
    if "error" in observation:
        raise _OracleRunError("tool_error", str(observation["error"]))
    people, count = observation.get("people"), observation.get("count")
    if not isinstance(people, list) or isinstance(count, bool) or not isinstance(count, int):
        raise _OracleRunError("malformed_observation", "find_people shape is invalid")
    if count != len(people):
        raise _OracleRunError("incomplete_evidence", "find_people count does not match people")
    for person in people:
        if (
            not isinstance(person, dict)
            or not isinstance(person.get("person_id"), str)
            or not person["person_id"]
            or not isinstance(person.get("name"), str)
        ):
            raise _OracleRunError("malformed_observation", "find_people person row is invalid")
    return (people[0]["person_id"] if count == 1 else None), count


def _decode_positions(
    observation: dict[str, Any], *, person_id: str, congress: str, chamber: str
) -> tuple[dict[str, str], dict[str, Any]]:
    if "error" in observation:
        raise _OracleRunError("tool_error", str(observation["error"]))
    if any(
        key in observation and observation[key] not in (False, None, "")
        for key in ("truncated", "has_more", "next_cursor", "next_page")
    ):
        raise _OracleRunError("truncated_observation", "bulk position response is not exhausted")
    if (
        observation.get("person_id") != person_id
        or observation.get("congress") != congress
        or observation.get("chamber") != chamber
    ):
        raise _OracleRunError("malformed_observation", "position response query identity mismatch")
    count, legend, rows = (
        observation.get("count"),
        observation.get("legend"),
        observation.get("rows"),
    )
    if (
        isinstance(count, bool)
        or not isinstance(count, int)
        or count < 0
        or not isinstance(legend, dict)
        or not isinstance(rows, list)
    ):
        raise _OracleRunError("malformed_observation", "position response shape is invalid")
    if count != len(rows):
        raise _OracleRunError("incomplete_evidence", "declared position count does not match rows")
    if count == 0:
        raise _OracleRunError("incomplete_evidence", "resolved member has no position rows")
    prefix, options, columns = (
        legend.get("id_prefix"),
        legend.get("options"),
        legend.get("columns"),
    )
    if (
        not isinstance(prefix, str)
        or not isinstance(options, list)
        or not options
        or columns != ["vote_event_id_suffix", "option_idx"]
        or any(not isinstance(option, str) or option not in _KNOWN_OPTIONS for option in options)
        or len(set(options)) != len(options)
    ):
        raise _OracleRunError("malformed_observation", "position legend is invalid")
    decoded: dict[str, str] = {}
    for row in rows:
        if (
            not isinstance(row, list)
            or len(row) != 2
            or not isinstance(row[0], str)
            or isinstance(row[1], bool)
            or not isinstance(row[1], int)
            or not 0 <= row[1] < len(options)
        ):
            raise _OracleRunError("malformed_observation", "position row is invalid")
        event_id = prefix + row[0]
        if not event_id or event_id in decoded:
            raise _OracleRunError(
                "incomplete_evidence", "position event IDs are empty or duplicate"
            )
        decoded[event_id] = options[row[1]]
    completeness = {
        "person_id": person_id,
        "declared_count": count,
        "decoded_count": len(decoded),
        "unique_event_ids": True,
        "structural_single_response_complete": True,
        "query_identity_matches": True,
    }
    return decoded, completeness


def _compute_pairwise(a: dict[str, str], b: dict[str, str]) -> dict[str, int]:
    shared_ids = sorted(
        event_id
        for event_id in a.keys() & b.keys()
        if a[event_id] in _ELIGIBLE_OPTIONS and b[event_id] in _ELIGIBLE_OPTIONS
    )
    return {
        "agreements": sum(a[event_id] == b[event_id] for event_id in shared_ids),
        "shared_events": len(shared_ids),
    }


def _finish(
    trace: dict[str, Any],
    *,
    outcome: str,
    answer: Any = None,
    refusal_reason: str | None = None,
    failure_code: str | None = None,
    failure_detail: str | None = None,
) -> OracleRun:
    trace["outcome"] = {
        "kind": outcome,
        "refusal_reason": refusal_reason,
        "failure_code": failure_code,
        "failure_detail": failure_detail,
    }
    payload = canonical_json_bytes(trace)
    return OracleRun(
        outcome=outcome,
        answer=copy.deepcopy(answer),
        refusal_reason=refusal_reason,
        failure_code=failure_code,
        trace=copy.deepcopy(trace),
        trace_bytes=payload,
        trace_digest=sha256_bytes(payload),
    )


async def run_pairwise_oracle(payload: bytes, executor: PublicExecutor) -> OracleRun:
    """Run the deterministic pairwise2 procedure and seal its trace before any gold comparison."""
    public_input = _parse_serialized_input(payload)
    name_a, name_b, congress, chamber = _parse_prompt(public_input["prompt"])
    budget = public_input["budget"]
    deadline = asyncio.get_running_loop().time() + budget["timeout_s"]
    public_input_bytes = len(payload)
    trace: dict[str, Any] = {
        "schema_version": "qualification-oracle-trace-v1",
        "public_input": copy.deepcopy(public_input),
        "dependency_closure": {
            "oracle_symbol": "lab.qualification.oracle:run_pairwise_oracle",
            "schema_digest": sha256_digest(public_input["tool_schemas"]),
            "executor_interface": "public execute(tool_name, arguments) plus submit persistence",
        },
        "calls": [],
        "completeness": [],
        "calculation": None,
        "submission": None,
        "budget_usage": {
            "context_upper_bound_bytes": public_input_bytes,
            "observation_bytes": 0,
            "provider_cost_microusd": 0,
            "public_input_bytes": public_input_bytes,
            "submission_bytes": 0,
            "tool_calls": 0,
            "turns": 0,
        },
    }

    async def call(tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        usage = trace["budget_usage"]
        if usage["tool_calls"] >= budget["max_tool_calls"]:
            raise _OracleRunError("tool_budget_exhausted", "tool call budget exhausted")
        if usage["turns"] >= budget["max_turns"]:
            raise _OracleRunError("turn_budget_exhausted", "turn budget exhausted")
        usage["tool_calls"] += 1
        usage["turns"] += 1
        record: dict[str, Any] = {
            "index": len(trace["calls"]),
            "tool": tool_name,
            "arguments": copy.deepcopy(arguments),
        }
        trace["calls"].append(record)
        remaining_s = deadline - asyncio.get_running_loop().time()
        if remaining_s <= 0:
            raise _OracleRunError("timeout_exhausted", "total oracle timeout exhausted")
        try:
            raw = await asyncio.wait_for(
                executor.execute(tool_name, copy.deepcopy(arguments)),
                timeout=remaining_s,
            )
        except TimeoutError as exc:
            record["executor_exception"] = "TimeoutError"
            raise _OracleRunError("timeout_exhausted", "total oracle timeout exhausted") from exc
        except Exception as exc:
            record["executor_exception"] = type(exc).__name__
            raise _OracleRunError(
                "tool_error", f"public executor raised {type(exc).__name__}"
            ) from exc
        if isinstance(raw, bytes):
            raw_bytes = raw
            record["observation_bytes_hex"] = raw.hex()
        elif isinstance(raw, str):
            raw_bytes = raw.encode("utf-8")
            record["observation_raw_text"] = raw
        else:
            record["observation_type"] = type(raw).__name__
            raise _OracleRunError(
                "malformed_observation", "public executor returned non-text output"
            )
        size = len(raw_bytes)
        record["observation_bytes"] = size
        record["observation_digest"] = sha256_bytes(raw_bytes)
        usage["observation_bytes"] += size
        usage["context_upper_bound_bytes"] += size
        if size > budget["max_observation_bytes"]:
            raise _OracleRunError(
                "observation_budget_exhausted", "one observation exceeds its byte budget"
            )
        if usage["observation_bytes"] > budget["max_total_observation_bytes"]:
            raise _OracleRunError(
                "observation_budget_exhausted", "total observations exceed their byte budget"
            )
        if usage["context_upper_bound_bytes"] > budget["usable_context_tokens"]:
            raise _OracleRunError(
                "context_budget_exhausted",
                "conservative UTF-8 byte upper bound exceeds usable context tokens",
            )
        text, observation = _decode_executor_output(raw)
        record["observation"] = observation
        record["observation_raw_text"] = text
        return observation

    async def submit(arguments: dict[str, Any], expected_persistence: Any) -> None:
        submission_size = len(canonical_json_bytes(arguments))
        if submission_size > budget["max_submission_bytes"]:
            raise _OracleRunError(
                "submission_budget_exhausted", "submission exceeds its payload budget"
            )
        usage = trace["budget_usage"]
        usage["submission_bytes"] += submission_size
        usage["context_upper_bound_bytes"] += submission_size
        if usage["context_upper_bound_bytes"] > budget["usable_context_tokens"]:
            raise _OracleRunError(
                "context_budget_exhausted",
                "submission makes the conservative context bound infeasible",
            )
        acknowledgement = await call("submit_answer", arguments)
        trace["submission"] = {
            "arguments": copy.deepcopy(arguments),
            "payload_bytes": submission_size,
            "acknowledgement": copy.deepcopy(acknowledgement),
        }
        if acknowledgement.get("status") != "recorded":
            raise _OracleRunError("submission_not_acknowledged", "submission was not recorded")
        try:
            persisted = copy.deepcopy(executor.persisted_answer)
        except Exception as exc:
            raise _OracleRunError(
                "ack_persistence_mismatch", "accepted submission exposes no persistence result"
            ) from exc
        trace["submission"]["persistence"] = persisted
        if persisted != expected_persistence:
            raise _OracleRunError(
                "ack_persistence_mismatch",
                "accepted submission persistence differs from independently computed answer",
            )

    try:
        if trace["budget_usage"]["context_upper_bound_bytes"] > budget["usable_context_tokens"]:
            raise _OracleRunError(
                "context_budget_exhausted", "public input exceeds the usable context budget"
            )
        if trace["budget_usage"]["provider_cost_microusd"] > budget["max_budget_microusd"]:
            raise _OracleRunError("cost_budget_exhausted", "provider cost budget exhausted")
        resolutions = []
        for name in (name_a, name_b):
            observation = await call(
                "find_people", {"name": name, "congress": congress, "chamber": chamber}
            )
            resolutions.append(_decode_resolution(observation))
        if any(count != 1 for _, count in resolutions):
            reason = (
                "person_ambiguous"
                if any(count > 1 for _, count in resolutions)
                else "person_not_found"
            )
            await submit({"refused": True}, REFUSAL)
            return _finish(trace, outcome="refused", answer=REFUSAL, refusal_reason=reason)

        records = []
        for person_id, _ in resolutions:
            assert person_id is not None
            observation = await call(
                "get_member_vote_positions",
                {"person_id": person_id, "congress": congress, "chamber": chamber},
            )
            record, completeness = _decode_positions(
                observation, person_id=person_id, congress=congress, chamber=chamber
            )
            records.append(record)
            trace["completeness"].append(completeness)
        answer = _compute_pairwise(records[0], records[1])
        trace["calculation"] = {
            "agreements": answer["agreements"],
            "eligible_options": sorted(_ELIGIBLE_OPTIONS),
            "shared_events": answer["shared_events"],
        }
        await submit(answer, answer)
        return _finish(trace, outcome="answered", answer=answer)
    except _OracleRunError as exc:
        return _finish(
            trace,
            outcome="failed",
            failure_code=exc.code,
            failure_detail=exc.detail,
        )


class LabPublicExecutor:
    """Adapter over the real product dispatcher and corrected dict-valued submission seam."""

    def __init__(self, *, db: Any, harness: Any):
        self._db = db
        self._harness = harness
        self.persisted_answer: Any = None

    async def execute(self, tool_name: str, arguments: dict[str, Any]) -> object:
        from lab.solvers import (
            _map_submit_args,
            assert_submit_persistence,
            lab_execute_tool,
            validate_submit_args,
        )

        if tool_name == "submit_answer":
            rejection = validate_submit_args(_TEMPLATE_ID, "fields", arguments)
            if rejection is not None:
                return json.dumps({"status": "rejected", "error": rejection})
        acknowledgement = await lab_execute_tool(
            tool_name, copy.deepcopy(arguments), self._db, self._harness
        )
        if tool_name == "submit_answer":
            persisted = _map_submit_args(
                copy.deepcopy(arguments), grader="fields", template_id=_TEMPLATE_ID
            )
            assert_submit_persistence(
                [
                    {
                        "tool": "submit_answer",
                        "arguments": copy.deepcopy(arguments),
                        "result": acknowledgement,
                    }
                ],
                persisted,
                instance_id="qualification-oracle",
                grader="fields",
                template_id=_TEMPLATE_ID,
            )
            self.persisted_answer = persisted
        return acknowledgement


__all__ = [
    "LabPublicExecutor",
    "OracleInputError",
    "OracleRun",
    "PublicExecutor",
    "build_oracle_input",
    "run_pairwise_oracle",
]
