from __future__ import annotations

import json

from src.llm.tool_payloads import encode_position_records, person_name_query_tokens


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
