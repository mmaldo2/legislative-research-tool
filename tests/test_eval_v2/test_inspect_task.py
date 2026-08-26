from __future__ import annotations

import json
import os
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pytest
from inspect_ai import eval
from inspect_ai.log import read_eval_log
from inspect_ai.model import ChatMessage, ChatMessageAssistant, ChatMessageTool
from inspect_ai.tool import ToolCall

from lab.eval_v2.contracts import AdmissionVerdict, EvidenceState, QualificationVerdict
from lab.eval_v2.inspect_task import (
    _evidence_from_messages,
    audit_eval_log,
    deterministic_pairwise_model,
    pairwise_inspect_task,
    pairwise_tools,
)
from lab.eval_v2.pairwise import (
    PairwiseAuditRow,
    canonical_submission,
    evaluate_pairwise,
    load_pairwise_audit,
)
from src.llm.tool_payloads import build_position_comparison_payload, encode_position_records


def _score_values(sample) -> dict[str, int]:
    score = sample.scores["scientific_components"]
    return dict(score.value)


def test_scientific_evidence_accepts_canonical_compact_product_vote_tool() -> None:
    audit = load_pairwise_audit()
    row = audit.rows[0]
    person_id = row.candidate.person_a
    messages = [
        ChatMessageAssistant(
            content="",
            tool_calls=[
                ToolCall(
                    id="find-1",
                    function="find_people",
                    arguments={
                        "name": audit.source.people[person_id],
                        "congress": "118",
                        "chamber": "house",
                    },
                )
            ],
        ),
        ChatMessageTool(
            content=json.dumps(
                {
                    "people": [{"person_id": person_id, "name": "Member"}],
                    "count": 1,
                }
            ),
            tool_call_id="find-1",
            function="find_people",
        ),
        ChatMessageAssistant(
            content="",
            tool_calls=[
                ToolCall(
                    id="votes-1",
                    function="get_member_vote_positions",
                    arguments={
                        "person_id": person_id,
                        "congress": "118",
                        "chamber": "house",
                    },
                )
            ],
        ),
        ChatMessageTool(
            content=json.dumps(
                {
                    "person_id": person_id,
                    "congress": "118",
                    "chamber": "house",
                    "count": 2,
                    "legend": {
                        "id_prefix": "ev-",
                        "options": ["yea", "nay"],
                        "columns": ["vote_event_id_suffix", "option_idx"],
                    },
                    "rows": [["1", 0], ["2", 1]],
                }
            ),
            tool_call_id="votes-1",
            function="get_member_vote_positions",
        ),
    ]

    evidence = _evidence_from_messages(row, messages)

    assert evidence[0].complete is True
    assert [(record.event_id, record.option) for record in evidence[0].records] == [
        ("ev-1", "yea"),
        ("ev-2", "nay"),
    ]


def test_scientific_evidence_accepts_authoritative_id_not_found_refusal() -> None:
    row = load_pairwise_audit().rows[-1]
    messages = [
        ChatMessageAssistant(
            content="",
            tool_calls=[
                ToolCall(
                    id="get-1",
                    function="get_person_by_id",
                    arguments={
                        "person_id": row.candidate.person_a,
                        "congress": "118",
                        "chamber": "house",
                    },
                )
            ],
        ),
        ChatMessageTool(
            content=json.dumps(
                {
                    "status": "not_found",
                    "person": None,
                    "scope": {"congress": "118", "chamber": "house"},
                }
            ),
            tool_call_id="get-1",
            function="get_person_by_id",
        ),
    ]

    evidence = _evidence_from_messages(row, messages)
    evaluation = evaluate_pairwise(
        row.candidate,
        row.recomputed_gold,
        canonical_submission(row),
        evidence,
    )

    assert evidence[0].complete is True
    assert evidence[0].state.value == "complete_empty"
    assert evaluation.corpus_admission is AdmissionVerdict.ADMIT


def test_empty_name_lookup_cannot_prove_id_absence() -> None:
    row = load_pairwise_audit().rows[-1]
    messages = [
        ChatMessageAssistant(
            content="",
            tool_calls=[
                ToolCall(
                    id="find-1",
                    function="find_people",
                    arguments={
                        "name": row.candidate.person_a,
                        "congress": "118",
                        "chamber": "house",
                    },
                )
            ],
        ),
        ChatMessageTool(
            content=json.dumps({"people": [], "count": 0}),
            tool_call_id="find-1",
            function="find_people",
        ),
    ]

    evidence = _evidence_from_messages(row, messages)
    evaluation = evaluate_pairwise(
        row.candidate,
        row.recomputed_gold,
        canonical_submission(row),
        evidence,
    )

    assert evidence[0].state is EvidenceState.TRUNCATED
    assert evaluation.evidence_state is EvidenceState.TRUNCATED
    assert evaluation.reason == "evidence_observation_invalid"
    assert evaluation.corpus_admission is AdmissionVerdict.REJECT


@pytest.mark.parametrize("malformation", ["found", "wrong_id", "missing_scope"])
def test_non_authoritative_id_lookup_cannot_prove_absence(malformation: str) -> None:
    row = load_pairwise_audit().rows[-1]
    payload: dict[str, object] = {
        "status": "not_found",
        "person": None,
        "scope": {"congress": "118", "chamber": "house"},
    }
    requested_id = row.candidate.person_a
    if malformation == "found":
        payload["status"] = "found"
        payload["person"] = {"person_id": requested_id, "name": "Existing Member"}
    elif malformation == "wrong_id":
        requested_id = "NX-DIFFERENT"
    else:
        payload.pop("scope")
    messages = [
        ChatMessageAssistant(
            content="",
            tool_calls=[
                ToolCall(
                    id="get-1",
                    function="get_person_by_id",
                    arguments={
                        "person_id": requested_id,
                        "congress": "118",
                        "chamber": "house",
                    },
                )
            ],
        ),
        ChatMessageTool(
            content=json.dumps(payload),
            tool_call_id="get-1",
            function="get_person_by_id",
        ),
    ]

    evidence = _evidence_from_messages(row, messages)
    evaluation = evaluate_pairwise(
        row.candidate,
        row.recomputed_gold,
        canonical_submission(row),
        evidence,
    )

    expected_state = EvidenceState.TRUNCATED
    assert evidence[0].state is expected_state
    assert evaluation.reason == "evidence_observation_invalid"
    assert evaluation.corpus_admission is AdmissionVerdict.REJECT


def test_duplicate_id_absence_lookups_cannot_admit() -> None:
    row = load_pairwise_audit().rows[-1]
    messages: list[ChatMessage] = []
    payload = json.dumps(
        {
            "status": "not_found",
            "person": None,
            "scope": {"congress": "118", "chamber": "house"},
        }
    )
    for index in range(2):
        call_id = f"get-{index}"
        messages.extend(
            [
                ChatMessageAssistant(
                    content="",
                    tool_calls=[
                        ToolCall(
                            id=call_id,
                            function="get_person_by_id",
                            arguments={
                                "person_id": row.candidate.person_a,
                                "congress": "118",
                                "chamber": "house",
                            },
                        )
                    ],
                ),
                ChatMessageTool(
                    content=payload,
                    tool_call_id=call_id,
                    function="get_person_by_id",
                ),
            ]
        )

    evidence = _evidence_from_messages(row, messages)
    evaluation = evaluate_pairwise(
        row.candidate,
        row.recomputed_gold,
        canonical_submission(row),
        evidence,
    )

    assert evidence[0].state is EvidenceState.TRUNCATED
    assert evaluation.reason == "evidence_observation_invalid"
    assert evaluation.corpus_admission is AdmissionVerdict.REJECT


@pytest.mark.parametrize(
    ("congress", "chamber"),
    [("119", "house"), ("118", "senate"), ("119", "senate")],
)
def test_id_not_found_refusal_requires_canonical_scope(
    congress: str,
    chamber: str,
) -> None:
    row = load_pairwise_audit().rows[-1]
    messages = [
        ChatMessageAssistant(
            content="",
            tool_calls=[
                ToolCall(
                    id="get-1",
                    function="get_person_by_id",
                    arguments={
                        "person_id": row.candidate.person_a,
                        "congress": congress,
                        "chamber": chamber,
                    },
                )
            ],
        ),
        ChatMessageTool(
            content=json.dumps(
                {
                    "status": "not_found",
                    "person": None,
                    "scope": {"congress": congress, "chamber": chamber},
                }
            ),
            tool_call_id="get-1",
            function="get_person_by_id",
        ),
    ]

    evidence = _evidence_from_messages(row, messages)
    evaluation = evaluate_pairwise(
        row.candidate,
        row.recomputed_gold,
        canonical_submission(row),
        evidence,
    )

    assert evidence[0].state is EvidenceState.SCOPE_UNAVAILABLE
    assert evaluation.reason == "evidence_scope_unavailable"
    assert evaluation.evidence_qualification is QualificationVerdict.FAIL
    assert evaluation.corpus_admission is AdmissionVerdict.REJECT


def _canonical_comparison_messages(
    row: PairwiseAuditRow,
    *,
    tamper_digest: bool = False,
) -> list[ChatMessage]:
    messages: list[ChatMessage] = []
    for index, member in enumerate(row.canonical_evidence):
        find_id = f"find-{index}"
        messages.extend(
            [
                ChatMessageAssistant(
                    content="",
                    tool_calls=[
                        ToolCall(
                            id=find_id,
                            function="find_people",
                            arguments={
                                "name": member.queried_as,
                                "congress": "118",
                                "chamber": "house",
                            },
                        )
                    ],
                ),
                ChatMessageTool(
                    content=json.dumps(
                        {
                            "people": [{"person_id": member.person_id, "name": member.queried_as}],
                            "count": 1,
                        }
                    ),
                    tool_call_id=find_id,
                    function="find_people",
                ),
            ]
        )
    person_a, person_b = row.canonical_evidence
    arguments = {
        "person_a_id": person_a.person_id,
        "person_b_id": person_b.person_id,
        "congress": "118",
        "chamber": "house",
    }
    payload = build_position_comparison_payload(
        person_a.person_id,
        person_b.person_id,
        "118",
        "house",
        [(record.event_id, record.option) for record in person_a.records],
        [(record.event_id, record.option) for record in person_b.records],
    )
    if tamper_digest:
        payload["comparison_sha256"] = "0" * 64
    messages.extend(
        [
            ChatMessageAssistant(
                content="",
                tool_calls=[
                    ToolCall(
                        id="compare-1",
                        function="compare_member_vote_positions",
                        arguments=arguments,
                    )
                ],
            ),
            ChatMessageTool(
                content=json.dumps(payload),
                tool_call_id="compare-1",
                function="compare_member_vote_positions",
            ),
        ]
    )
    return messages


def _canonical_id_comparison_messages(row: PairwiseAuditRow) -> list[ChatMessage]:
    messages: list[ChatMessage] = []
    for index, member in enumerate(row.canonical_evidence):
        call_id = f"get-{index}"
        messages.extend(
            [
                ChatMessageAssistant(
                    content="",
                    tool_calls=[
                        ToolCall(
                            id=call_id,
                            function="get_person_by_id",
                            arguments={
                                "person_id": member.person_id,
                                "congress": "118",
                                "chamber": "house",
                            },
                        )
                    ],
                ),
                ChatMessageTool(
                    content=json.dumps(
                        {
                            "status": "found",
                            "person": {
                                "person_id": member.person_id,
                                "name": member.queried_as,
                            },
                            "scope": {"congress": "118", "chamber": "house"},
                        }
                    ),
                    tool_call_id=call_id,
                    function="get_person_by_id",
                ),
            ]
        )
    canonical = _canonical_comparison_messages(row)
    messages.extend(canonical[-2:])
    return messages


def test_scientific_evidence_accepts_verified_compact_comparison() -> None:
    row = next(item for item in load_pairwise_audit().rows if not item.candidate.is_refusal)

    evidence = _evidence_from_messages(row, _canonical_comparison_messages(row))
    evaluation = evaluate_pairwise(
        row.candidate,
        row.recomputed_gold,
        canonical_submission(row),
        evidence,
    )

    assert evidence == row.canonical_evidence
    assert evaluation.evidence_qualification is QualificationVerdict.PASS
    assert evaluation.corpus_admission is AdmissionVerdict.ADMIT


def test_scientific_evidence_accepts_found_ids_for_compact_comparison() -> None:
    row = next(item for item in load_pairwise_audit().rows if not item.candidate.is_refusal)

    evidence = _evidence_from_messages(row, _canonical_id_comparison_messages(row))
    evaluation = evaluate_pairwise(
        row.candidate,
        row.recomputed_gold,
        canonical_submission(row),
        evidence,
    )

    assert evidence == row.canonical_evidence
    assert evaluation.evidence_qualification is QualificationVerdict.PASS
    assert evaluation.corpus_admission is AdmissionVerdict.ADMIT


def test_refusal_id_result_must_match_associated_call_function() -> None:
    row = load_pairwise_audit().rows[-1]
    messages = [
        ChatMessageAssistant(
            content="",
            tool_calls=[
                ToolCall(
                    id="wrong-function",
                    function="find_people",
                    arguments={
                        "name": row.candidate.person_a,
                        "congress": "118",
                        "chamber": "house",
                    },
                )
            ],
        ),
        ChatMessageTool(
            content=json.dumps(
                {
                    "status": "not_found",
                    "person": None,
                    "scope": {"congress": "118", "chamber": "house"},
                }
            ),
            tool_call_id="wrong-function",
            function="get_person_by_id",
        ),
    ]

    evidence = _evidence_from_messages(row, messages)
    evaluation = evaluate_pairwise(
        row.candidate,
        row.recomputed_gold,
        canonical_submission(row),
        evidence,
    )

    assert evidence[0].state is EvidenceState.TRUNCATED
    assert evaluation.evidence_qualification is QualificationVerdict.FAIL
    assert evaluation.reason == "evidence_observation_invalid"


@pytest.mark.parametrize("alias", ["Yakym, Rudy", "Rudy Yakym"])
def test_scientific_evidence_accepts_token_equivalent_name_aliases(alias: str) -> None:
    row = next(item for item in load_pairwise_audit().rows if item.candidate.position == 80)
    messages = _canonical_comparison_messages(row)
    first_find = next(
        call
        for message in messages
        if isinstance(message, ChatMessageAssistant)
        for call in (message.tool_calls or ())
        if call.function == "find_people"
    )
    first_find.arguments["name"] = alias

    evidence = _evidence_from_messages(row, messages)
    evaluation = evaluate_pairwise(
        row.candidate,
        row.recomputed_gold,
        canonical_submission(row),
        evidence,
    )

    assert evidence == row.canonical_evidence
    assert evaluation.evidence_qualification is QualificationVerdict.PASS
    assert evaluation.corpus_admission is AdmissionVerdict.ADMIT


def test_tampered_compact_comparison_cannot_admit() -> None:
    row = next(item for item in load_pairwise_audit().rows if not item.candidate.is_refusal)

    evidence = _evidence_from_messages(
        row,
        _canonical_comparison_messages(row, tamper_digest=True),
    )
    evaluation = evaluate_pairwise(
        row.candidate,
        row.recomputed_gold,
        canonical_submission(row),
        evidence,
    )

    assert evaluation.evidence_qualification is QualificationVerdict.FAIL
    assert evaluation.corpus_admission is AdmissionVerdict.REJECT


@pytest.mark.parametrize(
    "malformation",
    ["ambiguous", "missing_count", "wrong_query", "wrong_result_name", "wrong_scope"],
)
def test_noncanonical_comparison_resolution_cannot_admit(malformation: str) -> None:
    row = next(item for item in load_pairwise_audit().rows if not item.candidate.is_refusal)
    messages = _canonical_comparison_messages(row)
    find_call = next(
        call
        for message in messages
        if isinstance(message, ChatMessageAssistant)
        for call in (message.tool_calls or ())
        if call.function == "find_people"
    )
    find_result = next(
        message
        for message in messages
        if isinstance(message, ChatMessageTool) and message.function == "find_people"
    )
    payload = json.loads(str(find_result.content))
    if malformation == "ambiguous":
        payload["people"].append({"person_id": "EXTRA", "name": "Another Member"})
        payload["count"] = 2
    elif malformation == "missing_count":
        payload.pop("count")
    elif malformation == "wrong_query":
        find_call.arguments["name"] = "Broad Name"
    elif malformation == "wrong_result_name":
        payload["people"][0]["name"] = "Different Member"
    elif malformation == "wrong_scope":
        find_call.arguments["congress"] = "119"
    find_result.content = json.dumps(payload)

    evidence = _evidence_from_messages(row, messages)
    evaluation = evaluate_pairwise(
        row.candidate,
        row.recomputed_gold,
        canonical_submission(row),
        evidence,
    )

    assert evidence[0].state in {EvidenceState.SCOPE_UNAVAILABLE, EvidenceState.TRUNCATED}
    assert evaluation.evidence_qualification is QualificationVerdict.FAIL
    assert evaluation.corpus_admission is AdmissionVerdict.REJECT
    assert evaluation.reason in {"evidence_observation_invalid", "evidence_scope_unavailable"}


def test_duplicate_comparison_calls_cannot_admit() -> None:
    row = next(item for item in load_pairwise_audit().rows if not item.candidate.is_refusal)
    messages = _canonical_comparison_messages(row)
    person_a, person_b = row.canonical_evidence
    comparison_payload = str(messages[-1].content)
    messages.extend(
        [
            ChatMessageAssistant(
                content="",
                tool_calls=[
                    ToolCall(
                        id="compare-2",
                        function="compare_member_vote_positions",
                        arguments={
                            "person_a_id": person_a.person_id,
                            "person_b_id": person_b.person_id,
                            "congress": "118",
                            "chamber": "house",
                        },
                    )
                ],
            ),
            ChatMessageTool(
                content=comparison_payload,
                tool_call_id="compare-2",
                function="compare_member_vote_positions",
            ),
        ]
    )

    evidence = _evidence_from_messages(row, messages)
    evaluation = evaluate_pairwise(
        row.candidate,
        row.recomputed_gold,
        canonical_submission(row),
        evidence,
    )

    assert evidence[0].state is EvidenceState.TRUNCATED
    assert evaluation.evidence_qualification is QualificationVerdict.FAIL
    assert evaluation.corpus_admission is AdmissionVerdict.REJECT
    assert evaluation.reason == "evidence_observation_invalid"


def _canonical_answerable_messages(row) -> list:
    messages = []
    for index, member in enumerate(row.canonical_evidence):
        find_id = f"find-{index}"
        vote_id = f"votes-{index}"
        messages.extend(
            [
                ChatMessageAssistant(
                    content="",
                    tool_calls=[
                        ToolCall(
                            id=find_id,
                            function="find_people",
                            arguments={
                                "name": member.queried_as,
                                "congress": "118",
                                "chamber": "house",
                            },
                        )
                    ],
                ),
                ChatMessageTool(
                    content=json.dumps(
                        {
                            "people": [{"person_id": member.person_id, "name": member.queried_as}],
                            "count": 1,
                        }
                    ),
                    tool_call_id=find_id,
                    function="find_people",
                ),
            ]
        )
        payload = json.loads(
            encode_position_records(
                member.person_id,
                "118",
                "house",
                [(record.event_id, record.option) for record in member.records],
            )
        )
        messages.extend(
            [
                ChatMessageAssistant(
                    content="",
                    tool_calls=[
                        ToolCall(
                            id=vote_id,
                            function="get_member_vote_positions",
                            arguments={
                                "person_id": member.person_id,
                                "congress": "118",
                                "chamber": "house",
                            },
                        )
                    ],
                ),
                ChatMessageTool(
                    content=json.dumps(payload),
                    tool_call_id=vote_id,
                    function="get_member_vote_positions",
                ),
            ]
        )
    return messages


@pytest.mark.parametrize(
    "malformation",
    [
        "missing_legend",
        "boolean_index",
        "out_of_range_index",
        "non_string_option",
    ],
)
def test_malformed_compact_vote_payload_cannot_admit(malformation: str) -> None:
    row = load_pairwise_audit().rows[0]
    messages = _canonical_answerable_messages(row)
    malformed = deepcopy(json.loads(messages[3].content))
    if malformation == "missing_legend":
        malformed.pop("legend")
    elif malformation == "boolean_index":
        malformed["rows"][0][1] = True
    elif malformation == "out_of_range_index":
        malformed["rows"][0][1] = len(malformed["legend"]["options"])
    else:
        malformed["legend"]["options"][0] = 1
    messages[3] = ChatMessageTool(
        content=json.dumps(malformed),
        tool_call_id="votes-0",
        function="get_member_vote_positions",
    )

    evidence = _evidence_from_messages(row, messages)
    evaluation = evaluate_pairwise(
        row.candidate,
        row.recomputed_gold,
        canonical_submission(row),
        evidence,
    )

    assert evaluation.evidence_qualification is QualificationVerdict.FAIL
    assert evaluation.corpus_admission is AdmissionVerdict.REJECT


async def test_real_local_tools_preserve_identity_and_explicit_empty_state() -> None:
    tools = pairwise_tools()
    find_people = tools["find_people"]
    get_person_by_id = tools["get_person_by_id"]
    search_vote_events = tools["search_vote_events"]
    answerable = load_pairwise_audit().rows[0]
    canonical_name = answerable.canonical_evidence[0].queried_as
    alias_row = next(item for item in load_pairwise_audit().rows if item.candidate.position == 80)

    resolved = json.loads(await find_people(canonical_name, "118", "house"))
    alias_resolved = json.loads(await find_people("Yakym, Rudy", "118", "house"))
    id_as_name = json.loads(await find_people(answerable.candidate.person_a, "118", "house"))
    found_by_id = json.loads(await get_person_by_id(answerable.candidate.person_a, "118", "house"))
    missing = json.loads(await get_person_by_id("NX-NOT-PRESENT", "118", "house"))
    votes = json.loads(await search_vote_events(answerable.candidate.person_a, "118", "house"))

    assert resolved["people"][0]["person_id"] == answerable.candidate.person_a
    assert resolved["state"] == "observed"
    assert alias_resolved["people"] == [
        {
            "person_id": alias_row.canonical_evidence[0].person_id,
            "name": alias_row.canonical_evidence[0].queried_as,
        }
    ]
    assert alias_resolved["count"] == 1
    assert id_as_name == {
        "complete": True,
        "count": 0,
        "people": [],
        "state": "complete_empty",
    }
    assert found_by_id["status"] == "found"
    assert found_by_id["person"]["person_id"] == answerable.candidate.person_a
    assert missing == {
        "person": None,
        "scope": {"chamber": "house", "congress": "118"},
        "status": "not_found",
    }
    assert votes["state"] == "observed"
    assert votes["complete"] is True
    assert votes["records"]


def test_answerable_and_refusal_run_through_inspect() -> None:
    audit = load_pairwise_audit()
    rows = (audit.rows[0], audit.rows[-1])
    with TemporaryDirectory(prefix=".eval-v2-", dir=Path.cwd()) as log_dir:
        with patch.dict(
            os.environ,
            {
                "APPDATA": log_dir,
                "INSPECT_TRACE_FILE": str(Path.cwd() / ".inspect-test-trace.log"),
                "LOCALAPPDATA": log_dir,
                "XDG_DATA_HOME": log_dir,
            },
        ):
            logs = eval(
                pairwise_inspect_task(rows),
                model=deterministic_pairwise_model(),
                log_dir=log_dir,
                log_format="eval",
                log_realtime=False,
                display="none",
                max_samples=1,
                retry_on_error=0,
            )

        assert len(logs) == 1
        log = read_eval_log(logs[0].location)
        assert [_score_values(sample) for sample in log.samples or []] == [
            {"answer_pass": 1, "evidence_pass": 1, "corpus_admit": 1},
            {"answer_pass": 1, "evidence_pass": 1, "corpus_admit": 1},
        ]
        trace = audit_eval_log(log, [row.candidate.candidate_id for row in rows])
        assert trace.complete


def test_inspect_log_retains_separate_typed_outcomes() -> None:
    row = load_pairwise_audit().rows[0]
    with TemporaryDirectory(prefix=".eval-v2-", dir=Path.cwd()) as log_dir:
        with patch.dict(
            os.environ,
            {
                "APPDATA": log_dir,
                "INSPECT_TRACE_FILE": str(Path.cwd() / ".inspect-test-trace.log"),
                "LOCALAPPDATA": log_dir,
                "XDG_DATA_HOME": log_dir,
            },
        ):
            logs = eval(
                pairwise_inspect_task((row,)),
                model=deterministic_pairwise_model(),
                log_dir=log_dir,
                log_format="json",
                log_realtime=False,
                display="none",
                max_samples=1,
                retry_on_error=0,
            )
        log = read_eval_log(logs[0].location)
        score = (log.samples or [])[0].scores["scientific_components"]

        assert score.metadata == {
            "answer_verdict": "pass",
            "evidence_qualification": "pass",
            "corpus_admission": "admit",
            "evidence_state": "observed",
            "owner": "model",
        }
        assert "correct" not in json.loads(Path(log.location).read_text(encoding="utf-8"))


def test_dataset_reordering_preserves_stable_ids() -> None:
    audit = load_pairwise_audit()
    forward = pairwise_inspect_task(audit.rows[:3]).dataset
    reverse = pairwise_inspect_task(tuple(reversed(audit.rows[:3]))).dataset

    assert {str(sample.id) for sample in forward} == {str(sample.id) for sample in reverse}


def test_full_frozen_population_runs_through_inspect() -> None:
    audit = load_pairwise_audit()
    with TemporaryDirectory(prefix=".eval-v2-full-", dir=Path.cwd()) as log_dir:
        with patch.dict(
            os.environ,
            {
                "APPDATA": log_dir,
                "INSPECT_TRACE_FILE": str(Path.cwd() / ".inspect-test-trace.log"),
                "LOCALAPPDATA": log_dir,
                "XDG_DATA_HOME": log_dir,
            },
        ):
            logs = eval(
                pairwise_inspect_task(audit.rows),
                model=deterministic_pairwise_model(),
                log_dir=log_dir,
                log_format="eval",
                log_realtime=False,
                display="none",
                max_samples=1,
                retry_on_error=0,
            )
        log = read_eval_log(logs[0].location)
        samples = log.samples or []

        assert len(samples) == 48
        assert all(
            _score_values(sample) == {"answer_pass": 1, "evidence_pass": 1, "corpus_admit": 1}
            for sample in samples
        )
        trace = audit_eval_log(log, [row.candidate.candidate_id for row in audit.rows])
        assert trace.complete
