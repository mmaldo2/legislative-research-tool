import json
from datetime import date

import pytest

from lab.eval_v2.bill_case_brief import (
    EvidenceRecord,
    EvidenceType,
    ObservationCompleteness,
    SourceBinding,
)
from lab.eval_v2.bill_case_brief_tools import (
    ACTIONS_TOOL,
    CASE_BRIEF_TOOL_NAMES,
    SPONSORSHIP_TOOL,
    VOTES_TOOL,
    CaseToolContext,
    build_case_tools,
    case_tool_registry_attestation,
    execute_case_tool,
    validate_raw_tool_results,
)


def _record(record_type: EvidenceType, day: int, **payload):
    return EvidenceRecord.create(
        record_type=record_type,
        bill_id="bill-1",
        effective_date=date(2023, 1, day),
        action_order=payload.pop("action_order", None),
        payload=payload,
        source=SourceBinding(
            authority="govinfo",
            archive_sha256="a" * 64,
            member_path="bill.xml",
            member_sha256="b" * 64,
            locator=f"{record_type.value}/{day}",
        ),
    )


def _context():
    return CaseToolContext(
        case_id="case-1",
        bill_id="bill-1",
        cutoff=date(2023, 1, 5),
        source_digest="c" * 64,
        records=(
            _record(
                EvidenceType.ACTION,
                3,
                action_order=0,
                description="Introduced in House",
            ),
            _record(
                EvidenceType.PRIMARY_SPONSOR,
                3,
                person_id="P0",
                classification="primary",
                episode=0,
                is_original_cosponsor=None,
            ),
        ),
    )


@pytest.mark.asyncio
async def test_effective_runtime_exposes_exactly_three_case_bound_tools():
    context = _context()
    tools = build_case_tools(context)

    assert tuple(tool.name for tool in tools) == CASE_BRIEF_TOOL_NAMES
    action_result = json.loads(
        await tools[0].ainvoke({"bill_id": "bill-1", "cutoff": "2023-01-05"})
    )
    assert action_result["completeness"] == "complete"
    assert action_result["records"][0]["record_type"] == "action"
    attestation = case_tool_registry_attestation(context)
    assert tuple(item["name"] for item in attestation["tools"]) == CASE_BRIEF_TOOL_NAMES


def test_each_tool_returns_only_its_atomic_record_family_with_explicit_completeness():
    context = _context()
    arguments = {"bill_id": "bill-1", "cutoff": "2023-01-05"}

    actions = execute_case_tool(context, ACTIONS_TOOL, arguments)
    sponsorship = execute_case_tool(context, SPONSORSHIP_TOOL, arguments)
    votes = execute_case_tool(context, VOTES_TOOL, arguments)

    assert {record["record_type"] for record in actions.records} == {"action"}
    assert {record["record_type"] for record in sponsorship.records} == {"primary_sponsor"}
    assert votes.records == ()
    assert votes.completeness is ObservationCompleteness.COMPLETE_EMPTY


@pytest.mark.parametrize(
    "arguments",
    [
        {"bill_id": "bill-2", "cutoff": "2023-01-05"},
        {"bill_id": "bill-1", "cutoff": "2023-01-06"},
    ],
)
def test_wrong_scope_is_a_normal_data_free_observation(arguments):
    result = execute_case_tool(_context(), ACTIONS_TOOL, arguments)

    assert result.completeness is ObservationCompleteness.SCOPED_ERROR
    assert result.error_code == "scope_mismatch"
    assert result.records == ()


def test_context_rejects_future_or_sibling_records_before_tool_binding():
    future = _record(
        EvidenceType.ACTION,
        6,
        action_order=1,
        description="Passed House",
    )
    with pytest.raises(ValueError, match="post-cutoff"):
        CaseToolContext(
            case_id="case-1",
            bill_id="bill-1",
            cutoff=date(2023, 1, 5),
            source_digest="c" * 64,
            records=(future,),
        )


def test_raw_result_validation_rejects_unregistered_record_even_with_valid_scope():
    context = _context()
    valid = execute_case_tool(
        context,
        ACTIONS_TOOL,
        {"bill_id": "bill-1", "cutoff": "2023-01-05"},
    ).model_dump(mode="json")
    valid["records"][0]["payload"]["description"] = "forged"

    with pytest.raises(ValueError, match="record ID does not match|unregistered record"):
        validate_raw_tool_results(context, [valid])


def test_raw_result_validation_accepts_complete_empty_and_bound_records():
    context = _context()
    raw = [
        execute_case_tool(
            context,
            name,
            {"bill_id": "bill-1", "cutoff": "2023-01-05"},
        ).model_dump_json()
        for name in CASE_BRIEF_TOOL_NAMES
    ]

    observations = validate_raw_tool_results(context, raw)

    assert len(observations) == 3
    assert observations[-1].completeness is ObservationCompleteness.COMPLETE_EMPTY


def test_repeated_identical_tool_results_remain_distinct_trace_observations():
    context = _context()
    raw = execute_case_tool(
        context,
        ACTIONS_TOOL,
        {"bill_id": "bill-1", "cutoff": "2023-01-05"},
    ).model_dump_json()

    observations = validate_raw_tool_results(context, [raw, raw])

    assert len(observations) == 2
    assert observations[0] == observations[1]
