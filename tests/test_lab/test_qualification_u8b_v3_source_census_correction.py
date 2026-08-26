from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from lab.qualification.canonical import canonical_json_bytes
from lab.qualification.u8b_selection_recertification_v3 import (
    FROZEN_DATABASE_SNAPSHOT,
    V3_ARCHIVE_PATH,
)
from lab.qualification.u8b_v3_source_census_correction import (
    SPEC_PATH,
    V3SourceCensusCorrection,
    build_source_census_correction,
    support_source_snapshot,
)

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def source_rows() -> list[dict[str, object]]:
    with zipfile.ZipFile(REPO / V3_ARCHIVE_PATH) as archive:
        return [json.loads(line) for line in archive.read("source_snapshot.jsonl").splitlines()]


def test_archive_source_exactly_matches_frozen_database_snapshot(source_rows) -> None:
    assert support_source_snapshot(source_rows) == FROZEN_DATABASE_SNAPSHOT


@pytest.mark.parametrize(
    ("source_type", "field", "replacement"),
    [
        ("bill_linked_house_vote", "option", "mutated-option"),
        ("party_at_vote_candidate_fact", "asof_party", "mutated-party"),
        ("people_universe", "name", "mutated-name"),
        ("vote_event_universe", "vote_event_id", "mutated-event"),
    ],
)
def test_each_support_source_detects_omission_and_substitution(
    source_rows, source_type: str, field: str, replacement: str
) -> None:
    def differs(rows) -> bool:
        try:
            return support_source_snapshot(rows) != FROZEN_DATABASE_SNAPSHOT
        except ValueError:
            return True

    index = next(
        index for index, row in enumerate(source_rows) if row["source_type"] == source_type
    )
    omitted = source_rows[:index] + source_rows[index + 1 :]
    assert differs(omitted)
    substituted = list(source_rows)
    substituted[index] = {**substituted[index], field: replacement}
    assert differs(substituted)


def test_source_census_correction_is_exact_and_immutable() -> None:
    stored = REPO / SPEC_PATH
    record = build_source_census_correction(REPO)
    assert stored.read_bytes() == canonical_json_bytes(record)
    assert V3SourceCensusCorrection.model_validate_json(stored.read_bytes()) == record
    assert record.source_census_rederived_exactly is True
    assert record.artifact_rebuilt is False
    assert record.selection_changed is False
