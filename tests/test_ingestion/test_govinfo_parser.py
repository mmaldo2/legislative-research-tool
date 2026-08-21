"""Tests for GovInfo XML parsing (no network calls)."""

import io
import zipfile
from datetime import UTC, date, datetime
from unittest.mock import AsyncMock, MagicMock

import defusedxml.ElementTree as SafeET
import pytest

from src.ingestion.govinfo import (
    BILL_TYPES,
    CONGRESS_DATES,
    STATUS_PRECEDENCE,
    BulkBillStatusRecord,
    GovInfoIngester,
    SponsorshipProvenance,
    _bill_sponsor_elements,
    _dedupe_sponsorship_values,
    _extract_json_cosponsor_values,
    _iter_billstatus_zip_records,
    _parse_bill_type_number,
)
from src.ingestion.normalizer import normalize_bill_status, normalize_identifier


class TestBillStatusXmlParsing:
    """Test parsing of BILLSTATUS XML documents."""

    def test_parse_basic_bill(self, sample_bill_xml):
        root = SafeET.fromstring(sample_bill_xml)
        bill_el = root.find(".//bill")

        assert bill_el is not None
        assert bill_el.findtext("billNumber") == "1234"
        assert bill_el.findtext("billType") == "hr"
        assert bill_el.findtext("title") == "Consumer Data Privacy Act of 2025"

    def test_extract_subjects(self, sample_bill_xml):
        root = SafeET.fromstring(sample_bill_xml)
        subjects = [s.text for s in root.findall(".//legislativeSubjects/item/name") if s.text]
        assert "Right of privacy" in subjects
        assert "Consumer protection" in subjects

    def test_extract_actions(self, sample_bill_xml):
        root = SafeET.fromstring(sample_bill_xml)
        actions = []
        for action_el in root.findall(".//actions/item"):
            action_date = action_el.findtext("actionDate")
            action_text = action_el.findtext("text")
            if action_date and action_text:
                actions.append({"date": action_date, "text": action_text})

        assert len(actions) == 2
        assert actions[0]["text"] == "Introduced in House"
        assert actions[1]["date"] == "2025-02-10"

    def test_determine_status_from_actions(self, sample_bill_xml):
        root = SafeET.fromstring(sample_bill_xml)
        actions = root.findall(".//actions/item")
        latest_text = actions[-1].findtext("text") or ""
        status = normalize_bill_status(latest_text)
        assert status == "in_committee"

    def test_normalize_identifier_from_xml(self, sample_bill_xml):
        root = SafeET.fromstring(sample_bill_xml)
        bill_el = root.find(".//bill")
        bill_type = (bill_el.findtext("billType") or "hr").lower()
        bill_number = bill_el.findtext("billNumber") or ""
        identifier = normalize_identifier(f"{bill_type}{bill_number}")
        assert identifier == "HR1234"

    def test_extract_introduced_date(self, sample_bill_xml):
        """introducedDate element is extracted from BILLSTATUS XML."""
        root = SafeET.fromstring(sample_bill_xml)
        bill_el = root.find(".//bill")
        intro_str = bill_el.findtext("introducedDate")
        assert intro_str == "2025-01-15"
        assert date.fromisoformat(intro_str) == date(2025, 1, 15)

    def test_extract_sponsors(self, sample_bill_xml):
        """Sponsors are extracted from BILLSTATUS XML."""
        root = SafeET.fromstring(sample_bill_xml)
        bill_el = root.find(".//bill")
        sponsors = bill_el.findall(".//sponsors/item")
        assert len(sponsors) == 1
        assert sponsors[0].findtext("bioguideId") == "S001150"
        assert sponsors[0].findtext("party") == "D"
        assert "Smith" in sponsors[0].findtext("fullName")

    def test_extract_cosponsors(self, sample_bill_xml):
        """Cosponsors are extracted from BILLSTATUS XML."""
        root = SafeET.fromstring(sample_bill_xml)
        bill_el = root.find(".//bill")
        cosponsors = bill_el.findall(".//cosponsors/item")
        assert len(cosponsors) == 1
        assert cosponsors[0].findtext("bioguideId") == "J000295"
        assert cosponsors[0].findtext("party") == "R"

    def test_extract_cosponsor_temporal_fields_and_provenance(self, sample_bill_xml):
        """Congress.gov's authoritative dates survive BILLSTATUS normalization."""
        root = SafeET.fromstring(sample_bill_xml)
        cosponsor = root.find(".//cosponsors/item")
        retrieved_at = datetime(2026, 8, 20, 12, tzinfo=UTC)

        _, sponsorship = GovInfoIngester._extract_sponsor_values(
            cosponsor,
            "bill-1",
            "cosponsor",
            provenance=SponsorshipProvenance(
                source_name="govinfo-billstatus",
                source_url="https://www.govinfo.gov/example.xml",
                retrieved_at=retrieved_at,
            ),
        )

        assert sponsorship == {
            "bill_id": "bill-1",
            "person_id": "J000295",
            "classification": "cosponsor",
            "sponsorship_date": date(2025, 1, 15),
            "sponsorship_withdrawn_date": date(2025, 3, 1),
            "is_original_cosponsor": True,
            "source_name": "govinfo-billstatus",
            "source_url": "https://www.govinfo.gov/example.xml",
            "source_retrieved_at": retrieved_at,
        }

    def test_bill_level_primary_sponsor_inherits_authoritative_introduction_date(
        self, sample_bill_xml
    ):
        bill = SafeET.fromstring(sample_bill_xml).find(".//bill")
        ingester = GovInfoIngester(MagicMock(), congress=119)

        _, sponsorships = ingester._sponsor_values_from_xml(
            bill,
            "bill-1",
            source_url="https://www.govinfo.gov/example.xml",
            source_retrieved_at=datetime(2026, 8, 20, 12, tzinfo=UTC),
        )

        primary = next(row for row in sponsorships if row["classification"] == "primary")
        assert primary["sponsorship_date"] == date(2025, 1, 15)

    def test_json_cosponsor_temporal_fields_are_nullable_not_inferred(self):
        """Missing or malformed source dates stay null; ingestion never guesses them."""
        retrieved_at = datetime(2026, 8, 20, 12, tzinfo=UTC)
        person, sponsorship = _extract_json_cosponsor_values(
            {
                "bioguideId": "A000001",
                "fullName": "Rep. Able, Ada [D-AA-1]",
                "lastName": "Able",
                "party": "D",
                "sponsorshipDate": "not-a-date",
                "isOriginalCosponsor": False,
            },
            "bill-2",
            provenance=SponsorshipProvenance(
                source_name="congress.gov-api",
                source_url="https://api.congress.gov/v3/bill/118/hr/1/cosponsors",
                retrieved_at=retrieved_at,
            ),
        )

        assert person["id"] == "A000001"
        assert sponsorship["sponsorship_date"] is None
        assert sponsorship["sponsorship_withdrawn_date"] is None
        assert sponsorship["is_original_cosponsor"] is False
        assert sponsorship["source_name"] == "congress.gov-api"

    async def test_cosponsor_api_fetch_paginates_past_250(self):
        """Large cosponsor lists are complete instead of silently truncating at one API page."""
        session = MagicMock()
        ingester = GovInfoIngester(session, congress=118)
        first = MagicMock()
        first.json.return_value = {
            "cosponsors": [{"bioguideId": f"A{i:06d}"} for i in range(250)],
            "pagination": {"countIncludingWithdrawnCosponsors": 251},
        }
        second = MagicMock()
        second.json.return_value = {
            "cosponsors": [{"bioguideId": "A999999"}],
            "pagination": {"countIncludingWithdrawnCosponsors": 251},
        }
        ingester._rate_limited_get = AsyncMock(side_effect=[first, second])

        rows = await ingester._fetch_cosponsors_json("hr", "1")

        assert len(rows) == 251
        assert ingester._rate_limited_get.await_count == 2
        assert ingester._rate_limited_get.await_args_list[1].kwargs["params"]["offset"] == 250
        await ingester.close()

    async def test_cosponsor_api_fetch_rejects_a_repeated_full_page(self):
        """An endpoint that ignores offset fails closed instead of looping without a bound."""
        session = MagicMock()
        ingester = GovInfoIngester(session, congress=118)
        repeated = MagicMock()
        repeated.json.return_value = {
            "cosponsors": [{"bioguideId": f"A{i:06d}"} for i in range(250)],
            "pagination": {},
        }
        ingester._rate_limited_get = AsyncMock(return_value=repeated)

        with pytest.raises(ValueError, match="repeated cosponsor page"):
            await ingester._fetch_cosponsors_json("hr", "1")

        assert ingester._rate_limited_get.await_count == 2
        await ingester.close()

    def test_bulk_temporal_backfill_records_are_scope_checked(self, sample_bill_xml):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("BILLSTATUS-119hr1234.xml", sample_bill_xml)

        records = list(
            _iter_billstatus_zip_records(buffer.getvalue(), congress=119, bill_type="hr")
        )

        assert len(records) == 1
        assert records[0].bill_id
        assert records[0].source_url.endswith("BILLSTATUS-119-hr.zip#BILLSTATUS-119hr1234.xml")
        assert records[0].bill_element.findtext("number") is None
        assert records[0].bill_element.findtext("billNumber") == "1234"

    def test_bulk_temporal_backfill_rejects_cross_congress_xml(self, sample_bill_xml):
        mismatched = sample_bill_xml.replace("<congress>119</congress>", "<congress>118</congress>")
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("BILLSTATUS-119hr1234.xml", mismatched)

        with pytest.raises(ValueError, match="cross-congress"):
            list(_iter_billstatus_zip_records(buffer.getvalue(), congress=119, bill_type="hr"))

    def test_duplicate_sponsorship_values_merge_without_losing_temporal_facts(self):
        rows = _dedupe_sponsorship_values(
            [
                {
                    "bill_id": "b1",
                    "person_id": "p1",
                    "classification": "cosponsor",
                    "sponsorship_date": date(2025, 1, 1),
                    "sponsorship_withdrawn_date": None,
                    "is_original_cosponsor": None,
                    "source_name": "govinfo-billstatus",
                    "source_url": "source",
                    "source_retrieved_at": None,
                },
                {
                    "bill_id": "b1",
                    "person_id": "p1",
                    "classification": "cosponsor",
                    "sponsorship_date": date(2025, 1, 1),
                    "sponsorship_withdrawn_date": None,
                    "is_original_cosponsor": True,
                    "source_name": "govinfo-billstatus",
                    "source_url": "source",
                    "source_retrieved_at": None,
                },
            ]
        )

        assert len(rows) == 1
        assert rows[0]["episode"] == 0
        assert rows[0]["sponsorship_date"] == date(2025, 1, 1)
        assert rows[0]["is_original_cosponsor"] is True

    def test_rejoined_cosponsor_is_preserved_as_two_temporal_episodes(self):
        base = {
            "bill_id": "b1",
            "person_id": "p1",
            "classification": "cosponsor",
            "sponsorship_withdrawn_date": None,
            "is_original_cosponsor": None,
            "source_name": "govinfo-billstatus",
            "source_url": "source",
            "source_retrieved_at": None,
        }
        rows = _dedupe_sponsorship_values(
            [
                {
                    **base,
                    "sponsorship_date": date(2025, 1, 1),
                    "sponsorship_withdrawn_date": date(2025, 1, 2),
                },
                {**base, "sponsorship_date": date(2025, 2, 1)},
            ]
        )

        assert [(row["episode"], row["sponsorship_date"]) for row in rows] == [
            (0, date(2025, 1, 1)),
            (1, date(2025, 2, 1)),
        ]

    def test_sponsor_extraction_ignores_nested_related_bill_records(self, sample_bill_xml):
        nested = """
        <relatedBills><item><bill>
          <sponsors><item><bioguideId>WRONG1</bioguideId></item></sponsors>
          <cosponsors><item><bioguideId>WRONG2</bioguideId></item></cosponsors>
        </bill></item></relatedBills>
        """
        root = SafeET.fromstring(sample_bill_xml.replace("</bill>", f"{nested}</bill>", 1))
        bill = root.find(".//bill")

        assert [
            item.findtext("bioguideId") for item in _bill_sponsor_elements(bill, "primary")
        ] == ["S001150"]
        assert [
            item.findtext("bioguideId") for item in _bill_sponsor_elements(bill, "cosponsor")
        ] == ["J000295"]

    async def test_temporal_backfill_rolls_back_all_mutations_after_late_failure(self, monkeypatch):
        session = MagicMock()
        existing = MagicMock()
        existing.scalars.return_value = ["bill-1"]
        session.execute = AsyncMock(return_value=existing)
        session.rollback = AsyncMock()
        session.commit = AsyncMock()
        ingester = GovInfoIngester(session, congress=118)
        response = MagicMock(content=b"validated archive")
        response.raise_for_status = MagicMock()
        ingester.client.get = AsyncMock(return_value=response)
        bill_element = SafeET.fromstring("<bill><cosponsors /></bill>")
        record = BulkBillStatusRecord(
            bill_id="bill-1",
            source_url="https://example.test/bill.xml",
            bill_element=bill_element,
        )
        monkeypatch.setattr(
            "src.ingestion.govinfo._iter_billstatus_zip_records",
            lambda *_args, **_kwargs: iter([record]),
        )
        ingester._upsert_people_and_sponsorships = AsyncMock(
            side_effect=RuntimeError("late failure")
        )

        with pytest.raises(RuntimeError, match="late failure"):
            await ingester.backfill_sponsorship_temporal_from_bulk_zip(("hr",))

        session.rollback.assert_awaited_once()
        session.commit.assert_not_awaited()
        ingester._upsert_people_and_sponsorships.assert_awaited_once()
        await ingester.close()

    async def test_temporal_backfill_batches_database_mutations(self, monkeypatch):
        session = MagicMock()
        existing = MagicMock()
        bill_ids = [f"bill-{index}" for index in range(251)]
        existing.scalars.return_value = bill_ids
        session.execute = AsyncMock(return_value=existing)
        session.rollback = AsyncMock()
        ingester = GovInfoIngester(session, congress=118)
        response = MagicMock(content=b"validated archive")
        response.raise_for_status = MagicMock()
        ingester.client.get = AsyncMock(return_value=response)
        bill_element = SafeET.fromstring("<bill><sponsors /><cosponsors /></bill>")
        records = [
            BulkBillStatusRecord(
                bill_id=bill_id,
                source_url=f"https://example.test/{bill_id}.xml",
                bill_element=bill_element,
            )
            for bill_id in bill_ids
        ]
        monkeypatch.setattr(
            "src.ingestion.govinfo._iter_billstatus_zip_records",
            lambda *_args, **_kwargs: iter(records),
        )
        ingester._upsert_people_and_sponsorships = AsyncMock()

        report = await ingester.backfill_sponsorship_temporal_from_bulk_zip(("hr",))

        assert report["mutation_batches"] == 2
        assert ingester._upsert_people_and_sponsorships.await_count == 2
        first = ingester._upsert_people_and_sponsorships.await_args_list[0]
        second = ingester._upsert_people_and_sponsorships.await_args_list[1]
        assert len(first.kwargs["replace_bill_ids"]) == 250
        assert len(second.kwargs["replace_bill_ids"]) == 1
        await ingester.close()

    async def test_non_authoritative_upsert_cannot_detach_retained_authoritative_facts(self):
        session = MagicMock()
        session.execute = AsyncMock()
        ingester = GovInfoIngester(session, congress=118)

        await ingester._upsert_people_and_sponsorships(
            [],
            [
                {
                    "bill_id": "bill-1",
                    "person_id": "person-1",
                    "classification": "cosponsor",
                    "episode": 0,
                    "sponsorship_date": None,
                    "sponsorship_withdrawn_date": None,
                    "is_original_cosponsor": None,
                    "source_name": "congress.gov-api",
                    "source_url": "https://api.congress.gov/example",
                    "source_retrieved_at": datetime(2026, 8, 20, tzinfo=UTC),
                }
            ],
        )

        compiled = session.execute.await_args.args[0].compile()
        statement = str(compiled)
        assert "IS DISTINCT FROM" in statement
        assert "govinfo-billstatus" in compiled.params.values()
        assert statement.count("CASE WHEN") >= 6
        await ingester.close()


class TestCongressDates:
    """Test congress date lookup and bill type constants."""

    def test_congress_dates_cover_110_to_119(self):
        """CONGRESS_DATES covers all congresses needed for backfill."""
        for congress in range(110, 120):
            assert congress in CONGRESS_DATES, f"Missing dates for Congress {congress}"

    def test_congress_dates_are_valid_iso_dates(self):
        """All congress dates parse as valid ISO dates."""
        for congress, (start, end) in CONGRESS_DATES.items():
            start_date = date.fromisoformat(start)
            end_date = date.fromisoformat(end)
            assert start_date < end_date, f"Congress {congress}: start >= end"

    def test_congress_dates_are_chronological(self):
        """Congress dates progress chronologically."""
        congresses = sorted(CONGRESS_DATES.keys())
        for i in range(len(congresses) - 1):
            _, end_a = CONGRESS_DATES[congresses[i]]
            start_b, _ = CONGRESS_DATES[congresses[i + 1]]
            assert date.fromisoformat(end_a) <= date.fromisoformat(start_b), (
                f"Congress {congresses[i]} overlaps with {congresses[i + 1]}"
            )

    def test_bill_types_include_all_federal_types(self):
        """BILL_TYPES covers all federal bill types."""
        assert "hr" in BILL_TYPES
        assert "s" in BILL_TYPES
        assert "hjres" in BILL_TYPES
        assert "sjres" in BILL_TYPES
        assert "hres" in BILL_TYPES
        assert "sres" in BILL_TYPES
        assert "hconres" in BILL_TYPES
        assert "sconres" in BILL_TYPES
        assert len(BILL_TYPES) == 8


class TestStatusPrecedence:
    """Test status precedence for action-based status determination."""

    def test_enacted_is_highest(self):
        assert STATUS_PRECEDENCE["enacted"] >= max(STATUS_PRECEDENCE.values())

    def test_introduced_is_lowest(self):
        assert STATUS_PRECEDENCE["introduced"] <= min(STATUS_PRECEDENCE.values())

    def test_passed_lower_before_passed_upper(self):
        assert STATUS_PRECEDENCE["passed_lower"] < STATUS_PRECEDENCE["passed_upper"]

    def test_enrolled_before_enacted(self):
        assert STATUS_PRECEDENCE["enrolled"] < STATUS_PRECEDENCE["enacted"]

    def test_all_canonical_statuses_covered(self):
        """Every status from normalize_bill_status has a precedence."""
        canonical = {
            "introduced",
            "in_committee",
            "passed_lower",
            "passed_upper",
            "enrolled",
            "enacted",
            "vetoed",
            "failed",
            "withdrawn",
            "other",
        }
        for status in canonical:
            assert status in STATUS_PRECEDENCE, f"Missing: {status}"

    def test_best_status_from_action_list(self):
        """Simulate scanning actions to find best status."""
        action_texts = [
            "Introduced in House",
            "Referred to the Committee on Energy and Commerce",
            "Passed House by voice vote",
            "Received in the Senate",
        ]
        best = "introduced"
        for text in action_texts:
            s = normalize_bill_status(text)
            if STATUS_PRECEDENCE.get(s, 0) > STATUS_PRECEDENCE.get(best, 0):
                best = s
        assert best == "passed_lower"


class TestParseBillTypeNumber:
    """Test parsing congress_bill_id into type and number."""

    def test_hr_bill(self):
        assert _parse_bill_type_number("hr1234-118") == ("hr", "1234")

    def test_senate_bill(self):
        assert _parse_bill_type_number("s567-117") == ("s", "567")

    def test_joint_resolution(self):
        assert _parse_bill_type_number("hjres42-118") == ("hjres", "42")

    def test_concurrent_resolution(self):
        assert _parse_bill_type_number("sconres10-110") == ("sconres", "10")
