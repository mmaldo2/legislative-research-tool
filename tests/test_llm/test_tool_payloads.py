from __future__ import annotations

import json

from src.llm.tool_payloads import (
    build_position_comparison_payload,
    encode_position_records,
    person_name_query_tokens,
)


def test_person_name_query_tokens_preserves_production_matching_rules() -> None:
    assert person_name_query_tokens("Murkowski, Lisa Jr. [R-AK]") == (
        "murkowski",
        "lisa",
    )
    assert person_name_query_tokens("000303") == ()


def test_encode_position_records_uses_compact_production_shape() -> None:
    rows = [
        ("us-house-118-2023-0001", "yea"),
        ("us-house-118-2023-0002", "nay"),
    ]

    payload = json.loads(encode_position_records("P1", "118", "house", rows))

    assert payload == {
        "person_id": "P1",
        "congress": "118",
        "chamber": "house",
        "count": 2,
        "legend": {
            "id_prefix": "us-house-118-2023-000",
            "options": ["nay", "yea"],
            "columns": ["vote_event_id_suffix", "option_idx"],
        },
        "rows": [["1", 1], ["2", 0]],
    }


def test_position_comparison_payload_is_exact_bounded_and_content_addressed() -> None:
    payload = build_position_comparison_payload(
        "P1",
        "P2",
        "118",
        "house",
        [
            ("118-house-0001", "Yea"),
            ("118-house-0002", "Nay"),
            ("118-house-0003", "Present"),
        ],
        [
            ("118-house-0001", "yea"),
            ("118-house-0002", "yea"),
            ("118-house-0004", "nay"),
        ],
        sample_limit=1,
    )

    assert payload["agreements"] == 1
    assert payload["shared_events"] == 2
    assert payload["disagreements"] == 1
    assert payload["eligible_counts"] == {"person_a": 2, "person_b": 3}
    assert payload["legend"] == {
        "id_prefix": "118-house-000",
        "columns": ["vote_event_id_suffix", "person_a_option", "person_b_option"],
    }
    assert payload["samples"] == {
        "agreements": [["1", "yea", "yea"]],
        "disagreements": [["2", "nay", "yea"]],
    }
    assert len(payload["comparison_sha256"]) == 64
    repeated = build_position_comparison_payload(
        "P1",
        "P2",
        "118",
        "house",
        list(
            reversed(
                [
                    ("118-house-0001", "Yea"),
                    ("118-house-0002", "Nay"),
                    ("118-house-0003", "Present"),
                ]
            )
        ),
        list(
            reversed(
                [
                    ("118-house-0001", "yea"),
                    ("118-house-0002", "yea"),
                    ("118-house-0004", "nay"),
                ]
            )
        ),
        sample_limit=1,
    )
    assert repeated == payload
