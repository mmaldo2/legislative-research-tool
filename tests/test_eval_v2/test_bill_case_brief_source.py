import hashlib
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from lab.eval_v2.bill_case_brief import (
    ArchivePin,
    EvidenceRecord,
    EvidenceType,
    HistoricalStage,
    SourceBinding,
    admit_records,
    atomize_sponsorship_episode,
    build_construction_pool,
    logical_members_sha256,
    records_at_cutoff,
    reduce_historical_status,
    sponsorship_state_at_cutoff,
    verify_source_custody,
)


def _source(locator: str = "billStatus/actions/item[1]") -> SourceBinding:
    return SourceBinding(
        authority="govinfo-billstatus",
        archive_sha256="a" * 64,
        member_path="BILLSTATUS-118-hr123.xml",
        member_sha256="b" * 64,
        locator=locator,
    )


def _action(day: str, order: int, description: str) -> EvidenceRecord:
    return EvidenceRecord.create(
        record_type=EvidenceType.ACTION,
        bill_id="us-118-hr123",
        effective_date=date.fromisoformat(day),
        action_order=order,
        payload={"description": description, "chamber": "house"},
        source=_source(f"actions/{order}"),
    )


def test_record_ids_are_content_addressed_and_ignore_packaging_metadata():
    left = _action("2023-01-03", 0, "Introduced in House")
    right = EvidenceRecord.create(
        record_type=EvidenceType.ACTION,
        bill_id=left.bill_id,
        effective_date=left.effective_date,
        action_order=0,
        payload={"chamber": "house", "description": "Introduced in House"},
        source=_source("actions/0"),
    )

    assert left.record_id == right.record_id
    assert left.record_id.startswith("bcb1_")


def test_atomization_hides_a_future_withdrawal_and_preserves_repeated_episodes():
    first = atomize_sponsorship_episode(
        bill_id="us-118-hr123",
        person_id="P1",
        classification="cosponsor",
        episode=0,
        sponsorship_date=date(2023, 1, 4),
        withdrawn_date=date(2023, 2, 1),
        is_original_cosponsor=False,
        source=_source("cosponsors/P1/0"),
    )
    second = atomize_sponsorship_episode(
        bill_id="us-118-hr123",
        person_id="P1",
        classification="cosponsor",
        episode=1,
        sponsorship_date=date(2023, 3, 1),
        withdrawn_date=None,
        is_original_cosponsor=False,
        source=_source("cosponsors/P1/1"),
    )

    early = records_at_cutoff(
        first + second,
        bill_id="us-118-hr123",
        cutoff=date(2023, 1, 31),
    )
    assert [row.record_type for row in early] == [EvidenceType.COSPONSOR_ADD]
    late = records_at_cutoff(
        first + second,
        bill_id="us-118-hr123",
        cutoff=date(2023, 3, 1),
    )
    assert {row.record_type for row in late} == {
        EvidenceType.COSPONSOR_ADD,
        EvidenceType.COSPONSOR_WITHDRAW,
        EvidenceType.COSPONSOR_RESPONSOR,
    }


def test_same_day_add_and_withdraw_fails_without_cross_type_ordering():
    primary = atomize_sponsorship_episode(
        bill_id="us-118-hr123",
        person_id="P0",
        classification="primary",
        episode=0,
        sponsorship_date=date(2023, 1, 3),
        withdrawn_date=None,
        is_original_cosponsor=None,
        source=_source("sponsor/P0"),
    )
    cosponsor = atomize_sponsorship_episode(
        bill_id="us-118-hr123",
        person_id="P1",
        classification="cosponsor",
        episode=0,
        sponsorship_date=date(2023, 1, 4),
        withdrawn_date=date(2023, 1, 4),
        is_original_cosponsor=False,
        source=_source("cosponsors/P1/0"),
    )

    with pytest.raises(ValueError, match="same-day sponsorship state"):
        sponsorship_state_at_cutoff(
            primary + cosponsor,
            bill_id="us-118-hr123",
            cutoff=date(2023, 1, 4),
        )


def test_exact_duplicate_collapses_but_content_id_collision_fails():
    record = _action("2023-01-03", 0, "Introduced in House")
    assert admit_records([record, record]) == (record,)

    collision = replace(record, payload={"description": "Different"})
    with pytest.raises(ValueError, match="conflicting payload"):
        admit_records([record, collision])


def test_status_reducer_uses_explicit_partial_order_and_rejects_conflicts():
    actions = (
        _action("2023-01-03", 0, "Introduced in House"),
        _action("2023-01-04", 1, "Referred to the Committee on Rules"),
        _action("2023-02-01", 2, "Passed House"),
    )
    assert (
        reduce_historical_status(actions, identifier="HR123", cutoff=date(2023, 2, 1))
        is HistoricalStage.PASSED_ORIGIN
    )

    conflicting = actions + (
        _action("2023-02-02", 3, "Vetoed by President"),
        _action("2023-02-03", 4, "Became Public Law No: 118-1"),
    )
    with pytest.raises(ValueError, match="conflicting maximal stages"):
        reduce_historical_status(
            conflicting,
            identifier="HR123",
            cutoff=date(2023, 2, 3),
        )


def test_unmapped_material_action_fails_closed():
    with pytest.raises(ValueError, match="unmapped material action"):
        reduce_historical_status(
            (_action("2023-01-03", 0, "Passage ritual completed in House"),),
            identifier="HR123",
            cutoff=date(2023, 1, 3),
        )


def test_status_reducer_distinguishes_committee_progress_from_procedural_housekeeping():
    introduced = _action("2023-01-03", 0, "Introduced in House")
    reconsider = _action(
        "2023-01-04",
        1,
        "Motion to reconsider laid on the table Agreed to without objection.",
    )
    assert (
        reduce_historical_status(
            (introduced, reconsider),
            identifier="HR123",
            cutoff=date(2023, 1, 4),
        )
        is HistoricalStage.INTRODUCED
    )

    ordered_report = _action(
        "2023-01-05",
        2,
        "Ordered to be Reported (Amended) by Voice Vote.",
    )
    assert (
        reduce_historical_status(
            (introduced, ordered_report),
            identifier="HR123",
            cutoff=date(2023, 1, 5),
        )
        is HistoricalStage.IN_COMMITTEE
    )


@pytest.mark.parametrize(
    "description",
    (
        "At the conclusion of debate, the chair put the question on the motion to "
        "suspend the rules. The point of no quorum was considered as withdrawn.",
        "Motion to discharge Senate Committee on Foreign Relations rejected by Yea-Nay Vote.",
        "Motion to proceed to consideration of measure rejected in Senate by Yea-Nay Vote.",
        "Rule H. Res. 680 failed passage of House.",
        "Rules Committee Resolution H. Res. 199 Reported to House.",
    ),
)
def test_procedural_or_foreign_rule_actions_do_not_change_the_measure_stage(description: str):
    introduced = _action("2023-01-03", 0, "Introduced in House")
    procedural = _action("2023-01-04", 1, description)

    assert (
        reduce_historical_status(
            (introduced, procedural),
            identifier="HR123",
            cutoff=date(2023, 1, 4),
        )
        is HistoricalStage.INTRODUCED
    )


def test_failure_and_withdrawal_apply_only_to_the_measure_itself():
    introduced = _action("2023-01-03", 0, "Introduced in House")
    failed = _action("2023-01-04", 1, "On passage Failed by the Yeas and Nays: 200 - 220.")
    withdrawn = _action("2023-01-04", 1, "The bill was withdrawn from consideration.")

    assert (
        reduce_historical_status((introduced, failed), identifier="HR123", cutoff=date(2023, 1, 4))
        is HistoricalStage.FAILED
    )
    assert (
        reduce_historical_status(
            (introduced, withdrawn), identifier="HR123", cutoff=date(2023, 1, 4)
        )
        is HistoricalStage.WITHDRAWN
    )


def test_logical_source_digest_depends_on_member_paths_and_uncompressed_bytes():
    members = {"b.jsonl": b"two\n", "a.jsonl": b"one\n"}
    reordered = dict(reversed(list(members.items())))
    renamed = {"c.jsonl": b"one\n", "b.jsonl": b"two\n"}

    assert logical_members_sha256(members) == logical_members_sha256(reordered)
    assert logical_members_sha256(members) != logical_members_sha256(renamed)


def test_custody_gate_checks_revision_migration_and_archive_before_pool(tmp_path: Path):
    archive = tmp_path / "BILLSTATUS-118-hr.zip"
    archive.write_bytes(b"pinned archive")
    pin = ArchivePin(
        path=archive.name,
        bytes=archive.stat().st_size,
        sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),
    )
    receipt = verify_source_custody(
        archive_root=tmp_path,
        archives=[pin],
        foundation_revision="abc123",
        expected_foundation_revision="abc123",
        foundation_clean=True,
        migration_head="015_sponsorship_temporal",
        expected_migration_head="015_sponsorship_temporal",
        extraction_mode="archive-only",
    )
    pool = build_construction_pool(
        custody=receipt,
        records=[_action("2023-01-03", 0, "Introduced in House")],
        bill_identities={
            "us-118-hr123": {
                "bill_id": "us-118-hr123",
                "jurisdiction_id": "us",
                "session_id": "us-118",
                "identifier": "HR123",
                "introduced_date": "2023-01-03",
            }
        },
    )
    assert pool["source_custody"]["foundation_revision"] == "abc123"
    assert len(pool["construction_pool_sha256"]) == 64

    with pytest.raises(ValueError, match="uncommitted"):
        verify_source_custody(
            archive_root=tmp_path,
            archives=[pin],
            foundation_revision="abc123",
            expected_foundation_revision="abc123",
            foundation_clean=False,
            migration_head="015_sponsorship_temporal",
            expected_migration_head="015_sponsorship_temporal",
            extraction_mode="archive-only",
        )


def test_construction_pool_rejects_current_or_undated_bill_fields(tmp_path: Path):
    archive = tmp_path / "source.zip"
    archive.write_bytes(b"x")
    receipt = verify_source_custody(
        archive_root=tmp_path,
        archives=[
            ArchivePin(
                path="source.zip",
                bytes=1,
                sha256=hashlib.sha256(b"x").hexdigest(),
            )
        ],
        foundation_revision="abc",
        expected_foundation_revision="abc",
        foundation_clean=True,
        migration_head="015_sponsorship_temporal",
        expected_migration_head="015_sponsorship_temporal",
        extraction_mode="archive-only",
    )
    with pytest.raises(ValueError, match="undated/current"):
        build_construction_pool(
            custody=receipt,
            records=[_action("2023-01-03", 0, "Introduced in House")],
            bill_identities={
                "us-118-hr123": {
                    "bill_id": "us-118-hr123",
                    "jurisdiction_id": "us",
                    "session_id": "us-118",
                    "identifier": "HR123",
                    "introduced_date": "2023-01-03",
                    "current_status": "enacted",
                }
            },
        )
