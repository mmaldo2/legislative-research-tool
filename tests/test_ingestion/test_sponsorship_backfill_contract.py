import importlib.util
import json
from copy import deepcopy
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from scripts.backfill_sponsorship_dates import _validate_authoritative_coverage, run
from src.ingestion.govinfo import BILL_TYPES
from src.ingestion.normalizer import content_hash

FIXTURE = Path("lab/eval_v2/fixtures/federal_sponsorship_temporal_backfill_118_v1.json")


@pytest.fixture
def complete_backfill() -> dict[str, object]:
    return {
        "zip_files": len(BILL_TYPES),
        "xml_records": 10,
        "matched_bills": 10,
        "unmatched_bills": 0,
    }


@pytest.fixture
def complete_coverage() -> dict[str, object]:
    return {
        "eligible_local_bills": 10,
        "cosponsor_records": 25,
        "dated_records": 25,
        "undated_records": 0,
        "authoritative_records": 25,
        "missing_provenance_records": 0,
        "invalid_chronology_records": 0,
        "primary_records": 10,
        "primary_authoritative_records": 10,
        "primary_missing_provenance_records": 0,
        "primary_undated_records": 0,
        "bills_with_primary": 10,
        "bills_with_exactly_one_primary": 10,
        "bills_with_multiple_primaries": 0,
    }


def test_complete_authoritative_coverage_is_accepted(complete_backfill, complete_coverage):
    _validate_authoritative_coverage(complete_backfill, complete_coverage, tuple(BILL_TYPES))


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("undated_records", 1, "undated"),
        ("missing_provenance_records", 1, "provenance"),
        ("authoritative_records", 24, "GovInfo-authoritative"),
        ("invalid_chronology_records", 1, "chronology"),
        ("primary_authoritative_records", 9, "primary sponsor is GovInfo-authoritative"),
        ("primary_missing_provenance_records", 1, "primary sponsorship.*provenance"),
        ("primary_undated_records", 1, "primary sponsorship.*undated"),
        ("bills_with_multiple_primaries", 1, "multiple primary sponsors"),
        ("bills_with_exactly_one_primary", 9, "exactly one primary sponsor"),
    ],
)
def test_incomplete_coverage_fails_closed(
    complete_backfill, complete_coverage, field, value, message
):
    coverage = deepcopy(complete_coverage)
    coverage[field] = value

    with pytest.raises(RuntimeError, match=message):
        _validate_authoritative_coverage(complete_backfill, coverage, tuple(BILL_TYPES))


def test_partial_source_archive_selection_is_rejected(complete_backfill, complete_coverage):
    with pytest.raises(ValueError, match="every BILL_TYPES archive"):
        _validate_authoritative_coverage(complete_backfill, complete_coverage, ("hr",))


async def test_partial_source_selection_is_rejected_before_database_or_network_access():
    with patch("scripts.backfill_sponsorship_dates.async_session_factory") as session_factory:
        with pytest.raises(ValueError, match="every BILL_TYPES archive"):
            await run(118, ("hr",))

    session_factory.assert_not_called()


def test_unmatched_or_missing_eligible_bills_fail_closed(complete_backfill, complete_coverage):
    backfill = deepcopy(complete_backfill)
    backfill["unmatched_bills"] = 1
    with pytest.raises(RuntimeError, match="unmatched eligible bills"):
        _validate_authoritative_coverage(backfill, complete_coverage, tuple(BILL_TYPES))

    backfill = deepcopy(complete_backfill)
    coverage = deepcopy(complete_coverage)
    coverage["eligible_local_bills"] = 11
    with pytest.raises(RuntimeError, match="every eligible local bill"):
        _validate_authoritative_coverage(backfill, coverage, tuple(BILL_TYPES))


def test_migration_downgrade_refuses_to_delete_episode_history(monkeypatch):
    migration_path = (
        Path(__file__).parents[2]
        / "migrations"
        / "versions"
        / "015_add_sponsorship_temporal_fields.py"
    )
    spec = importlib.util.spec_from_file_location("migration_015", migration_path)
    assert spec and spec.loader
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    mock_op = MagicMock()
    monkeypatch.setattr(migration, "op", mock_op)

    migration.downgrade()

    guard_sql = mock_op.execute.call_args_list[0].args[0]
    assert "RAISE EXCEPTION" in guard_sql
    assert "episode <> 0" in guard_sql
    assert all(
        f"{column} IS NOT NULL" in guard_sql
        for column in (
            "sponsorship_date",
            "sponsorship_withdrawn_date",
            "is_original_cosponsor",
            "source_name",
            "source_url",
            "source_retrieved_at",
        )
    )
    assert all(
        "DELETE FROM sponsorships" not in call.args[0] for call in mock_op.execute.call_args_list
    )


def test_checked_in_backfill_report_is_complete_and_digest_pinned():
    report = json.loads(FIXTURE.read_text(encoding="utf-8"))
    expected_digest = report.pop("report_sha256")

    canonical = json.dumps(report, sort_keys=True, separators=(",", ":"))
    assert content_hash(canonical) == expected_digest
    assert expected_digest == "9cf303ca7b55ac2c78547d51dbd9bd656acbb6af6e04bd84bacd1b438c8c9931"
    assert report["backfill"]["matched_bills"] == 19_315
    assert report["backfill"]["unmatched_bills"] == 0
    assert report["coverage"]["eligible_local_bills"] == 19_315
    assert report["coverage"]["cosponsor_records"] == 206_519
    assert report["coverage"]["dated_records"] == 206_519
    assert report["coverage"]["authoritative_records"] == 206_519
    assert report["coverage"]["missing_provenance_records"] == 0
