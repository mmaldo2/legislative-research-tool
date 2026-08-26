"""Backfill and verify authoritative federal cosponsorship dates from GovInfo BILLSTATUS ZIPs.

Usage:
    python -m scripts.backfill_sponsorship_dates --congress 118 --output path/to/report.json
"""

import argparse
import asyncio
import json
from pathlib import Path

from sqlalchemy import text

from src.database import async_session_factory
from src.ingestion.govinfo import BILL_TYPES, GovInfoIngester
from src.ingestion.normalizer import content_hash

DEFAULT_ARCHIVE_MANIFEST = Path(
    "lab/eval_v2/fixtures/federal_sponsorship_temporal_backfill_118_v1.json"
)

_COVERAGE_SQL = text(
    """
    WITH eligible_sponsorships AS (
        SELECT sp.*
        FROM sponsorships AS sp
        JOIN bills AS b ON b.id = sp.bill_id
        WHERE b.session_id = :session_id
          AND b.identifier ~ '^[A-Z]+[0-9]+$'
          AND sp.classification IN ('primary', 'cosponsor', 'original-cosponsor')
    ),
    primary_per_bill AS (
        SELECT bill_id, count(*) AS primary_count
        FROM eligible_sponsorships
        WHERE classification = 'primary'
        GROUP BY bill_id
    )
    SELECT
        count(*) FILTER (
            WHERE sp.classification IN ('cosponsor', 'original-cosponsor')
        ) AS cosponsor_records,
        count(*) FILTER (
            WHERE sp.classification IN ('cosponsor', 'original-cosponsor')
              AND sp.sponsorship_date IS NOT NULL
        ) AS dated_records,
        count(*) FILTER (
            WHERE sp.classification IN ('cosponsor', 'original-cosponsor')
              AND sp.sponsorship_date IS NULL
        ) AS undated_records,
        count(*) FILTER (
            WHERE sp.classification IN ('cosponsor', 'original-cosponsor')
              AND sp.is_original_cosponsor IS NOT NULL
        ) AS original_flag_records,
        count(*) FILTER (
            WHERE sp.classification IN ('cosponsor', 'original-cosponsor')
              AND sp.sponsorship_withdrawn_date IS NOT NULL
        ) AS withdrawn_records,
        count(*) FILTER (
            WHERE sp.classification IN ('cosponsor', 'original-cosponsor')
              AND sp.source_name = 'govinfo-billstatus'
        ) AS authoritative_records,
        count(*) FILTER (
            WHERE sp.classification IN ('cosponsor', 'original-cosponsor')
              AND (
                  sp.source_name IS NULL
                  OR sp.source_url IS NULL
                  OR sp.source_retrieved_at IS NULL
              )
        ) AS missing_provenance_records,
        min(sp.source_retrieved_at)::text AS earliest_source_retrieved_at,
        max(sp.source_retrieved_at)::text AS latest_source_retrieved_at,
        count(DISTINCT sp.bill_id) FILTER (
            WHERE sp.classification IN ('cosponsor', 'original-cosponsor')
        ) AS bills_with_cosponsors,
        count(DISTINCT sp.bill_id) FILTER (
            WHERE sp.classification IN ('cosponsor', 'original-cosponsor')
              AND sp.sponsorship_date IS NOT NULL
        )
            AS bills_with_temporal_cosponsors,
        count(*) FILTER (
            WHERE sp.classification IN ('cosponsor', 'original-cosponsor')
              AND sp.sponsorship_withdrawn_date IS NOT NULL
              AND sp.sponsorship_date IS NOT NULL
              AND sp.sponsorship_withdrawn_date < sp.sponsorship_date
        ) AS invalid_chronology_records,
        count(*) FILTER (WHERE sp.classification = 'primary') AS primary_records,
        count(*) FILTER (
            WHERE sp.classification = 'primary'
              AND sp.source_name = 'govinfo-billstatus'
        ) AS primary_authoritative_records,
        count(*) FILTER (
            WHERE sp.classification = 'primary'
              AND (
                  sp.source_name IS NULL
                  OR sp.source_url IS NULL
                  OR sp.source_retrieved_at IS NULL
              )
        ) AS primary_missing_provenance_records,
        count(*) FILTER (
            WHERE sp.classification = 'primary' AND sp.sponsorship_date IS NULL
        ) AS primary_undated_records,
        count(DISTINCT sp.bill_id) FILTER (
            WHERE sp.classification = 'primary'
        ) AS bills_with_primary,
        (SELECT count(*) FROM primary_per_bill WHERE primary_count = 1)
            AS bills_with_exactly_one_primary,
        (SELECT count(*) FROM primary_per_bill WHERE primary_count > 1)
            AS bills_with_multiple_primaries
    FROM eligible_sponsorships AS sp
    """
)


def _validate_authoritative_coverage(
    backfill: dict[str, object], coverage: dict[str, object], bill_types: tuple[str, ...]
) -> None:
    """Fail closed unless the canonical federal source set is completely authoritative."""
    if bill_types != tuple(BILL_TYPES):
        raise ValueError(
            "canonical sponsorship backfill requires every BILL_TYPES archive in order"
        )
    if backfill["zip_files"] != len(BILL_TYPES):
        raise RuntimeError(
            "authoritative sponsorship backfill did not validate every source archive"
        )
    if backfill["unmatched_bills"] != 0:
        raise RuntimeError("authoritative sponsorship source contains unmatched eligible bills")
    if backfill["matched_bills"] != coverage["eligible_local_bills"]:
        raise RuntimeError(
            "authoritative sponsorship backfill does not cover every eligible local bill"
        )
    if backfill["xml_records"] != backfill["matched_bills"]:
        raise RuntimeError(
            "authoritative sponsorship source contains duplicate or unmatched bill records"
        )
    if coverage["cosponsor_records"] == 0:
        raise RuntimeError("backfill has no cosponsor records to verify")
    if coverage["undated_records"] != 0:
        raise RuntimeError("authoritative sponsorship coverage contains undated records")
    if coverage["missing_provenance_records"] != 0:
        raise RuntimeError("authoritative sponsorship coverage contains incomplete provenance")
    if coverage["authoritative_records"] != coverage["cosponsor_records"]:
        raise RuntimeError("not every eligible cosponsor record is GovInfo-authoritative")
    if coverage["invalid_chronology_records"] != 0:
        raise RuntimeError("authoritative sponsorship data contains invalid chronology")
    if coverage["primary_records"] == 0:
        raise RuntimeError("backfill has no primary sponsor records to verify")
    if coverage["primary_authoritative_records"] != coverage["primary_records"]:
        raise RuntimeError("not every eligible primary sponsor is GovInfo-authoritative")
    if coverage["primary_missing_provenance_records"] != 0:
        raise RuntimeError("authoritative primary sponsorship contains incomplete provenance")
    if coverage["primary_undated_records"] != 0:
        raise RuntimeError("authoritative primary sponsorship contains undated records")
    if coverage["bills_with_multiple_primaries"] != 0:
        raise RuntimeError("eligible bills contain multiple primary sponsors")
    if (
        coverage["bills_with_primary"] != coverage["eligible_local_bills"]
        or coverage["bills_with_exactly_one_primary"] != coverage["eligible_local_bills"]
    ):
        raise RuntimeError("not every eligible local bill has exactly one primary sponsor")


def _load_archive_digest_pins(
    path: Path, *, congress: int, bill_types: tuple[str, ...]
) -> dict[str, str]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        backfill = payload["backfill"]
        archives = backfill["source_archives"]
    except (OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise ValueError("archive manifest is unavailable or malformed") from exc
    if backfill.get("congress") != congress:
        raise ValueError("archive manifest congress differs from the requested backfill")
    pins = {
        str(archive["bill_type"]): str(archive["sha256"])
        for archive in archives
        if isinstance(archive, dict)
    }
    if set(pins) != set(bill_types) or any(len(digest) != 64 for digest in pins.values()):
        raise ValueError("archive manifest does not pin the complete requested source set")
    return pins


async def run(
    congress: int,
    bill_types: tuple[str, ...],
    *,
    archive_manifest: Path = DEFAULT_ARCHIVE_MANIFEST,
) -> dict:
    if bill_types != tuple(BILL_TYPES):
        raise ValueError(
            "canonical sponsorship backfill requires every BILL_TYPES archive in order"
        )
    archive_digests = _load_archive_digest_pins(
        archive_manifest,
        congress=congress,
        bill_types=bill_types,
    )
    async with async_session_factory() as session:
        ingester = GovInfoIngester(session, congress=congress)
        try:
            backfill = await ingester.backfill_sponsorship_temporal_from_bulk_zip(
                bill_types,
                expected_archive_sha256=archive_digests,
            )
            row = (
                (await session.execute(_COVERAGE_SQL, {"session_id": f"us-{congress}"}))
                .mappings()
                .one()
            )
            coverage = dict(row)
            eligibility = (
                await session.execute(
                    text(
                        """
                        SELECT
                            count(*) FILTER (WHERE identifier ~ '^[A-Z]+[0-9]+$'),
                            count(*) FILTER (WHERE identifier !~ '^[A-Z]+[0-9]+$'),
                            (
                                SELECT count(*)
                                FROM sponsorships AS sp
                                JOIN bills AS inner_bill ON inner_bill.id = sp.bill_id
                                WHERE inner_bill.session_id = :session_id
                                  AND inner_bill.identifier !~ '^[A-Z]+[0-9]+$'
                                  AND sp.classification IN ('cosponsor', 'original-cosponsor')
                            )
                        FROM bills
                        WHERE session_id = :session_id
                        """
                    ),
                    {"session_id": f"us-{congress}"},
                )
            ).one()
            coverage["eligible_local_bills"] = eligibility[0]
            coverage["ineligible_local_bills"] = eligibility[1]
            coverage["ineligible_cosponsor_records"] = eligibility[2]
            _validate_authoritative_coverage(backfill, coverage, bill_types)
            coverage["dated_fraction"] = round(
                coverage["dated_records"] / coverage["cosponsor_records"], 6
            )
            backfill["duplicate_source_records_collapsed"] = (
                backfill["cosponsor_source_records"] - coverage["authoritative_records"]
            )
            report = {
                "schema_version": "federal-sponsorship-temporal-backfill/v1",
                "backfill": backfill,
                "coverage": coverage,
            }
            canonical = json.dumps(report, sort_keys=True, separators=(",", ":"))
            report["report_sha256"] = content_hash(canonical)
            await session.commit()
            return report
        except Exception:
            await session.rollback()
            raise
        finally:
            await ingester.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--congress", type=int, default=118)
    parser.add_argument(
        "--types",
        default=",".join(BILL_TYPES),
        help="Comma-separated federal bill types",
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--archive-manifest",
        type=Path,
        default=DEFAULT_ARCHIVE_MANIFEST,
        help="Previously approved report whose source archive digests must match before mutation",
    )
    args = parser.parse_args()
    bill_types = tuple(item.strip().lower() for item in args.types.split(",") if item.strip())
    report = asyncio.run(run(args.congress, bill_types, archive_manifest=args.archive_manifest))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["coverage"], sort_keys=True))


if __name__ == "__main__":
    main()
