from __future__ import annotations

import json
from pathlib import Path

import pytest

from lab.qualification.canonical import canonical_json_bytes, sha256_bytes
from lab.qualification.u8b_corrected_corpus_regrade import (
    U8BCorrectedCorpusRegrade,
    build_u8b_corrected_corpus_regrade,
    messages_to_trajectory,
)


@pytest.fixture(scope="module")
def repo() -> Path:
    return Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def result(repo: Path):
    return build_u8b_corrected_corpus_regrade(repo)


def test_messages_to_trajectory_preserves_submit_arguments_and_ack() -> None:
    messages = [
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "call-1",
                    "type": "function",
                    "function": {
                        "name": "submit_answer",
                        "arguments": json.dumps({"refused": "false", "agreements": 2}),
                    },
                }
            ],
        },
        {"role": "tool", "content": '{"status":"recorded"}'},
    ]

    assert messages_to_trajectory(messages) == [
        {
            "tool": "submit_answer",
            "arguments": {"refused": "false", "agreements": 2},
            "result": '{"status":"recorded"}',
        }
    ]


def test_malformed_tool_arguments_fail_loudly() -> None:
    messages = [
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "call-1",
                    "type": "function",
                    "function": {"name": "submit_answer", "arguments": "not-json"},
                }
            ],
        }
    ]
    with pytest.raises(ValueError, match="tool arguments are not valid JSON"):
        messages_to_trajectory(messages)


def test_actual_authenticated_rows_have_dual_mapper_and_ack_consistency(result) -> None:
    record, _rows = result
    assert record.source_authentication_passed is True
    assert record.rows_examined == 1224
    assert record.dual_mapper_disagreements == 0
    assert record.recorded_ack_no_answer_contradictions == 0
    assert record.invalidated_rows == 0


def test_corrected_counts_and_shortfalls_are_exact(result) -> None:
    record, rows = result
    retained = {item.stratum: item.retained_rows for item in record.strata}
    shortfalls = {item.stratum: item.shortfall_rows for item in record.strata}
    excess = {item.stratum: item.excess_rows_trimmed for item in record.strata}

    assert retained == {
        "covoting_answerable": 294,
        "covoting_crossbody_empty": 0,
        "covoting_refusal": 74,
        "pairwise2_answerable": 262,
        "pairwise2_refusal": 64,
        "party_at_vote_control": 199,
        "party_at_vote_switcher": 197,
        "party_at_vote_refusal": 97,
    }
    assert shortfalls == {
        "covoting_answerable": 6,
        "covoting_crossbody_empty": 74,
        "covoting_refusal": 0,
        "pairwise2_answerable": 38,
        "pairwise2_refusal": 10,
        "party_at_vote_control": 1,
        "party_at_vote_switcher": 3,
        "party_at_vote_refusal": 3,
    }
    assert excess["covoting_refusal"] == 37
    assert len(rows) == 1187


def test_corrected_output_and_stored_record_are_exact(repo: Path, result) -> None:
    record, rows = result
    output = repo / record.corrected_corpus_path
    expected = b"".join(canonical_json_bytes(row) + b"\n" for row in rows)
    stored = repo / "lab/qualification/specs/u8b_corrected_corpus_regrade.json"

    assert output.read_bytes() == expected
    assert sha256_bytes(expected) == record.corrected_corpus_sha256
    assert stored.read_bytes() == canonical_json_bytes(record)
    assert U8BCorrectedCorpusRegrade.model_validate_json(stored.read_bytes()) == record


def test_regrade_never_uses_raw_traces_to_rescue_rows(result) -> None:
    record, _rows = result
    assert record.raw_traces_used_for_correctness is False
    assert record.historical_rejected_rows_rescued == 0
    assert record.provider_calls == 0
    assert record.actual_cost_usd == "0.00"
