from __future__ import annotations

import json
import zipfile
from pathlib import Path

from lab.qualification.canonical import canonical_json_bytes
from lab.qualification.u8b_selection_recertification_v3 import V3_ARCHIVE_PATH
from lab.qualification.u8b_v3_support_reconstruction_correction import (
    SPEC_PATH,
    SourceSnapshotCursor,
    V3SupportReconstructionCorrection,
    build_support_reconstruction_correction,
)

REPO = Path(__file__).resolve().parents[2]


def test_source_snapshot_cursor_replays_fixed_and_party_authorities() -> None:
    with zipfile.ZipFile(REPO / V3_ARCHIVE_PATH) as archive:
        rows = [json.loads(line) for line in archive.read("source_snapshot.jsonl").splitlines()]
    cursor = SourceSnapshotCursor(rows)
    cursor.execute(
        'SELECT vr.person_id, p.name, p.party, vr.vote_event_id, vr."option", '
        "ve.result, ve.yes_count, ve.no_count, ve.motion_text, ve.vote_date "
        "FROM vote_records vr JOIN vote_events ve ON ve.id=vr.vote_event_id "
        "JOIN bills b ON b.id=ve.bill_id JOIN sessions s ON s.id=b.session_id "
        "JOIN people p ON p.id=vr.person_id WHERE s.identifier=%s AND ve.chamber=%s "
        "ORDER BY vr.person_id, vr.vote_event_id",
        ("117", "house"),
    )
    assert len(cursor.fetchall()) == 412513
    cursor.execute("WITH snapshot_party AS ( SELECT 1 ) SELECT 1")
    assert len(cursor.fetchall()) == 164


def test_support_reconstruction_correction_is_exact_and_artifact_immutable() -> None:
    stored = REPO / SPEC_PATH
    record = build_support_reconstruction_correction(REPO)
    assert stored.read_bytes() == canonical_json_bytes(record)
    assert V3SupportReconstructionCorrection.model_validate_json(stored.read_bytes()) == record
    assert record.exact_support_core_comparison_required is True
    assert record.canonical_fixed_family_construction_rederived is True
    assert record.artifact_rebuilt is False
    assert record.selection_changed is False
