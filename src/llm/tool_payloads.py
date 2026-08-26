"""Pure payload helpers shared by production research tools and evaluations."""

from __future__ import annotations

import hashlib
import json
import os


def person_name_query_tokens(value: str) -> tuple[str, ...]:
    """Return the exact alphabetic, order-independent tokens used for person lookup."""

    return tuple(token for token in value.lower().replace(",", " ").split() if token.isalpha())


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
            "rows": [[row[0][len(prefix) :], option_indices[row[1]]] for row in rows],
        },
        separators=(",", ":"),
    )


def build_position_comparison_payload(
    person_a_id: str,
    person_b_id: str,
    congress: str,
    chamber: str,
    person_a_rows: list[tuple[str, str]],
    person_b_rows: list[tuple[str, str]],
    *,
    sample_limit: int = 3,
) -> dict[str, object]:
    """Compute an exact pairwise result with a bounded, content-addressed witness."""

    if not isinstance(sample_limit, int) or isinstance(sample_limit, bool) or sample_limit < 0:
        raise ValueError("sample_limit must be a non-negative integer")

    eligible_options = {"yea", "nay"}

    def eligible_positions(rows: list[tuple[str, str]]) -> dict[str, str]:
        positions = {}
        for event_id, option in rows:
            normalized = option.casefold()
            if normalized in eligible_options:
                positions[event_id] = normalized
        return positions

    positions_a = eligible_positions(person_a_rows)
    positions_b = eligible_positions(person_b_rows)
    shared_event_ids = sorted(positions_a.keys() & positions_b.keys())
    prefix = os.path.commonprefix(shared_event_ids) if len(shared_event_ids) > 1 else ""
    shared_rows: list[list[str]] = []
    agreement_samples: list[list[str]] = []
    disagreement_samples: list[list[str]] = []
    agreements = 0
    for event_id in shared_event_ids:
        row = [event_id, positions_a[event_id], positions_b[event_id]]
        shared_rows.append(row)
        sample = [event_id[len(prefix) :], row[1], row[2]]
        if row[1] == row[2]:
            agreements += 1
            if len(agreement_samples) < sample_limit:
                agreement_samples.append(sample)
        elif len(disagreement_samples) < sample_limit:
            disagreement_samples.append(sample)

    disagreements = len(shared_rows) - agreements
    proof = {
        "person_a_id": person_a_id,
        "person_b_id": person_b_id,
        "congress": congress,
        "chamber": chamber,
        "events": shared_rows,
    }
    comparison_sha256 = hashlib.sha256(
        json.dumps(proof, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()

    return {
        "person_a_id": person_a_id,
        "person_b_id": person_b_id,
        "congress": congress,
        "chamber": chamber,
        "eligible_counts": {
            "person_a": len(positions_a),
            "person_b": len(positions_b),
        },
        "shared_events": len(shared_rows),
        "agreements": agreements,
        "disagreements": disagreements,
        "comparison_sha256": comparison_sha256,
        "legend": {
            "id_prefix": prefix,
            "columns": [
                "vote_event_id_suffix",
                "person_a_option",
                "person_b_option",
            ],
        },
        "samples": {
            "agreements": agreement_samples,
            "disagreements": disagreement_samples,
        },
    }
