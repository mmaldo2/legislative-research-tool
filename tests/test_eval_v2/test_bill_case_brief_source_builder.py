import hashlib
import json
import zipfile
from datetime import date
from pathlib import Path

import pytest

from lab.eval_v2.bill_case_brief import EvidenceType, records_at_cutoff
from lab.eval_v2.bill_case_brief_source import (
    ArchiveMemberPin,
    BillStatusArchivePin,
    SourceBuildSpec,
    VoteInventoryPin,
    VoteXmlPin,
    build_source_bundle,
    vote_inventory_sha256,
)
from scripts.build_bill_case_brief_source import RepositoryGate, build_and_publish


def _bill_xml(
    *,
    sponsor_date: str = "2023-01-03",
    cosponsor_date: str = "2023-01-04",
    withdrawal_date: str = "2023-02-01",
    second_sponsor: bool = False,
) -> bytes:
    extra_sponsor = (
        "<item><bioguideId>P000002</bioguideId>"
        f"<sponsorshipDate>{sponsor_date}</sponsorshipDate></item>"
        if second_sponsor
        else ""
    )
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<billStatus><bill>
  <congress>118</congress><type>hr</type><number>1</number>
  <introducedDate>2023-01-03</introducedDate>
  <actions>
    <item><actionDate>2023-01-03</actionDate><text>Introduced in House</text></item>
    <item><actionDate>2023-01-10</actionDate><text>On passage Passed by voice vote.</text>
      <sourceSystem><code>2</code><name>House floor actions</name></sourceSystem></item>
  </actions>
  <sponsors><item><bioguideId>P000001</bioguideId>
    <sponsorshipDate>{sponsor_date}</sponsorshipDate></item>{extra_sponsor}</sponsors>
  <cosponsors><item><bioguideId>C000001</bioguideId>
    <sponsorshipDate>{cosponsor_date}</sponsorshipDate>
    <sponsorshipWithdrawnDate>{withdrawal_date}</sponsorshipWithdrawnDate>
    <isOriginalCosponsor>false</isOriginalCosponsor></item></cosponsors>
</bill></billStatus>""".encode()


def _resolution_xml_without_explicit_sponsor_date() -> bytes:
    return _bill_xml(sponsor_date="").replace(
        b"Introduced in House",
        b"Submitted in House",
    )


def _house_vote_xml(*, second_vote: str = "Nay", legis_num: str = "H R 1") -> bytes:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rollcall-vote>
  <vote-metadata>
    <congress>118</congress><session>1st</session><rollcall-num>7</rollcall-num>
    <legis-num>{legis_num}</legis-num><vote-question>On Passage</vote-question>
    <vote-type>YEA-AND-NAY</vote-type><vote-result>Passed</vote-result>
    <action-date>10-Jan-2023</action-date>
    <vote-totals><totals-by-vote><yea-total>1</yea-total><nay-total>1</nay-total>
      <present-total>0</present-total><not-voting-total>0</not-voting-total>
    </totals-by-vote></vote-totals>
  </vote-metadata>
  <vote-data>
    <recorded-vote><legislator name-id="P000001" party="D"/><vote>Yea</vote></recorded-vote>
    <recorded-vote><legislator name-id="P000002" party="R"/>
      <vote>{second_vote}</vote></recorded-vote>
  </vote-data>
</rollcall-vote>""".encode()


def _write_sources(
    root: Path,
    *,
    bill_xml: bytes | None = None,
    vote_xml: bytes | None = None,
) -> SourceBuildSpec:
    bill_xml = bill_xml or _bill_xml()
    vote_xml = vote_xml or _house_vote_xml()
    archive = root / "BILLSTATUS-118-hr.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zipped:
        zipped.writestr("BILLSTATUS-118-hr1.xml", bill_xml)
    vote = root / "house" / "roll007.xml"
    vote.parent.mkdir()
    vote.write_bytes(vote_xml)
    (root / "senate").mkdir()
    vote_files = (
        VoteXmlPin(
            path="house/roll007.xml",
            bytes=vote.stat().st_size,
            sha256=hashlib.sha256(vote.read_bytes()).hexdigest(),
            chamber="house",
        ),
    )
    return SourceBuildSpec(
        congress=118,
        billstatus_archives=(
            BillStatusArchivePin(
                path=archive.name,
                bytes=archive.stat().st_size,
                sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),
                bill_type="hr",
                members=(
                    ArchiveMemberPin(
                        path="BILLSTATUS-118-hr1.xml",
                        bytes=len(bill_xml),
                        sha256=hashlib.sha256(bill_xml).hexdigest(),
                    ),
                ),
            ),
        ),
        vote_files=vote_files,
        vote_inventory=VoteInventoryPin(
            house_root="house",
            senate_root="senate",
            house_count=1,
            senate_count=0,
            members_sha256=vote_inventory_sha256(vote_files),
        ),
    )


def _build(root: Path, spec: SourceBuildSpec):
    return build_source_bundle(
        source_root=root,
        spec=spec,
        foundation_revision="foundation-commit",
        expected_foundation_revision="foundation-commit",
        foundation_clean=True,
        migration_head="015_sponsorship_temporal",
        expected_migration_head="015_sponsorship_temporal",
    )


def test_source_build_spec_dict_is_json_round_trip_stable(tmp_path: Path):
    source_input = _write_sources(tmp_path).to_dict()

    assert json.loads(json.dumps(source_input)) == source_input


def test_build_is_deterministic_and_links_vote_to_bill(tmp_path: Path):
    spec = _write_sources(tmp_path)

    first = _build(tmp_path, spec)
    second = _build(tmp_path, spec)

    assert first.source_manifest == second.source_manifest
    assert first.construction_pool == second.construction_pool
    assert [row.record_id for row in first.records] == [row.record_id for row in second.records]
    vote = next(row for row in first.records if row.record_type is EvidenceType.VOTE)
    passage = next(
        row
        for row in first.records
        if row.record_type is EvidenceType.ACTION and "On passage" in row.payload["description"]
    )
    assert vote.bill_id in first.bill_identities
    assert vote.payload["vote_event_id"] == "us-house-118-2023-0007"
    assert vote.payload["tallies"] == {"nay": 1, "not_voting": 0, "present": 0, "yea": 1}
    assert passage.payload["chamber"] == "house"
    assert len(first.source_manifest["logical_members_sha256"]) == 64


def test_sponsorship_is_atomized_before_cutoff(tmp_path: Path):
    spec = _write_sources(tmp_path)
    bundle = _build(tmp_path, spec)
    bill_id = next(iter(bundle.bill_identities))

    early = records_at_cutoff(bundle.records, bill_id=bill_id, cutoff=date(2023, 1, 31))
    assert EvidenceType.COSPONSOR_ADD in {row.record_type for row in early}
    assert EvidenceType.COSPONSOR_WITHDRAW not in {row.record_type for row in early}
    assert all(row.source.locator and row.source.member_sha256 for row in bundle.records)


def test_tampered_file_and_unknown_vote_fail_closed(tmp_path: Path):
    spec = _write_sources(tmp_path)
    (tmp_path / "house" / "roll007.xml").write_bytes(_house_vote_xml(second_vote="Maybe"))

    with pytest.raises(ValueError, match="(?:size|digest) mismatch"):
        _build(tmp_path, spec)

    changed = tmp_path / "house" / "roll007.xml"
    spec = SourceBuildSpec(
        congress=spec.congress,
        billstatus_archives=spec.billstatus_archives,
        vote_files=(
            VoteXmlPin(
                path="house/roll007.xml",
                bytes=changed.stat().st_size,
                sha256=hashlib.sha256(changed.read_bytes()).hexdigest(),
                chamber="house",
            ),
        ),
        vote_inventory=VoteInventoryPin(
            house_root="house",
            senate_root="senate",
            house_count=1,
            senate_count=0,
            members_sha256=vote_inventory_sha256(
                (
                    VoteXmlPin(
                        path="house/roll007.xml",
                        bytes=changed.stat().st_size,
                        sha256=hashlib.sha256(changed.read_bytes()).hexdigest(),
                        chamber="house",
                    ),
                )
            ),
        ),
    )
    with pytest.raises(ValueError, match="unknown vote option"):
        _build(tmp_path, spec)


def test_member_digest_is_checked_after_archive_digest(tmp_path: Path):
    spec = _write_sources(tmp_path)
    archive = spec.billstatus_archives[0]
    bad_archive = BillStatusArchivePin(
        path=archive.path,
        bytes=archive.bytes,
        sha256=archive.sha256,
        bill_type=archive.bill_type,
        members=(
            ArchiveMemberPin(
                path="BILLSTATUS-118-hr1.xml",
                bytes=archive.members[0].bytes,
                sha256="0" * 64,
            ),
        ),
    )
    with pytest.raises(ValueError, match="member digest mismatch"):
        _build(
            tmp_path,
            SourceBuildSpec(
                congress=spec.congress,
                billstatus_archives=(bad_archive,),
                vote_files=spec.vote_files,
                vote_inventory=spec.vote_inventory,
            ),
        )


@pytest.mark.parametrize("mutation", ["missing", "extra"])
def test_vote_inventory_rejects_partial_or_extra_custody(tmp_path: Path, mutation: str):
    spec = _write_sources(tmp_path)
    if mutation == "missing":
        (tmp_path / "house" / "roll007.xml").unlink()
    else:
        (tmp_path / "house" / "roll008.xml").write_bytes(_house_vote_xml())

    with pytest.raises(ValueError, match="vote inventory membership mismatch"):
        _build(tmp_path, spec)


@pytest.mark.parametrize(
    ("bill_xml", "message"),
    [
        (_bill_xml(sponsor_date="2023-01-04"), "not bound to introduction"),
        (_bill_xml(second_sponsor=True), "primary sponsor is not unique"),
        (
            _bill_xml(cosponsor_date="2023-02-01", withdrawal_date="2023-02-01"),
            "same-day sponsorship state",
        ),
    ],
)
def test_primary_and_ambiguous_sponsorship_constraints(
    tmp_path: Path, bill_xml: bytes, message: str
):
    spec = _write_sources(tmp_path, bill_xml=bill_xml)

    bundle = _build(tmp_path, spec)

    assert bundle.bill_identities == {}
    assert message in bundle.source_manifest["candidate_rejections"][0]["reason"]


def test_unique_primary_without_explicit_date_is_bound_by_introduction_action(
    tmp_path: Path,
):
    spec = _write_sources(tmp_path, bill_xml=_bill_xml(sponsor_date=""))

    bundle = _build(tmp_path, spec)

    primary = next(row for row in bundle.records if row.record_type is EvidenceType.PRIMARY_SPONSOR)
    assert primary.effective_date == date(2023, 1, 3)


def test_resolution_submission_action_can_bind_unique_primary_identity(tmp_path: Path):
    spec = _write_sources(
        tmp_path,
        bill_xml=_resolution_xml_without_explicit_sponsor_date(),
    )

    bundle = _build(tmp_path, spec)

    assert any(row.record_type is EvidenceType.PRIMARY_SPONSOR for row in bundle.records)


def test_procedural_vote_is_ignored_but_retained_in_source_manifest(tmp_path: Path):
    spec = _write_sources(tmp_path, vote_xml=_house_vote_xml(legis_num="QUORUM"))
    bundle = _build(tmp_path, spec)

    assert not any(row.record_type is EvidenceType.VOTE for row in bundle.records)
    assert any(
        row["authority"] == "clerk-house-rollcall" for row in bundle.source_manifest["members"]
    )


def test_failed_repository_gate_writes_nothing(tmp_path: Path):
    source_root = tmp_path / "source"
    source_root.mkdir()
    spec = _write_sources(source_root)
    input_manifest = tmp_path / "input.json"
    input_manifest.write_text(json.dumps(spec.to_dict()), encoding="utf-8")
    destination = tmp_path / "published"

    with pytest.raises(ValueError, match="uncommitted"):
        build_and_publish(
            repo_root=tmp_path,
            source_root=source_root,
            input_manifest=input_manifest,
            output_dir=destination,
            expected_foundation_revision="foundation-commit",
            expected_migration_head="015_sponsorship_temporal",
            repository_gate=RepositoryGate(
                foundation_revision="foundation-commit",
                foundation_clean=False,
                migration_head="015_sponsorship_temporal",
            ),
        )

    assert not destination.exists()
    assert not list(tmp_path.glob(".published.tmp-*"))
