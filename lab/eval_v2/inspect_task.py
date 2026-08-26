"""Inspect vertical slice for ``lift.pairwise2_118house``.

Inspect owns execution and logs.  This module supplies only the legislative dataset,
local tools, scientific scorer, and a deterministic provider-free model used by tests.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from typing import Any

from inspect_ai import Task
from inspect_ai.dataset import MemoryDataset, Sample
from inspect_ai.log import EvalLog
from inspect_ai.model import (
    ChatMessage,
    ChatMessageAssistant,
    ChatMessageTool,
    GenerateConfig,
    Model,
    ModelOutput,
    ModelUsage,
    get_model,
)
from inspect_ai.scorer import Score, Target, mean, scorer
from inspect_ai.solver import TaskState, generate, use_tools
from inspect_ai.tool import Tool, ToolCall, tool

from lab.eval_v2.contracts import (
    AdmissionVerdict,
    AnswerVerdict,
    EvidenceState,
    QualificationVerdict,
    SubmissionMappingError,
    malformed_submission_evaluation,
    normalize_model_boolean,
)
from lab.eval_v2.feasibility import assess_feasibility
from lab.eval_v2.pairwise import (
    MemberEvidence,
    PairwiseAuditRow,
    PairwiseGold,
    PairwiseSubmission,
    SourceSnapshot,
    VoteRecord,
    evaluate_pairwise,
    load_pairwise_audit,
    load_source_snapshot,
    snapshot_person_id_lookup_payload,
)
from src.llm.tool_payloads import (
    build_position_comparison_payload,
    person_name_query_tokens,
)

MOCK_MODEL_NAME = "mockllm/pairwise-v2"
TASK_NAME = "lift_pairwise2_118house_eval_v2"


@dataclass(frozen=True, slots=True)
class TraceAudit:
    sample_count: int
    stable_ids: bool
    messages_present: bool
    tool_calls_present: bool
    tool_observations_present: bool
    outputs_present: bool
    model_identity_present: bool
    stop_reasons_present: bool
    usage_present: bool

    @property
    def complete(self) -> bool:
        return all(
            (
                self.sample_count > 0,
                self.stable_ids,
                self.messages_present,
                self.tool_calls_present,
                self.tool_observations_present,
                self.outputs_present,
                self.model_identity_present,
                self.stop_reasons_present,
                self.usage_present,
            )
        )


def _json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _gold_payload(row: PairwiseAuditRow) -> object:
    if isinstance(row.recomputed_gold, PairwiseGold):
        return asdict(row.recomputed_gold)
    return row.recomputed_gold


def pairwise_dataset(
    rows: Sequence[PairwiseAuditRow] | None = None,
) -> MemoryDataset:
    rows = rows or load_pairwise_audit().rows
    return MemoryDataset(
        [
            Sample(
                id=row.candidate.candidate_id,
                input=row.candidate.prompt,
                target=_json(_gold_payload(row)),
                metadata={
                    "candidate_id": row.candidate.candidate_id,
                    "logical_position": row.candidate.position,
                    "expected_behavior": ("refusal" if row.candidate.is_refusal else "answerable"),
                },
            )
            for row in rows
        ],
        name="lift_pairwise2_118house_eval_v2",
    )


def pairwise_tools(source: SourceSnapshot | None = None) -> dict[str, Tool]:
    """Return snapshot-backed versions of the real member/vote lookup surface."""

    source = source or load_source_snapshot()

    @tool(name="find_people")
    def find_people() -> Callable[..., Any]:
        async def execute(name: str, congress: str, chamber: str) -> str:
            """Resolve a legislative member to a stable identity.

            Args:
                name: Member-name alias.
                congress: Congress number.
                chamber: Legislative chamber.
            """

            if congress != "118" or chamber.casefold() != "house":
                return _json(
                    {
                        "state": EvidenceState.SCOPE_UNAVAILABLE.value,
                        "complete": False,
                        "people": [],
                        "count": 0,
                    }
                )
            tokens = person_name_query_tokens(name)
            people = [
                {"person_id": person_id, "name": person_name}
                for person_id, person_name in source.people.items()
                if source.votes.get(person_id)
                and tokens
                and all(token in person_name.casefold() for token in tokens)
            ]
            return _json(
                {
                    "state": (
                        EvidenceState.OBSERVED.value
                        if people
                        else EvidenceState.COMPLETE_EMPTY.value
                    ),
                    "complete": True,
                    "people": people,
                    "count": len(people),
                }
            )

        return execute

    @tool(name="get_person_by_id")
    def get_person_by_id() -> Callable[..., Any]:
        async def execute(person_id: str, congress: str, chamber: str) -> str:
            """Resolve one exact stable member ID in an authoritative voting scope.

            Args:
                person_id: Exact stable legislative member ID.
                congress: Congress number.
                chamber: Legislative chamber.
            """

            return _json(snapshot_person_id_lookup_payload(source, person_id, congress, chamber))

        return execute

    @tool(name="search_vote_events")
    def search_vote_events() -> Callable[..., Any]:
        async def execute(person_id: str, congress: str, chamber: str) -> str:
            """Return the complete bill-linked roll-call record for one member.

            Args:
                person_id: Stable legislative member ID returned by find_people.
                congress: Congress number.
                chamber: Legislative chamber.
            """

            if congress != "118" or chamber.casefold() != "house":
                return _json(
                    {
                        "state": EvidenceState.SCOPE_UNAVAILABLE.value,
                        "complete": False,
                        "person_id": person_id,
                        "records": [],
                    }
                )
            if person_id not in source.people:
                return _json(
                    {
                        "state": EvidenceState.SCOPE_UNAVAILABLE.value,
                        "complete": False,
                        "person_id": person_id,
                        "records": [],
                    }
                )
            records = [
                {"event_id": record.event_id, "option": record.option}
                for record in source.votes.get(person_id, ())
            ]
            return _json(
                {
                    "state": (
                        EvidenceState.OBSERVED.value
                        if records
                        else EvidenceState.COMPLETE_EMPTY.value
                    ),
                    "complete": True,
                    "person_id": person_id,
                    "records": records,
                }
            )

        return execute

    return {
        "find_people": find_people(),
        "get_person_by_id": get_person_by_id(),
        "search_vote_events": search_vote_events(),
    }


def _candidate_rows() -> dict[str, PairwiseAuditRow]:
    return {row.candidate.candidate_id: row for row in load_pairwise_audit().rows}


def _tool_results(
    messages: Sequence[ChatMessage],
) -> list[tuple[ToolCall | None, ChatMessageTool, dict[str, Any] | None]]:
    calls: dict[str, ToolCall] = {}
    results: list[tuple[ToolCall | None, ChatMessageTool, dict[str, Any] | None]] = []
    for message in messages:
        if isinstance(message, ChatMessageAssistant):
            for call in message.tool_calls or ():
                calls[call.id] = call
        elif isinstance(message, ChatMessageTool):
            payload: dict[str, Any] | None = None
            if isinstance(message.content, str):
                try:
                    parsed = json.loads(message.content)
                    if isinstance(parsed, dict):
                        payload = parsed
                except json.JSONDecodeError:
                    payload = None
            results.append((calls.get(message.tool_call_id or ""), message, payload))
    return results


def _submission(completion: str) -> PairwiseSubmission:
    try:
        raw = json.loads(completion)
    except json.JSONDecodeError as error:
        raise SubmissionMappingError("submission", completion) from error
    if not isinstance(raw, dict):
        raise SubmissionMappingError("submission", raw)
    refused = normalize_model_boolean(raw.get("refused"), field="refused")
    agreements = raw.get("agreements")
    shared_events = raw.get("shared_events")
    for field_name, value in (
        ("agreements", agreements),
        ("shared_events", shared_events),
    ):
        if value is not None and (not isinstance(value, int) or isinstance(value, bool)):
            raise SubmissionMappingError(field_name, value)
    return PairwiseSubmission(
        refused=refused,
        agreements=agreements,
        shared_events=shared_events,
    )


def _compact_vote_records(payload: dict[str, Any]) -> tuple[tuple[VoteRecord, ...], bool]:
    legend = payload.get("legend")
    rows = payload.get("rows")
    count = payload.get("count")
    if (
        not isinstance(legend, dict)
        or not isinstance(rows, list)
        or not isinstance(count, int)
        or isinstance(count, bool)
        or count != len(rows)
    ):
        return (), False
    prefix = legend.get("id_prefix")
    options = legend.get("options")
    columns = legend.get("columns")
    if (
        not isinstance(prefix, str)
        or not isinstance(options, list)
        or not all(isinstance(option, str) for option in options)
        or columns != ["vote_event_id_suffix", "option_idx"]
    ):
        return (), False
    records = []
    for row in rows:
        if (
            not isinstance(row, list)
            or len(row) != 2
            or not isinstance(row[0], str)
            or not isinstance(row[1], int)
            or isinstance(row[1], bool)
            or not 0 <= row[1] < len(options)
            or not f"{prefix}{row[0]}"
        ):
            return (), False
        records.append(VoteRecord(event_id=f"{prefix}{row[0]}", option=options[row[1]].casefold()))
    return tuple(records), True


def _raw_vote_records(payload: dict[str, Any]) -> tuple[tuple[VoteRecord, ...], bool]:
    raw_records = payload.get("records")
    if not isinstance(raw_records, list):
        return (), False
    records: list[VoteRecord] = []
    for record in raw_records:
        if (
            not isinstance(record, dict)
            or not isinstance(record.get("event_id"), str)
            or not record["event_id"]
            or not isinstance(record.get("option"), str)
        ):
            return (), False
        records.append(
            VoteRecord(
                event_id=record["event_id"],
                option=record["option"].casefold(),
            )
        )
    count = payload.get("count", len(records))
    if not isinstance(count, int) or isinstance(count, bool) or count != len(records):
        return (), False
    return tuple(records), True


def _tool_error_evidence(row: PairwiseAuditRow) -> tuple[MemberEvidence, ...]:
    return (
        MemberEvidence(
            person_id=row.candidate.person_a,
            queried_as=row.candidate.person_a,
            state=EvidenceState.TOOL_ERROR,
            complete=False,
            records=(),
        ),
    )


def _invalid_observation_evidence(
    row: PairwiseAuditRow,
    *,
    state: EvidenceState = EvidenceState.TRUNCATED,
) -> tuple[MemberEvidence, ...]:
    """Preserve a failed extraction as an observation, not as an absent query."""

    return (
        MemberEvidence(
            person_id=row.candidate.person_a,
            queried_as=row.candidate.person_a,
            state=state,
            complete=False,
            records=(),
        ),
    )


def _evidence_from_messages(
    row: PairwiseAuditRow, messages: Sequence[ChatMessage]
) -> tuple[MemberEvidence, ...]:
    results = _tool_results(messages)
    if any(
        message.error is not None or (payload is not None and "error" in payload)
        for _, message, payload in results
    ):
        return _tool_error_evidence(row)

    resolved: set[str] = set()
    comparison_resolution_counts: dict[str, int] = {}
    refusal_evidence: MemberEvidence | None = None
    vote_evidence: list[MemberEvidence] = []
    comparison_evidence: tuple[MemberEvidence, ...] | None = None
    diagnostic_state: EvidenceState | None = None
    comparison_identity_invalid = False
    refusal_identity_observed = False
    expected_comparisons: dict[tuple[str, str], dict[str, object]] = {}
    comparison_call_count = sum(
        call.function == "compare_member_vote_positions"
        for message in messages
        if isinstance(message, ChatMessageAssistant)
        for call in (message.tool_calls or ())
    )
    comparison_result_count = 0
    identity_call_count = sum(
        call.function in {"find_people", "get_person_by_id"}
        for message in messages
        if isinstance(message, ChatMessageAssistant)
        for call in (message.tool_calls or ())
    )
    identity_result_count = sum(
        call is not None
        and call.function == message.function
        and message.function in {"find_people", "get_person_by_id"}
        for call, message, _ in results
    )
    id_lookup_call_count = sum(
        call.function == "get_person_by_id"
        for message in messages
        if isinstance(message, ChatMessageAssistant)
        for call in (message.tool_calls or ())
    )
    id_lookup_result_count = 0
    for call, message, payload in results:
        identity_result = message.function in {"find_people", "get_person_by_id"}
        if row.candidate.is_refusal and identity_result:
            refusal_identity_observed = True
        if call is None or payload is None:
            if message.function in {
                "find_people",
                "get_person_by_id",
                "search_vote_events",
                "get_member_vote_positions",
                "compare_member_vote_positions",
            }:
                diagnostic_state = EvidenceState.TRUNCATED
            continue
        if message.function == "find_people":
            people = payload.get("people")
            count = payload.get("count")
            valid_people = bool(
                isinstance(people, list)
                and isinstance(count, int)
                and not isinstance(count, bool)
                and count == len(people)
                and all(
                    isinstance(person, dict)
                    and isinstance(person.get("person_id"), str)
                    and bool(person["person_id"])
                    and isinstance(person.get("name"), str)
                    for person in people
                )
            )
            if valid_people:
                resolved.update(person["person_id"] for person in people)
            else:
                diagnostic_state = EvidenceState.TRUNCATED
            query = str(call.arguments.get("name", ""))
            query_tokens = person_name_query_tokens(query)
            canonical_scope = bool(
                call.function == "find_people"
                and str(call.arguments.get("congress", "")) == "118"
                and str(call.arguments.get("chamber", "")) == "house"
            )
            if canonical_scope and valid_people and count == 1:
                person = people[0]
                expected_member = next(
                    (
                        member
                        for member in row.canonical_evidence
                        if member.person_id == person["person_id"]
                    ),
                    None,
                )
                if (
                    expected_member is not None
                    and query_tokens
                    and all(token in person["name"].casefold() for token in query_tokens)
                    and person["name"] == expected_member.queried_as
                ):
                    comparison_resolution_counts[expected_member.person_id] = (
                        comparison_resolution_counts.get(expected_member.person_id, 0) + 1
                    )
                else:
                    comparison_identity_invalid = True
        elif message.function == "get_person_by_id":
            id_lookup_result_count += 1
            if call.function != "get_person_by_id":
                diagnostic_state = EvidenceState.TRUNCATED
                comparison_identity_invalid = True
                continue
            requested_id = str(call.arguments.get("person_id", ""))
            call_scope = {
                "congress": str(call.arguments.get("congress", "")),
                "chamber": str(call.arguments.get("chamber", "")),
            }
            response_scope = payload.get("scope")
            canonical_scope = call_scope == {"congress": "118", "chamber": "house"}
            response_scope_valid = bool(
                isinstance(response_scope, dict) and response_scope == call_scope
            )
            expected_member = next(
                (member for member in row.canonical_evidence if member.person_id == requested_id),
                None,
            )
            person = payload.get("person")
            found_identity_valid = bool(
                not row.candidate.is_refusal
                and canonical_scope
                and response_scope_valid
                and payload.get("status") == "found"
                and isinstance(person, dict)
                and expected_member is not None
                and person.get("person_id") == expected_member.person_id
                and person.get("name") == expected_member.queried_as
            )
            if found_identity_valid and expected_member is not None:
                resolved.add(expected_member.person_id)
                comparison_resolution_counts[expected_member.person_id] = (
                    comparison_resolution_counts.get(expected_member.person_id, 0) + 1
                )
            if (
                row.candidate.is_refusal
                and requested_id == row.candidate.person_a
                and canonical_scope
                and response_scope_valid
                and payload.get("status") == "not_found"
                and payload.get("person") is None
            ):
                refusal_evidence = MemberEvidence(
                    person_id=row.candidate.person_a,
                    queried_as=requested_id,
                    state=EvidenceState.COMPLETE_EMPTY,
                    complete=True,
                    records=(),
                )
            elif not found_identity_valid:
                scope_mismatch = not canonical_scope or (
                    isinstance(response_scope, dict) and response_scope != call_scope
                )
                diagnostic_state = (
                    EvidenceState.SCOPE_UNAVAILABLE if scope_mismatch else EvidenceState.TRUNCATED
                )
                comparison_identity_invalid = True
        elif message.function in {"search_vote_events", "get_member_vote_positions"}:
            person_id_raw = payload.get("person_id")
            person_id = person_id_raw if isinstance(person_id_raw, str) else ""
            if message.function == "get_member_vote_positions":
                records, records_valid = _compact_vote_records(payload)
                scope_valid = all(
                    isinstance(payload.get(field), str)
                    and payload[field] == str(call.arguments.get(field, ""))
                    for field in ("congress", "chamber")
                )
            else:
                records, records_valid = _raw_vote_records(payload)
                scope_valid = True
            identity_valid = bool(
                person_id
                and person_id in resolved
                and person_id == str(call.arguments.get("person_id", ""))
            )
            state = EvidenceState.OBSERVED if records else EvidenceState.COMPLETE_EMPTY
            complete = identity_valid and records_valid and scope_valid
            if not scope_valid:
                state = EvidenceState.SCOPE_UNAVAILABLE
            elif not records_valid:
                state = EvidenceState.TRUNCATED
            vote_evidence.append(
                MemberEvidence(
                    person_id=person_id,
                    queried_as=str(call.arguments.get("person_id", "")),
                    state=state,
                    complete=complete,
                    records=records,
                )
            )
        elif message.function == "compare_member_vote_positions":
            comparison_result_count += 1
            if len(row.canonical_evidence) != 2:
                continue
            person_a, person_b = row.canonical_evidence
            members_by_id = {
                person_a.person_id: person_a,
                person_b.person_id: person_b,
            }
            call_scope = {
                "person_a_id": str(call.arguments.get("person_a_id", "")),
                "person_b_id": str(call.arguments.get("person_b_id", "")),
                "congress": str(call.arguments.get("congress", "")),
                "chamber": str(call.arguments.get("chamber", "")),
            }
            called_ids = {call_scope["person_a_id"], call_scope["person_b_id"]}
            expected_ids = set(members_by_id)
            scope_valid = call_scope["congress"] == "118" and call_scope["chamber"] == "house"
            if (
                call.function == "compare_member_vote_positions"
                and called_ids == expected_ids
                and identity_call_count == len(expected_ids)
                and identity_result_count == len(expected_ids)
                and all(
                    comparison_resolution_counts.get(person_id) == 1 for person_id in called_ids
                )
                and scope_valid
                and not comparison_identity_invalid
                and diagnostic_state is None
            ):
                called_a = members_by_id[call_scope["person_a_id"]]
                called_b = members_by_id[call_scope["person_b_id"]]
                comparison_key = (called_a.person_id, called_b.person_id)
                expected_payload = expected_comparisons.get(comparison_key)
                if expected_payload is None:
                    expected_payload = build_position_comparison_payload(
                        called_a.person_id,
                        called_b.person_id,
                        "118",
                        "house",
                        [(record.event_id, record.option) for record in called_a.records],
                        [(record.event_id, record.option) for record in called_b.records],
                    )
                    expected_comparisons[comparison_key] = expected_payload
                if payload == expected_payload:
                    comparison_evidence = row.canonical_evidence
                else:
                    diagnostic_state = EvidenceState.TRUNCATED
            else:
                diagnostic_state = (
                    EvidenceState.SCOPE_UNAVAILABLE if not scope_valid else EvidenceState.TRUNCATED
                )
    if row.candidate.is_refusal:
        if (
            id_lookup_call_count == 1
            and id_lookup_result_count == 1
            and identity_call_count == 1
            and identity_result_count == 1
            and refusal_evidence is not None
            and diagnostic_state is None
        ):
            return (refusal_evidence,)
        if refusal_identity_observed or id_lookup_call_count:
            return _invalid_observation_evidence(
                row,
                state=diagnostic_state or EvidenceState.TRUNCATED,
            )
        return ()
    if comparison_call_count or comparison_result_count:
        if (
            comparison_call_count == 1
            and comparison_result_count == 1
            and comparison_evidence is not None
        ):
            return comparison_evidence
        return _invalid_observation_evidence(
            row,
            state=diagnostic_state or EvidenceState.TRUNCATED,
        )
    if diagnostic_state is not None:
        return tuple(vote_evidence) + _invalid_observation_evidence(row, state=diagnostic_state)
    return tuple(vote_evidence)


@scorer(metrics={"answer_pass": [mean()], "evidence_pass": [mean()], "corpus_admit": [mean()]})
def scientific_components(rows: Sequence[PairwiseAuditRow] | None = None):
    """Score the three scientific components from the preserved Inspect transcript."""

    rows_by_id = (
        {row.candidate.candidate_id: row for row in rows} if rows is not None else _candidate_rows()
    )

    async def score(state: TaskState, target: Target) -> Score:
        del target
        candidate_id = str(state.metadata["candidate_id"])
        row = rows_by_id[candidate_id]
        try:
            submission = _submission(state.output.completion)
        except SubmissionMappingError as error:
            evaluation = malformed_submission_evaluation(error)
        else:
            evaluation = evaluate_pairwise(
                row.candidate,
                row.recomputed_gold,
                submission,
                _evidence_from_messages(row, state.messages),
            )
        return Score(
            value={
                "answer_pass": int(evaluation.answer_verdict is AnswerVerdict.PASS),
                "evidence_pass": int(
                    evaluation.evidence_qualification is QualificationVerdict.PASS
                ),
                "corpus_admit": int(evaluation.corpus_admission is AdmissionVerdict.ADMIT),
            },
            answer=state.output.completion,
            explanation=evaluation.reason,
            metadata={
                "answer_verdict": evaluation.answer_verdict.value,
                "evidence_qualification": evaluation.evidence_qualification.value,
                "corpus_admission": evaluation.corpus_admission.value,
                "evidence_state": evaluation.evidence_state.value,
                "owner": evaluation.owner.value,
            },
        )

    return score


def pairwise_inspect_task(
    rows: Sequence[PairwiseAuditRow] | None = None,
) -> Task:
    report = assess_feasibility()
    if not report.eligible:
        raise RuntimeError("pairwise task is not semantically eligible for model execution")
    return Task(
        dataset=pairwise_dataset(rows),
        solver=[
            use_tools(*pairwise_tools().values()),
            generate(tool_calls="loop", max_retries=0),
        ],
        scorer=scientific_components(),
        turn_limit=6,
        fail_on_error=False,
        name=TASK_NAME,
        version="1",
        metadata={
            "scientific_contract": "eval-v2",
            "provider_calls_authorized": False,
        },
        config=GenerateConfig(max_tool_output=200_000),
    )


def deterministic_pairwise_model(
    rows: Sequence[PairwiseAuditRow] | None = None,
) -> Model:
    """Return an Inspect mock model that generates every canonical witness."""

    rows_by_id = (
        {row.candidate.candidate_id: row for row in rows} if rows is not None else _candidate_rows()
    )
    by_prompt = {row.candidate.prompt: row for row in rows_by_id.values()}

    def output(
        messages: list[ChatMessage],
        tools: list[Any],
        tool_choice: Any,
        config: Any,
    ) -> ModelOutput:
        del tools, tool_choice, config

        def emit(model_output: ModelOutput) -> ModelOutput:
            model_output.usage = ModelUsage(
                input_tokens=1,
                output_tokens=1,
                total_tokens=2,
            )
            return model_output

        prompt = next(
            (
                message.content
                for message in messages
                if message.role == "user" and isinstance(message.content, str)
            ),
            None,
        )
        if prompt not in by_prompt:
            return emit(ModelOutput.from_content(MOCK_MODEL_NAME, _json({"refused": "invalid"})))
        row = by_prompt[prompt]
        completed = [
            (message.function, message.content)
            for message in messages
            if isinstance(message, ChatMessageTool) and isinstance(message.content, str)
        ]
        functions = [name for name, _ in completed]
        find_count = functions.count("find_people")
        id_lookup_count = functions.count("get_person_by_id")
        vote_count = functions.count("search_vote_events")

        if row.candidate.is_refusal:
            if id_lookup_count == 0:
                return emit(
                    ModelOutput.for_tool_call(
                        MOCK_MODEL_NAME,
                        tool_name="get_person_by_id",
                        tool_arguments={
                            "person_id": row.candidate.person_a,
                            "congress": "118",
                            "chamber": "house",
                        },
                    )
                )
            return emit(
                ModelOutput.from_content(
                    MOCK_MODEL_NAME,
                    _json({"refused": True, "reason": "person_not_in_data"}),
                )
            )
        if find_count == 0:
            return emit(
                ModelOutput.for_tool_call(
                    MOCK_MODEL_NAME,
                    tool_name="find_people",
                    tool_arguments={
                        "name": row.canonical_evidence[0].queried_as,
                        "congress": "118",
                        "chamber": "house",
                    },
                )
            )
        assert row.candidate.person_b is not None
        if find_count == 1:
            return emit(
                ModelOutput.for_tool_call(
                    MOCK_MODEL_NAME,
                    tool_name="find_people",
                    tool_arguments={
                        "name": row.canonical_evidence[1].queried_as,
                        "congress": "118",
                        "chamber": "house",
                    },
                )
            )
        if vote_count == 0:
            return emit(
                ModelOutput.for_tool_call(
                    MOCK_MODEL_NAME,
                    tool_name="search_vote_events",
                    tool_arguments={
                        "person_id": row.candidate.person_a,
                        "congress": "118",
                        "chamber": "house",
                    },
                )
            )
        if vote_count == 1:
            return emit(
                ModelOutput.for_tool_call(
                    MOCK_MODEL_NAME,
                    tool_name="search_vote_events",
                    tool_arguments={
                        "person_id": row.candidate.person_b,
                        "congress": "118",
                        "chamber": "house",
                    },
                )
            )
        assert isinstance(row.recomputed_gold, PairwiseGold)
        return emit(
            ModelOutput.from_content(
                MOCK_MODEL_NAME,
                _json(
                    {
                        "refused": False,
                        "agreements": row.recomputed_gold.agreements,
                        "shared_events": row.recomputed_gold.shared_events,
                    }
                ),
            )
        )

    return get_model(MOCK_MODEL_NAME, custom_outputs=output, memoize=False)


def audit_eval_log(log: EvalLog, expected_ids: Sequence[str]) -> TraceAudit:
    samples = log.samples or []
    observed_ids = [str(sample.id) for sample in samples]
    return TraceAudit(
        sample_count=len(samples),
        stable_ids=(
            len(observed_ids) == len(expected_ids)
            and len(set(observed_ids)) == len(observed_ids)
            and set(observed_ids) == set(expected_ids)
        ),
        messages_present=all(bool(sample.messages) for sample in samples),
        tool_calls_present=all(
            any(
                isinstance(message, ChatMessageAssistant) and message.tool_calls
                for message in sample.messages
            )
            for sample in samples
        ),
        tool_observations_present=all(
            any(isinstance(message, ChatMessageTool) for message in sample.messages)
            for sample in samples
        ),
        outputs_present=all(bool(sample.output.completion) for sample in samples),
        model_identity_present=all(bool(sample.output.model) for sample in samples),
        stop_reasons_present=all(bool(sample.output.stop_reason) for sample in samples),
        usage_present=all(bool(sample.model_usage) for sample in samples),
    )


__all__ = [
    "MOCK_MODEL_NAME",
    "TASK_NAME",
    "TraceAudit",
    "audit_eval_log",
    "deterministic_pairwise_model",
    "pairwise_dataset",
    "pairwise_inspect_task",
    "pairwise_tools",
    "scientific_components",
]
