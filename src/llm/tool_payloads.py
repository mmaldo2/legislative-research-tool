"""Pure payload helpers shared by production research tools and evaluations."""

from __future__ import annotations

import json
import os


def person_name_query_tokens(value: str) -> tuple[str, ...]:
    """Return the exact alphabetic, order-independent tokens used for person lookup."""

    return tuple(
        token
        for token in value.lower().replace(",", " ").split()
        if token.isalpha()
    )


def encode_position_records(
    person_id: str,
    congress: str,
    chamber: str,
    rows: list[tuple[str, str]],
) -> str:
    """Encode member vote positions in the production tool's compact columnar format."""

    options = sorted({row[1] for row in rows})
    option_indices = {value: index for index, value in enumerate(options)}
    event_ids = [row[0] for row in rows]
    prefix = os.path.commonprefix(event_ids) if len(event_ids) > 1 else ""
    return json.dumps(
        {
            "person_id": person_id,
            "congress": congress,
            "chamber": chamber,
            "count": len(rows),
            "legend": {
                "id_prefix": prefix,
                "options": options,
                "columns": ["vote_event_id_suffix", "option_idx"],
            },
            "rows": [
                [row[0][len(prefix) :], option_indices[row[1]]] for row in rows
            ],
        },
        separators=(",", ":"),
    )
