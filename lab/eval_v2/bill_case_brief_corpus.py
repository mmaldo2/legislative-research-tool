"""Reproducible corpus profiling for the historical bill case-brief task family."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.database import async_session_factory
from src.ingestion.normalizer import content_hash

PROFILE_SCHEMA_VERSION = "bill-case-brief-corpus-profile/v1"


@dataclass(frozen=True)
class CorpusSlice:
    jurisdiction_id: str
    session_id: str
    bills_total: int
    bills_with_introduced_date: int
    bills_with_actions: int
    bills_with_two_actions: int
    bills_with_sponsorships: int
    bills_with_temporal_cosponsors: int
    bills_with_votes: int
    bills_with_texts: int
    bills_with_hearings: int
    core_supported_bills: int


_PROFILE_SQL = """
WITH
actions AS (SELECT bill_id, count(*) AS n FROM bill_actions GROUP BY bill_id),
sponsors AS (
    SELECT
        bill_id,
        count(*) AS n,
        count(*) FILTER (
            WHERE classification IN ('cosponsor', 'original-cosponsor')
              AND sponsorship_date IS NOT NULL
              AND source_name = 'govinfo-billstatus'
              AND source_url IS NOT NULL
              AND source_retrieved_at IS NOT NULL
        ) AS temporal_n
    FROM sponsorships
    GROUP BY bill_id
),
votes AS (SELECT bill_id, count(*) AS n FROM vote_events GROUP BY bill_id),
texts AS (SELECT bill_id, count(*) AS n FROM bill_texts GROUP BY bill_id),
hearings AS (SELECT bill_id, count(*) AS n FROM hearing_bill_links GROUP BY bill_id)
SELECT
    b.jurisdiction_id,
    b.session_id,
    count(*) AS bills_total,
    count(*) FILTER (WHERE b.introduced_date IS NOT NULL) AS bills_with_introduced_date,
    count(*) FILTER (WHERE coalesce(actions.n, 0) > 0) AS bills_with_actions,
    count(*) FILTER (WHERE coalesce(actions.n, 0) >= 2) AS bills_with_two_actions,
    count(*) FILTER (WHERE coalesce(sponsors.n, 0) > 0) AS bills_with_sponsorships,
    count(*) FILTER (WHERE coalesce(sponsors.temporal_n, 0) > 0)
        AS bills_with_temporal_cosponsors,
    count(*) FILTER (WHERE coalesce(votes.n, 0) > 0) AS bills_with_votes,
    count(*) FILTER (WHERE coalesce(texts.n, 0) > 0) AS bills_with_texts,
    count(*) FILTER (WHERE coalesce(hearings.n, 0) > 0) AS bills_with_hearings,
    count(*) FILTER (
        WHERE b.introduced_date IS NOT NULL
          AND coalesce(actions.n, 0) >= 2
          AND coalesce(sponsors.n, 0) > 0
    ) AS core_supported_bills
FROM bills AS b
LEFT JOIN actions ON actions.bill_id = b.id
LEFT JOIN sponsors ON sponsors.bill_id = b.id
LEFT JOIN votes ON votes.bill_id = b.id
LEFT JOIN texts ON texts.bill_id = b.id
LEFT JOIN hearings ON hearings.bill_id = b.id
WHERE b.jurisdiction_id <> 'us' OR b.identifier ~ '^[A-Z]+[0-9]+$'
GROUP BY b.jurisdiction_id, b.session_id
"""


def _canonical_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _build_profile_body(
    slices: list[CorpusSlice],
    *,
    minimum_core_bills: int = 48,
    minimum_vote_bills: int = 48,
    minimum_temporal_cosponsor_bills: int = 48,
) -> dict:
    """Build the unhashed profile body with explicit deterministic tie-breakers."""
    ordered = sorted(slices, key=lambda row: (row.jurisdiction_id, row.session_id))
    eligible = [
        row
        for row in ordered
        if row.core_supported_bills >= minimum_core_bills
        and row.bills_with_votes >= minimum_vote_bills
        and row.bills_with_temporal_cosponsors >= minimum_temporal_cosponsor_bills
    ]
    if not eligible:
        raise ValueError("no jurisdiction/session meets the corpus selection thresholds")
    selected = min(
        eligible,
        key=lambda row: (
            -row.core_supported_bills,
            -row.bills_with_votes,
            row.jurisdiction_id,
            row.session_id,
        ),
    )
    return {
        "schema_version": PROFILE_SCHEMA_VERSION,
        "selection_rule": {
            "minimum_core_bills": minimum_core_bills,
            "minimum_vote_bills": minimum_vote_bills,
            "minimum_temporal_cosponsor_bills": minimum_temporal_cosponsor_bills,
            "core_definition": (
                "introduced_date present AND at least two actions AND at least one sponsorship"
            ),
            "temporal_cosponsor_definition": (
                "dated GovInfo BILLSTATUS cosponsorship with complete source provenance"
            ),
            "federal_identifier_requirement": "uppercase measure type followed by a number",
            "ordering": [
                "core_supported_bills DESC",
                "bills_with_votes DESC",
                "jurisdiction_id ASC",
                "session_id ASC",
            ],
        },
        "selected_slice": {
            "jurisdiction_id": selected.jurisdiction_id,
            "session_id": selected.session_id,
        },
        "slices": [asdict(row) for row in ordered],
    }


def build_profile_report(
    slices: list[CorpusSlice],
    *,
    minimum_core_bills: int = 48,
    minimum_vote_bills: int = 48,
    minimum_temporal_cosponsor_bills: int = 48,
) -> dict:
    """Select the strongest eligible slice and bind the report to its contents."""
    report = _build_profile_body(
        slices,
        minimum_core_bills=minimum_core_bills,
        minimum_vote_bills=minimum_vote_bills,
        minimum_temporal_cosponsor_bills=minimum_temporal_cosponsor_bills,
    )
    report["profile_sha256"] = content_hash(_canonical_json(report))
    return report


async def profile_database(session: AsyncSession) -> dict:
    """Profile the current database and bind the selected corpus to its ordered bill IDs."""
    result = await session.execute(text(_PROFILE_SQL))
    slices = [CorpusSlice(*row) for row in result.all()]
    report = _build_profile_body(slices)
    selected = report["selected_slice"]
    digest = hashlib.sha256()
    selected_count = 0
    bill_ids = await session.stream_scalars(
        text(
            """
            SELECT id
            FROM bills
            WHERE jurisdiction_id = :jurisdiction_id
              AND session_id = :session_id
              AND (jurisdiction_id <> 'us' OR identifier ~ '^[A-Z]+[0-9]+$')
            ORDER BY id
            """
        ),
        {
            "jurisdiction_id": selected["jurisdiction_id"],
            "session_id": selected["session_id"],
        },
    )
    async for bill_id in bill_ids:
        digest.update(bill_id.encode())
        digest.update(b"\n")
        selected_count += 1
    report["selected_corpus"] = {
        "bill_count": selected_count,
        "ordered_bill_ids_sha256": digest.hexdigest(),
    }
    report["profile_sha256"] = content_hash(_canonical_json(report))
    return report


async def _run(output: Path) -> dict:
    async with async_session_factory() as session:
        report = await profile_database(session)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = asyncio.run(_run(args.output))
    selected = report["selected_slice"]
    print(
        f"selected {selected['jurisdiction_id']}/{selected['session_id']} "
        f"profile_sha256={report['profile_sha256']}"
    )


if __name__ == "__main__":
    main()
