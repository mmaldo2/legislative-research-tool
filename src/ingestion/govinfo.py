"""GovInfo.gov federal bill ingester.

Fetches bill status and text from GovInfo's bulk data and API.
Primary source for federal legislation.
"""

import asyncio
import hashlib
import io
import json
import logging
import random
import re
import zipfile
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from xml.etree.ElementTree import Element

import defusedxml.ElementTree as SafeET
import httpx
from sqlalchemy import and_, case, func, select
from sqlalchemy import delete as sa_delete
from sqlalchemy import update as sa_update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.ingestion.base import BaseIngester
from src.ingestion.normalizer import (
    content_hash,
    generate_bill_id,
    generate_text_id,
    normalize_bill_status,
    normalize_identifier,
    word_count,
)
from src.models.bill import Bill
from src.models.bill_action import BillAction
from src.models.bill_text import BillText
from src.models.jurisdiction import Jurisdiction
from src.models.person import Person
from src.models.session import LegislativeSession
from src.models.sponsorship import Sponsorship

logger = logging.getLogger(__name__)

# Congress.gov API base
CONGRESS_API_BASE = "https://api.congress.gov/v3"

# GovInfo bulk data base
GOVINFO_BULK_BASE = "https://www.govinfo.gov/bulkdata"

# GovInfo bulk ZIP URL pattern: BILLSTATUS-{congress}-{type}.zip
# Contains one XML file per bill with full status, actions, sponsors, cosponsors
GOVINFO_BULK_ZIP_URL = (
    "https://www.govinfo.gov/bulkdata/BILLSTATUS/{congress}/{type}/BILLSTATUS-{congress}-{type}.zip"
)

# All federal bill types for bulk ingestion
BILL_TYPES = ["hr", "s", "hres", "sres", "hjres", "sjres", "hconres", "sconres"]

_COSPONSOR_PAGE_LIMIT = 250
_MAX_COSPONSOR_RECORDS = 5_000
_AUTHORITATIVE_SPONSORSHIP_SOURCE = "govinfo-billstatus"
_SPONSORSHIP_BACKFILL_BATCH_SIZE = 250

# GovInfo BILLS (bill-text) bulkdata. A JSON listing of the congress's sessions, and one
# ZIP per (congress, session, bill type) holding USLM XML for every published bill version.
GOVINFO_BILLS_LISTING_URL = "https://www.govinfo.gov/bulkdata/json/BILLS/{congress}"
GOVINFO_BILLS_ZIP_URL = (
    "https://www.govinfo.gov/bulkdata/BILLS/{congress}/{session}/{doc_class}"
    "/BILLS-{congress}-{session}-{doc_class}.zip"
)

# Bill-text versions that count as "introduced" (House / Senate). Match the parsed version
# code EXACTLY -- referral-instructions (rih/ris) and others also end in "ih"/"is", so an
# endswith check would silently mislabel them as introduced.
INTRODUCED_VERSIONS = frozenset({"ih", "is"})
_VERSION_NAMES = {"ih": "Introduced in House", "is": "Introduced in Senate"}

# Congress start/end dates for historical sessions
CONGRESS_DATES: dict[int, tuple[str, str]] = {
    110: ("2007-01-04", "2009-01-03"),
    111: ("2009-01-06", "2011-01-03"),
    112: ("2011-01-05", "2013-01-03"),
    113: ("2013-01-03", "2015-01-03"),
    114: ("2015-01-06", "2017-01-03"),
    115: ("2017-01-03", "2019-01-03"),
    116: ("2019-01-03", "2021-01-03"),
    117: ("2021-01-03", "2023-01-03"),
    118: ("2023-01-03", "2025-01-03"),
    119: ("2025-01-03", "2027-01-03"),
}


# Status precedence for determining best status from full action history.
# Higher value = more advanced in the legislative process.
STATUS_PRECEDENCE: dict[str, int] = {
    "introduced": 0,
    "other": 0,
    "in_committee": 1,
    "failed": 1,
    "withdrawn": 1,
    "passed_lower": 2,
    "passed_upper": 3,
    "enrolled": 4,
    "enacted": 5,
    "vetoed": 5,
}


def _parse_bill_type_number(congress_bill_id: str) -> tuple[str, str]:
    """Parse bill type and number from congress_bill_id (e.g., 'hr1234-118' -> ('hr', '1234'))."""
    stem = congress_bill_id.rsplit("-", 1)[0]  # "hr1234"
    # Split at the boundary between letters and digits
    match = re.match(r"^([a-z]+)(\d+)$", stem)
    if match:
        return match.group(1), match.group(2)
    return stem, ""


def _parse_optional_date(value: object) -> date | None:
    """Parse an upstream ISO date without deriving or repairing unsupported values."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return date.fromisoformat(value.strip()[:10])
    except ValueError:
        return None


def _parse_optional_bool(value: object) -> bool | None:
    """Normalize Congress.gov boolean spellings while preserving absence as null."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().casefold()
        if normalized in {"true", "y", "yes"}:
            return True
        if normalized in {"false", "n", "no"}:
            return False
    return None


@dataclass(frozen=True)
class SponsorshipProvenance:
    source_name: str
    source_url: str
    retrieved_at: datetime


def _extract_json_cosponsor_values(
    cosponsor: dict,
    bill_id: str,
    *,
    provenance: SponsorshipProvenance,
) -> tuple[dict | None, dict | None]:
    """Normalize one Congress.gov cosponsor object into Person and Sponsorship values."""
    bioguide = cosponsor.get("bioguideId", "")
    first_name = cosponsor.get("firstName", "")
    last_name = cosponsor.get("lastName", "")
    full_name = cosponsor.get("fullName", "") or f"{first_name} {last_name}".strip()
    if not full_name:
        return None, None

    person_id = bioguide or content_hash(full_name)[:16]
    person = {
        "id": person_id,
        "name": full_name,
        "sort_name": last_name or full_name,
        "party": cosponsor.get("party"),
        "bioguide_id": bioguide or None,
    }
    sponsorship = {
        "bill_id": bill_id,
        "person_id": person_id,
        "classification": "cosponsor",
        "sponsorship_date": _parse_optional_date(cosponsor.get("sponsorshipDate")),
        "sponsorship_withdrawn_date": _parse_optional_date(
            cosponsor.get("sponsorshipWithdrawnDate")
        ),
        "is_original_cosponsor": _parse_optional_bool(cosponsor.get("isOriginalCosponsor")),
        "source_name": provenance.source_name,
        "source_url": provenance.source_url,
        "source_retrieved_at": provenance.retrieved_at,
    }
    return person, sponsorship


def _dedupe_sponsorship_values(values: list[dict]) -> list[dict]:
    """Collapse duplicates and number distinct withdrawal/re-sponsorship episodes."""
    merged: dict[tuple[str, str, str, date | None], dict] = {}
    for value in values:
        key = (
            value["bill_id"],
            value["person_id"],
            value["classification"],
            value.get("sponsorship_date"),
        )
        current = merged.get(key)
        if current is None:
            merged[key] = value.copy()
            continue
        for field in ("sponsorship_withdrawn_date", "is_original_cosponsor"):
            existing = current.get(field)
            incoming = value.get(field)
            if existing is not None and incoming is not None and existing != incoming:
                raise ValueError(f"conflicting {field} values for sponsorship key {key}")
            if existing is None and incoming is not None:
                current[field] = incoming
        for field in ("source_name", "source_url", "source_retrieved_at"):
            if value.get(field) is not None:
                current[field] = value[field]

    grouped: dict[tuple[str, str, str], list[dict]] = {}
    for value in merged.values():
        base_key = (value["bill_id"], value["person_id"], value["classification"])
        grouped.setdefault(base_key, []).append(value)
    result: list[dict] = []
    for base_key in sorted(grouped):
        episodes = sorted(
            grouped[base_key],
            key=lambda value: (
                value.get("sponsorship_date") or date.min,
                value.get("sponsorship_withdrawn_date") or date.max,
            ),
        )
        for episode, value in enumerate(episodes):
            value["episode"] = episode
            result.append(value)
    return result


def _bill_sponsor_elements(bill_element: Element, classification: str) -> list[Element]:
    """Return only sponsorships owned by this bill, never nested related-bill records."""
    if classification == "primary":
        return bill_element.findall("./sponsors/item")
    if classification == "cosponsor":
        return bill_element.findall("./cosponsors/item")
    raise ValueError(f"unsupported sponsorship classification: {classification}")


_BILLS_FILENAME_RE = re.compile(r"^bills-(\d+)([a-z]+)(\d+)([a-z]+)(?:\.xml)?$")


def _parse_bills_filename(name: str) -> tuple[int, str, str, str] | None:
    """Parse a GovInfo BILLS package/entry name into (congress, doc_class, number, version).

    Examples: 'BILLS-119hr1234ih.xml' -> (119, 'hr', '1234', 'ih');
    'BILLS-119s21is' -> (119, 's', '21', 'is'). Case-insensitive. Total -- returns None for
    anything that is not a well-formed BILLS-* name: a different collection
    ('BILLSTATUS-119hr1234'), a version-less name ('BILLS-119hr9417'), or junk. `number`
    stays a str (identifiers are not arithmetic; no int coercion).
    """
    if not name:
        return None
    match = _BILLS_FILENAME_RE.match(name.strip().lower())
    if match is None:
        return None
    congress, doc_class, number, version = match.groups()
    return int(congress), doc_class, number, version


def _is_introduced(version: str) -> bool:
    """True only for the introduced-version codes. Exact match -- never endswith."""
    return version in INTRODUCED_VERSIONS


def _resolve_bill_id(congress: int, doc_class: str, number: str) -> str:
    """Map a parsed BILLS name to our canonical bill id for the given congress.

    Mirrors the congress-API ingest path (normalize_identifier(f"{type}{number}") ->
    generate_bill_id), so the result matches existing `bills` rows.
    """
    identifier = normalize_identifier(f"{doc_class}{number}")
    return generate_bill_id("us", f"us-{congress}", identifier)


@dataclass(frozen=True)
class BulkBillStatusRecord:
    bill_id: str
    source_url: str
    bill_element: Element


def _iter_billstatus_zip_records(
    content: bytes, *, congress: int, bill_type: str
) -> Iterator[BulkBillStatusRecord]:
    """Parse one authoritative BILLSTATUS ZIP and reject records outside its declared scope."""
    url = GOVINFO_BULK_ZIP_URL.format(congress=congress, type=bill_type)
    try:
        archive = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile as exc:
        raise ValueError(f"invalid BILLSTATUS ZIP for {congress}/{bill_type}") from exc

    for name in sorted(item for item in archive.namelist() if item.lower().endswith(".xml")):
        try:
            root = SafeET.fromstring(archive.read(name))
        except (SafeET.ParseError, UnicodeError) as exc:
            raise ValueError(f"invalid BILLSTATUS XML: {name}") from exc
        bill_element = root.find(".//bill")
        if bill_element is None:
            raise ValueError(f"BILLSTATUS XML has no bill element: {name}")
        raw_congress = bill_element.findtext("congress")
        if raw_congress and raw_congress.strip() != str(congress):
            raise ValueError(f"cross-congress BILLSTATUS XML: {name}")
        record_type = (
            bill_element.findtext("type") or bill_element.findtext("billType") or ""
        ).lower()
        if record_type != bill_type.lower():
            raise ValueError(f"cross-type BILLSTATUS XML: {name}")
        number = bill_element.findtext("number") or bill_element.findtext("billNumber") or ""
        if not number:
            raise ValueError(f"BILLSTATUS XML has no bill number: {name}")
        yield BulkBillStatusRecord(
            bill_id=_resolve_bill_id(congress, record_type, number),
            source_url=f"{url}#{name}",
            bill_element=bill_element,
        )


def _extract_bill_text_from_uslm(raw_xml: str) -> str:
    """Extract clean, newline-preserved bill text from a GovInfo USLM bill XML.

    Drops the <metadata> subtree (dublinCore copyright/boilerplate) so only the bill body
    (form preamble + legis-body) remains, joins the remaining text nodes with newlines, and
    collapses intra-line runs of spaces/tabs. Newlines are preserved -- the eval's
    quote-matching (Slice B) owns any further canonicalization.
    """
    root = SafeET.fromstring(raw_xml)
    # Remove every <metadata> subtree (local-name match; namespace/depth agnostic). Collect
    # the parents first, THEN mutate -- never remove children while iterating the tree.
    parents = [
        el for el in root.iter() if any(child.tag.rsplit("}", 1)[-1] == "metadata" for child in el)
    ]
    for parent in parents:
        for child in [c for c in parent if c.tag.rsplit("}", 1)[-1] == "metadata"]:
            parent.remove(child)
    segments = [seg.strip() for seg in root.itertext() if seg.strip()]
    return re.sub(r"[ \t]+", " ", "\n".join(segments))


def _parse_uslm_date(raw_xml: str) -> date | None:
    """Return the dublinCore <dc:date> (issued date) from a USLM bill XML, or None."""
    try:
        root = SafeET.fromstring(raw_xml)
    except SafeET.ParseError:
        return None
    for el in root.iter():
        if el.tag.rsplit("}", 1)[-1] == "date" and (el.text or "").strip():
            try:
                return date.fromisoformat(el.text.strip()[:10])
            except ValueError:
                continue
    return None


def _parse_sessions_from_listing(listing: dict) -> list[str]:
    """Extract the session numbers (e.g. ['1', '2']) from a GovInfo BILLS bulkdata listing."""
    sessions: set[str] = set()
    for entry in listing.get("files", []):
        name = (entry.get("justFileName") or entry.get("name") or "").strip().strip("/")
        if name.isdigit():
            sessions.add(name)
    return sorted(sessions)


def _bill_text_rows_from_zip(
    zip_bytes: bytes,
    congress: int,
    session: str,
    doc_class: str,
    known_bill_ids: set[str],
    remaining: int | None = None,
) -> tuple[list[dict], dict[str, int]]:
    """Turn one GovInfo BILLS ZIP into BillText value-dicts for the introduced versions.

    Pure (no network, no DB): filters entries to introduced (ih/is), resolves each to a
    known bill id, extracts clean text, and returns (rows, stats). `stats` counts entries /
    introduced / resolved / missed (introduced but no matching bill) / errors (parse
    failures). `remaining` caps how many rows are emitted (for the --limit smoke path).
    """
    zip_url = GOVINFO_BILLS_ZIP_URL.format(congress=congress, session=session, doc_class=doc_class)
    rows: list[dict] = []
    stats = {"entries": 0, "introduced": 0, "resolved": 0, "missed": 0, "errors": 0}
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        for entry in zf.namelist():
            if not entry.endswith(".xml"):
                continue
            stats["entries"] += 1
            parsed = _parse_bills_filename(entry)
            if parsed is None:
                continue
            entry_congress, entry_doc_class, number, version = parsed
            if not _is_introduced(version) or entry_congress != congress:
                continue
            stats["introduced"] += 1
            bill_id = _resolve_bill_id(congress, entry_doc_class, number)
            if bill_id not in known_bill_ids:
                stats["missed"] += 1
                continue
            if remaining is not None and len(rows) >= remaining:
                break
            try:
                raw = zf.read(entry).decode("utf-8", "replace")
                text = _extract_bill_text_from_uslm(raw)
            except Exception:  # noqa: BLE001 -- a single bad XML must not abort the corpus
                stats["errors"] += 1
                continue
            version_name = _VERSION_NAMES[version]
            rows.append(
                {
                    "id": generate_text_id(bill_id, version_name),
                    "bill_id": bill_id,
                    "version_name": version_name,
                    "version_date": _parse_uslm_date(raw),
                    "content_text": text,
                    "content_xml": raw,
                    "source_url": f"{zip_url}#{entry}",
                    "word_count": word_count(text),
                    "content_hash": content_hash(text),
                }
            )
            stats["resolved"] += 1
    return rows, stats


class GovInfoIngester(BaseIngester):
    source_name = "govinfo"

    def __init__(self, session: AsyncSession, congress: int = 119):
        super().__init__(session)
        self.congress = congress
        self.client = httpx.AsyncClient(timeout=60.0)

    async def ingest(self, enrich: bool = True) -> None:
        """Ingest federal bills from Congress.gov API + GovInfo.

        If enrich=True (default), also fetches per-bill details (actions,
        cosponsors) for bills missing action history.
        """
        await self.start_run("full")
        try:
            await self._ensure_jurisdiction()
            await self._ensure_session()
            await self._fetch_bills_from_congress_api()
            if enrich:
                await self.enrich_bills()
            await self.finish_run("completed")
        except Exception as e:
            logger.error("GovInfo ingestion failed: %s", e)
            await self.finish_run("failed")
            raise

    async def _ensure_jurisdiction(self) -> None:
        """Ensure the 'us' federal jurisdiction exists (idempotent upsert)."""
        stmt = pg_insert(Jurisdiction).values(
            id="us",
            name="United States",
            classification="country",
            abbreviation="US",
        )
        stmt = stmt.on_conflict_do_nothing()
        await self.session.execute(stmt)
        await self.session.flush()

    async def _ensure_session(self) -> None:
        """Ensure the Congress session exists with start/end dates."""
        session_id = f"us-{self.congress}"
        dates = CONGRESS_DATES.get(self.congress)
        start_date = date.fromisoformat(dates[0]) if dates else None
        end_date = date.fromisoformat(dates[1]) if dates else None

        stmt = pg_insert(LegislativeSession).values(
            id=session_id,
            jurisdiction_id="us",
            name=f"{self.congress}th Congress",
            identifier=str(self.congress),
            classification="primary",
            start_date=start_date,
            end_date=end_date,
        )
        # Only overwrite dates when we have values — avoid erasing data from other ingesters
        if start_date is not None:
            stmt = stmt.on_conflict_do_update(
                index_elements=["id"],
                set_={"start_date": start_date, "end_date": end_date},
            )
        else:
            stmt = stmt.on_conflict_do_nothing()
        await self.session.execute(stmt)
        await self.session.flush()

    async def _rate_limited_get(
        self, url: str, params: dict | None = None, max_retries: int = 3
    ) -> httpx.Response:
        """HTTP GET with exponential backoff and 429 handling.

        429 responses do NOT count against the retry budget — they signal
        rate limiting, not failure.
        """
        failures = 0
        while True:
            try:
                resp = await self.client.get(url, params=params, follow_redirects=True)
                if resp.status_code == 429:
                    retry_after = int(resp.headers.get("Retry-After", 60))
                    logger.warning("Rate limited, waiting %ds", retry_after)
                    await asyncio.sleep(retry_after + random.uniform(0, 5))
                    continue  # Do NOT increment failures
                resp.raise_for_status()
                return resp
            except httpx.HTTPError:
                failures += 1
                if failures >= max_retries:
                    raise
                wait = 2**failures + random.uniform(0, 1)
                logger.warning(
                    "Request failed, retrying in %.1fs (%d/%d)", wait, failures, max_retries
                )
                await asyncio.sleep(wait)

    async def _fetch_bills_from_congress_api(self) -> None:
        """Fetch bills from Congress.gov API."""
        if not settings.congress_api_key:
            logger.warning("No CONGRESS_API_KEY set — using GovInfo bulk fallback")
            await self._fetch_bills_from_govinfo_bulk()
            return

        offset = 0
        limit = 250
        session_id = f"us-{self.congress}"
        bills_created = 0
        bills_updated = 0

        while True:
            url = f"{CONGRESS_API_BASE}/bill/{self.congress}"
            params = {
                "api_key": settings.congress_api_key,
                "offset": offset,
                "limit": limit,
                "format": "json",
            }

            try:
                resp = await self._rate_limited_get(url, params=params)
            except httpx.HTTPError as e:
                logger.error("Congress API request failed at offset %d: %s", offset, e)
                break

            data = resp.json()
            bills = data.get("bills", [])
            if not bills:
                break

            # Batch-prefetch old values for this page (1 query instead of N)
            page_bill_ids = []
            for bd in bills:
                bt = bd.get("type", "").lower()
                bn = bd.get("number", "")
                ident = normalize_identifier(f"{bt}{bn}")
                page_bill_ids.append(generate_bill_id("us", session_id, ident))
            await self._prefetch_old_values(page_bill_ids)

            for bill_data in bills:
                created = await self._upsert_bill_from_congress_api(bill_data, session_id)
                if created:
                    bills_created += 1
                else:
                    bills_updated += 1

            await self.session.commit()
            logger.info("Processed %d federal bills", offset + len(bills))

            # Check for more pages
            pagination = data.get("pagination", {})
            if offset + limit >= pagination.get("count", 0):
                break
            offset += limit

        if self.run:
            self.run.records_created = bills_created
            self.run.records_updated = bills_updated

    async def _upsert_bill_from_congress_api(self, bill_data: dict, session_id: str) -> bool:
        """Insert or update a bill from Congress.gov API response. Returns True if created."""
        bill_type = bill_data.get("type", "").lower()
        bill_number = bill_data.get("number", "")
        identifier = normalize_identifier(f"{bill_type}{bill_number}")
        bill_id = generate_bill_id("us", session_id, identifier)

        congress_bill_id = f"{bill_type}{bill_number}-{self.congress}"
        title = bill_data.get("title", "No title")

        # Determine status from latest action
        latest_action = bill_data.get("latestAction", {})
        status_text = latest_action.get("text", "")
        status = normalize_bill_status(status_text) if status_text else "introduced"

        # Extract introduced date from API response
        introduced_date_str = bill_data.get("introducedDate")
        introduced_date = None
        if introduced_date_str:
            try:
                introduced_date = date.fromisoformat(introduced_date_str)
            except ValueError:
                pass

        # Snapshot current values for change tracking
        old_values = await self._get_old_values(bill_id)

        stmt = pg_insert(Bill).values(
            id=bill_id,
            jurisdiction_id="us",
            session_id=session_id,
            identifier=identifier,
            title=title,
            classification=["bill"] if bill_type in ("hr", "s") else ["resolution"],
            status=status,
            introduced_date=introduced_date,
            congress_bill_id=congress_bill_id,
            source_urls=[bill_data.get("url", "")],
            last_ingested_at=datetime.now(tz=UTC),
        )
        update_set: dict = {
            "title": title,
            "status": status,
            "last_ingested_at": datetime.now(tz=UTC),
        }
        if introduced_date is not None:
            update_set["introduced_date"] = introduced_date
        stmt = stmt.on_conflict_do_update(
            index_elements=["jurisdiction_id", "session_id", "identifier"],
            set_=update_set,
        )
        result = await self.session.execute(stmt)

        # Track changes
        await self._track_changes(bill_id, old_values, {"title": title, "status": status})

        return result.rowcount > 0

    async def _fetch_bills_from_govinfo_bulk(self) -> None:
        """Fallback: fetch bill status from GovInfo bulk XML for all bill types."""
        session_id = f"us-{self.congress}"
        total_count = 0

        for bill_type in BILL_TYPES:
            url = f"{GOVINFO_BULK_BASE}/BILLSTATUS/{self.congress}/{bill_type}"
            logger.info("Fetching GovInfo bulk %s from %s", bill_type, url)

            try:
                resp = await self._rate_limited_get(url)
            except httpx.HTTPError as e:
                logger.warning("GovInfo bulk fetch failed for %s: %s", bill_type, e)
                continue

            try:
                root = SafeET.fromstring(resp.text)
            except SafeET.ParseError as e:
                logger.error("Failed to parse GovInfo bulk XML for %s: %s", bill_type, e)
                continue

            # Process each bill status XML link from the sitemap
            ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
            count = 0

            for loc in root.findall(".//sm:loc", ns):
                bill_url = loc.text
                if not bill_url or not bill_url.endswith(".xml"):
                    continue

                try:
                    bill_resp = await self._rate_limited_get(bill_url)
                    await self._parse_bill_status_xml(bill_resp.text, session_id, bill_url)
                    count += 1
                    if count % 50 == 0:
                        await self.session.commit()
                        logger.info("Processed %d %s bill status XMLs", count, bill_type)
                except Exception as e:
                    logger.warning("Failed to process %s: %s", bill_url, e)

            await self.session.commit()
            logger.info("Completed %s bulk ingestion: %d bills", bill_type, count)
            total_count += count

        logger.info("Total GovInfo bulk ingestion: %d bills across all types", total_count)

    async def ingest_from_bulk_zip(self) -> None:
        """Ingest bills from GovInfo bulk ZIP downloads.

        Downloads one ZIP per bill type containing all BILLSTATUS XML files.
        Each XML has full actions, sponsors, cosponsors — no per-bill API
        calls needed. This is 100x faster than the per-bill enrichment path.

        URL pattern: BILLSTATUS-{congress}-{type}.zip
        """
        await self.start_run("full")
        try:
            await self._ensure_jurisdiction()
            await self._ensure_session()

            session_id = f"us-{self.congress}"
            total_count = 0

            for bill_type in BILL_TYPES:
                url = GOVINFO_BULK_ZIP_URL.format(congress=self.congress, type=bill_type)
                logger.info("Downloading bulk ZIP for %s/%s", self.congress, bill_type)

                try:
                    resp = await self.client.get(url, follow_redirects=True, timeout=120.0)
                    resp.raise_for_status()
                except httpx.HTTPError as e:
                    logger.warning("Failed to download ZIP for %s: %s", bill_type, e)
                    continue

                # Parse ZIP in memory
                try:
                    zf = zipfile.ZipFile(io.BytesIO(resp.content))
                except zipfile.BadZipFile:
                    logger.error("Invalid ZIP for %s/%s", self.congress, bill_type)
                    continue

                xml_names = [n for n in zf.namelist() if n.endswith(".xml")]
                logger.info("Processing %d XMLs from %s ZIP", len(xml_names), bill_type)
                count = 0

                for xml_name in xml_names:
                    try:
                        async with self.session.begin_nested():
                            xml_text = zf.read(xml_name).decode("utf-8")
                            source_url = f"{url}#{xml_name}"
                            await self._parse_bill_status_xml(xml_text, session_id, source_url)
                        count += 1
                        if count % 100 == 0:
                            await self.session.commit()
                            logger.info(
                                "Processed %d/%d %s XMLs",
                                count,
                                len(xml_names),
                                bill_type,
                            )
                    except Exception as e:
                        logger.warning("Failed to parse %s: %s", xml_name, e)

                await self.session.commit()
                logger.info("Completed %s: %d bills from ZIP", bill_type, count)
                total_count += count

            logger.info(
                "Bulk ZIP ingestion complete: %d bills for Congress %d",
                total_count,
                self.congress,
            )
            if self.run:
                self.run.records_created = total_count
            await self.finish_run("completed")
        except Exception as e:
            logger.error("Bulk ZIP ingestion failed: %s", e)
            await self.finish_run("failed")
            raise

    async def backfill_sponsorship_temporal_from_bulk_zip(
        self,
        bill_types: tuple[str, ...] = tuple(BILL_TYPES),
        *,
        expected_archive_sha256: Mapping[str, str] | None = None,
    ) -> dict[str, object]:
        """Backfill authoritative sponsorship facts without re-ingesting unrelated bill data.

        The operation is idempotent: each source record upserts the existing sponsorship key and
        only source-supplied temporal values replace nulls. Any failed ZIP or malformed XML aborts
        the run so a partial download cannot be mistaken for complete coverage.
        """
        invalid_types = sorted(set(bill_types) - set(BILL_TYPES))
        if invalid_types:
            raise ValueError(f"unsupported federal bill types: {invalid_types}")
        if expected_archive_sha256 is not None and set(expected_archive_sha256) != set(bill_types):
            raise ValueError("archive digest pin set differs from requested bill types")
        session_id = f"us-{self.congress}"
        result = await self.session.execute(select(Bill.id).where(Bill.session_id == session_id))
        existing_bill_ids = set(result.scalars())
        if not existing_bill_ids:
            raise ValueError(f"no existing bills found for Congress {self.congress}")

        stats: dict[str, object] = {
            "congress": self.congress,
            "bill_types": list(bill_types),
            "zip_files": 0,
            "xml_records": 0,
            "matched_bills": 0,
            "unmatched_bills": 0,
            "cosponsor_source_records": 0,
            "mutation_batches": 0,
            "source_archives": [],
        }
        archives: list[tuple[str, bytes, datetime]] = []
        try:
            # Validate the complete source set before mutating the database. The second parse is
            # deliberate: it gives the caller one all-or-nothing transaction without retaining
            # tens of thousands of XML trees in memory.
            for bill_type in bill_types:
                url = GOVINFO_BULK_ZIP_URL.format(congress=self.congress, type=bill_type)
                response = await self.client.get(url, follow_redirects=True, timeout=120.0)
                response.raise_for_status()
                content = response.content
                archive_sha256 = hashlib.sha256(content).hexdigest()
                if (
                    expected_archive_sha256 is not None
                    and archive_sha256 != expected_archive_sha256[bill_type]
                ):
                    raise ValueError(f"BILLSTATUS archive digest mismatch: {bill_type}")
                retrieved_at = datetime.now(tz=UTC)
                archives.append((bill_type, content, retrieved_at))
                stats["zip_files"] += 1
                stats["source_archives"].append(
                    {
                        "bill_type": bill_type,
                        "url": url,
                        "bytes": len(content),
                        "sha256": archive_sha256,
                    }
                )
                for record in _iter_billstatus_zip_records(
                    content, congress=self.congress, bill_type=bill_type
                ):
                    stats["xml_records"] += 1
                    if record.bill_id not in existing_bill_ids:
                        stats["unmatched_bills"] += 1
                        continue
                    stats["matched_bills"] += 1
                    stats["cosponsor_source_records"] += len(
                        _bill_sponsor_elements(record.bill_element, "cosponsor")
                    )

            batch_people: list[dict] = []
            batch_sponsorships: list[dict] = []
            batch_bill_ids: list[str] = []

            async def flush_batch() -> None:
                if not batch_bill_ids:
                    return
                await self._upsert_people_and_sponsorships(
                    batch_people,
                    batch_sponsorships,
                    replace_bill_ids=tuple(batch_bill_ids),
                )
                stats["mutation_batches"] += 1
                batch_people.clear()
                batch_sponsorships.clear()
                batch_bill_ids.clear()

            for bill_type, content, retrieved_at in archives:
                for record in _iter_billstatus_zip_records(
                    content, congress=self.congress, bill_type=bill_type
                ):
                    if record.bill_id not in existing_bill_ids:
                        continue
                    person_values, sponsorship_values = self._sponsor_values_from_xml(
                        record.bill_element,
                        record.bill_id,
                        source_url=record.source_url,
                        source_retrieved_at=retrieved_at,
                    )
                    batch_people.extend(person_values)
                    batch_sponsorships.extend(sponsorship_values)
                    batch_bill_ids.append(record.bill_id)
                    if len(batch_bill_ids) >= _SPONSORSHIP_BACKFILL_BATCH_SIZE:
                        await flush_batch()
            await flush_batch()
            return stats
        except Exception:
            await self.session.rollback()
            raise

    async def _parse_bill_status_xml(self, xml_text: str, session_id: str, source_url: str) -> None:
        """Parse a BILLSTATUS XML document and upsert the bill."""
        try:
            root = SafeET.fromstring(xml_text)
        except SafeET.ParseError:
            return

        bill_el = root.find(".//bill")
        if bill_el is None:
            return

        # GovInfo XML v3.0.0 uses <type>/<number>, older versions use <billType>/<billNumber>
        bill_type = (bill_el.findtext("type") or bill_el.findtext("billType") or "hr").lower()
        bill_number = bill_el.findtext("number") or bill_el.findtext("billNumber") or ""
        identifier = normalize_identifier(f"{bill_type}{bill_number}")
        bill_id = generate_bill_id("us", session_id, identifier)
        title = bill_el.findtext("title") or "No title"

        # Extract subjects
        subjects = []
        for subj in bill_el.findall(".//legislativeSubjects/item/name"):
            if subj.text:
                subjects.append(subj.text)

        # Extract actions
        actions_data = []
        for action_el in bill_el.findall(".//actions/item"):
            action_date_str = action_el.findtext("actionDate")
            action_text = action_el.findtext("text") or ""
            if action_date_str and action_text:
                actions_data.append(
                    {
                        "date": action_date_str,
                        "text": action_text,
                        "chamber": action_el.findtext("actionCode") or "",
                    }
                )

        # Determine status by scanning ALL actions for highest-precedence status
        status = "introduced"
        for action in actions_data:
            action_status = normalize_bill_status(action["text"])
            if STATUS_PRECEDENCE.get(action_status, 0) > STATUS_PRECEDENCE.get(status, 0):
                status = action_status

        # Derive introduced_date from XML element or first action
        introduced_date = None
        intro_date_str = bill_el.findtext("introducedDate")
        if intro_date_str:
            try:
                introduced_date = date.fromisoformat(intro_date_str)
            except ValueError:
                pass
        if not introduced_date and actions_data:
            try:
                introduced_date = date.fromisoformat(actions_data[0]["date"])
            except ValueError:
                pass

        # Snapshot current values for change tracking
        old_values = await self._get_old_values(bill_id)

        # Upsert bill
        stmt = pg_insert(Bill).values(
            id=bill_id,
            jurisdiction_id="us",
            session_id=session_id,
            identifier=identifier,
            title=title,
            classification=["bill"] if bill_type in ("hr", "s") else ["resolution"],
            subject=subjects or None,
            status=status,
            introduced_date=introduced_date,
            congress_bill_id=f"{bill_type}{bill_number}-{self.congress}",
            govinfo_package_id=source_url.split("/")[-1].replace(".xml", ""),
            source_urls=[source_url],
            last_ingested_at=datetime.now(tz=UTC),
        )
        update_set: dict = {
            "title": title,
            "status": status,
            "subject": subjects or None,
            "last_ingested_at": datetime.now(tz=UTC),
        }
        if introduced_date is not None:
            update_set["introduced_date"] = introduced_date
        stmt = stmt.on_conflict_do_update(
            index_elements=["jurisdiction_id", "session_id", "identifier"],
            set_=update_set,
        )
        await self.session.execute(stmt)

        # Track changes
        await self._track_changes(
            bill_id, old_values, {"title": title, "status": status, "subject": subjects}
        )

        # Bulk upsert actions (1 query instead of N SELECT-before-INSERTs)
        action_values = []
        for i, action in enumerate(actions_data):
            try:
                action_date = date.fromisoformat(action["date"])
            except ValueError:
                continue
            action_values.append(
                {
                    "bill_id": bill_id,
                    "action_date": action_date,
                    "description": action["text"],
                    "action_order": i,
                }
            )
        if action_values:
            action_stmt = pg_insert(BillAction).values(action_values)
            action_stmt = action_stmt.on_conflict_do_nothing(
                index_elements=["bill_id", "action_date", "description"],
            )
            await self.session.execute(action_stmt)

        # Extract and bulk upsert sponsors/cosponsors
        await self._upsert_sponsors_from_xml(
            bill_el,
            bill_id,
            source_url=source_url,
            source_retrieved_at=datetime.now(tz=UTC),
        )

    async def _upsert_sponsors_from_xml(
        self,
        bill_el,
        bill_id: str,
        *,
        source_url: str,
        source_retrieved_at: datetime,
        replace_existing: bool = False,
    ) -> None:
        """Extract sponsors and cosponsors from BILLSTATUS XML and bulk upsert."""
        person_values, sponsorship_values = self._sponsor_values_from_xml(
            bill_el,
            bill_id,
            source_url=source_url,
            source_retrieved_at=source_retrieved_at,
        )
        await self._upsert_people_and_sponsorships(
            person_values,
            sponsorship_values,
            replace_bill_id=bill_id if replace_existing else None,
        )

    def _sponsor_values_from_xml(
        self,
        bill_el: Element,
        bill_id: str,
        *,
        source_url: str,
        source_retrieved_at: datetime,
    ) -> tuple[list[dict], list[dict]]:
        """Extract normalized person and sponsorship rows without database I/O."""
        person_values = []
        sponsorship_values = []
        provenance = SponsorshipProvenance(
            source_name=_AUTHORITATIVE_SPONSORSHIP_SOURCE,
            source_url=source_url,
            retrieved_at=source_retrieved_at,
        )

        for sponsor_el in _bill_sponsor_elements(bill_el, "primary"):
            pv, sv = self._extract_sponsor_values(
                sponsor_el,
                bill_id,
                "primary",
                provenance=provenance,
            )
            if pv:
                introduced_date = _parse_optional_date(bill_el.findtext("introducedDate"))
                if introduced_date is None:
                    raise ValueError("BILLSTATUS primary sponsor lacks an introduction date")
                if sv["sponsorship_date"] not in {None, introduced_date}:
                    raise ValueError("primary sponsorship date differs from bill introduction")
                sv["sponsorship_date"] = introduced_date
                person_values.append(pv)
                sponsorship_values.append(sv)

        for cosponsor_el in _bill_sponsor_elements(bill_el, "cosponsor"):
            pv, sv = self._extract_sponsor_values(
                cosponsor_el,
                bill_id,
                "cosponsor",
                provenance=provenance,
            )
            if pv:
                person_values.append(pv)
                sponsorship_values.append(sv)

        return person_values, sponsorship_values

    async def _upsert_people_and_sponsorships(
        self,
        person_values: list[dict],
        sponsorship_values: list[dict],
        *,
        replace_bill_id: str | None = None,
        replace_bill_ids: tuple[str, ...] = (),
    ) -> None:
        """Bulk upsert normalized people and sponsorship episodes."""
        if replace_bill_id is not None and replace_bill_ids:
            raise ValueError("replace_bill_id and replace_bill_ids are mutually exclusive")
        unique_people = {person["id"]: person for person in person_values}
        if unique_people:
            stmt = pg_insert(Person).values(list(unique_people.values()))
            stmt = stmt.on_conflict_do_update(
                index_elements=["id"],
                set_={
                    "name": stmt.excluded.name,
                    "party": func.coalesce(stmt.excluded.party, Person.party),
                },
            )
            await self.session.execute(stmt)

        replacement_ids = (
            (replace_bill_id,) if replace_bill_id is not None else tuple(set(replace_bill_ids))
        )
        if replacement_ids:
            await self.session.execute(
                sa_delete(Sponsorship).where(
                    Sponsorship.bill_id.in_(replacement_ids),
                    Sponsorship.classification.in_(("primary", "cosponsor", "original-cosponsor")),
                )
            )

        if not sponsorship_values:
            return
        sponsorship_values = _dedupe_sponsorship_values(sponsorship_values)
        sp_stmt = pg_insert(Sponsorship).values(sponsorship_values)
        preserve_authoritative = and_(
            Sponsorship.source_name == _AUTHORITATIVE_SPONSORSHIP_SOURCE,
            sp_stmt.excluded.source_name.is_distinct_from(_AUTHORITATIVE_SPONSORSHIP_SOURCE),
        )
        sp_stmt = sp_stmt.on_conflict_do_update(
            index_elements=["bill_id", "person_id", "classification", "episode"],
            set_={
                "sponsorship_date": case(
                    (preserve_authoritative, Sponsorship.sponsorship_date),
                    else_=func.coalesce(
                        sp_stmt.excluded.sponsorship_date, Sponsorship.sponsorship_date
                    ),
                ),
                "sponsorship_withdrawn_date": case(
                    (preserve_authoritative, Sponsorship.sponsorship_withdrawn_date),
                    else_=func.coalesce(
                        sp_stmt.excluded.sponsorship_withdrawn_date,
                        Sponsorship.sponsorship_withdrawn_date,
                    ),
                ),
                "is_original_cosponsor": case(
                    (preserve_authoritative, Sponsorship.is_original_cosponsor),
                    else_=func.coalesce(
                        sp_stmt.excluded.is_original_cosponsor,
                        Sponsorship.is_original_cosponsor,
                    ),
                ),
                "source_name": case(
                    (preserve_authoritative, Sponsorship.source_name),
                    else_=sp_stmt.excluded.source_name,
                ),
                "source_url": case(
                    (preserve_authoritative, Sponsorship.source_url),
                    else_=sp_stmt.excluded.source_url,
                ),
                "source_retrieved_at": case(
                    (preserve_authoritative, Sponsorship.source_retrieved_at),
                    else_=sp_stmt.excluded.source_retrieved_at,
                ),
            },
        )
        await self.session.execute(sp_stmt)

    @staticmethod
    def _extract_sponsor_values(
        el: Element,
        bill_id: str,
        classification: str,
        *,
        provenance: SponsorshipProvenance | None = None,
    ) -> tuple[dict | None, dict | None]:
        """Extract Person + Sponsorship values from an XML element."""
        bioguide = el.findtext("bioguideId") or ""
        first_name = el.findtext("firstName") or ""
        last_name = el.findtext("lastName") or ""
        full_name = el.findtext("fullName") or f"{first_name} {last_name}".strip()
        party = el.findtext("party")

        if not full_name:
            return None, None

        # Use bioguide_id as Person primary key (matching congress_legislators pattern).
        # Fall back to hash-based ID if bioguide is missing.
        if bioguide:
            person_id = bioguide
        else:
            person_id = content_hash(full_name)[:16]

        person_dict = {
            "id": person_id,
            "name": full_name,
            "sort_name": last_name or full_name,
            "party": party,
            "bioguide_id": bioguide or None,
        }
        sponsorship_dict = {
            "bill_id": bill_id,
            "person_id": person_id,
            "classification": classification,
            "sponsorship_date": _parse_optional_date(el.findtext("sponsorshipDate")),
            "sponsorship_withdrawn_date": _parse_optional_date(
                el.findtext("sponsorshipWithdrawnDate")
            ),
            "is_original_cosponsor": _parse_optional_bool(el.findtext("isOriginalCosponsor")),
            "source_name": provenance.source_name if provenance else None,
            "source_url": provenance.source_url if provenance else None,
            "source_retrieved_at": provenance.retrieved_at if provenance else None,
        }
        return person_dict, sponsorship_dict

    # ------------------------------------------------------------------
    # Per-bill detail enrichment (actions + cosponsors from detail API)
    # ------------------------------------------------------------------

    async def enrich_bills(self, batch_size: int = 50, concurrency: int = 10) -> None:
        """Fetch per-bill details for bills missing action history.

        This is a second pass after the list fetch. Bills that already have
        actions in bill_actions are skipped (resumability). Uses bounded
        concurrency for HTTP fetches while keeping DB writes sequential.
        """
        if not settings.congress_api_key:
            logger.warning("Cannot enrich without CONGRESS_API_KEY")
            return

        session_id = f"us-{self.congress}"

        # Find bills needing enrichment: bills classified as 'bill' with no actions
        enriched_bill_ids = select(BillAction.bill_id).distinct()
        stmt = (
            select(Bill.id, Bill.congress_bill_id)
            .where(Bill.session_id == session_id)
            .where(Bill.congress_bill_id.is_not(None))
            .where(Bill.classification.op("@>")(["bill"]))
            .where(~Bill.id.in_(enriched_bill_ids))
        )
        result = await self.session.execute(stmt)
        bills_to_enrich = result.all()

        total = len(bills_to_enrich)
        if total == 0:
            logger.info("All bills for Congress %d already enriched", self.congress)
            return

        logger.info(
            "Enriching %d bills for Congress %d (concurrency=%d)",
            total,
            self.congress,
            concurrency,
        )
        enriched = 0
        sem = asyncio.Semaphore(concurrency)

        async def _enrich_one(bill_id: str, congress_bill_id: str) -> dict | None:
            """Fetch actions + cosponsors for one bill (HTTP only, no DB writes)."""
            bill_type, bill_number = _parse_bill_type_number(congress_bill_id)
            if not bill_number:
                return None
            async with sem:
                actions_data = await self._fetch_actions_json(bill_type, bill_number)
                cosponsors_data = await self._fetch_cosponsors_json(bill_type, bill_number)
            return {
                "bill_id": bill_id,
                "bill_type": bill_type,
                "bill_number": bill_number,
                "actions": actions_data,
                "cosponsors": cosponsors_data,
                "cosponsors_source_url": (
                    f"{CONGRESS_API_BASE}/bill/{self.congress}/{bill_type}/{bill_number}/cosponsors"
                ),
            }

        for i in range(0, total, batch_size):
            batch = bills_to_enrich[i : i + batch_size]

            # Fetch all detail data concurrently (HTTP only)
            tasks = [_enrich_one(bid, cbid) for bid, cbid in batch]
            results = await asyncio.gather(*tasks, return_exceptions=True)

            # Write to DB sequentially (shared session, requires await)
            for res in results:
                if isinstance(res, Exception) or res is None:
                    continue
                await self._process_actions_data(res["bill_id"], res["actions"])
                await self._process_cosponsors_data(
                    res["bill_id"],
                    res["cosponsors"],
                    source_url=res["cosponsors_source_url"],
                )
                enriched += 1

            await self.session.commit()
            done = min(i + batch_size, total)
            logger.info("Enriched %d/%d bills", done, total)

        logger.info(
            "Enrichment complete: %d bills enriched for Congress %d", enriched, self.congress
        )

    async def _fetch_actions_json(self, bill_type: str, bill_number: str) -> list:
        """Fetch actions JSON from Congress.gov (HTTP only, no DB writes)."""
        url = f"{CONGRESS_API_BASE}/bill/{self.congress}/{bill_type}/{bill_number}/actions"
        params = {"api_key": settings.congress_api_key, "limit": 250, "format": "json"}
        try:
            resp = await self._rate_limited_get(url, params=params)
            return resp.json().get("actions", [])
        except httpx.HTTPError:
            logger.warning("Failed to fetch actions for %s/%s", bill_type, bill_number)
            return []

    async def _fetch_cosponsors_json(self, bill_type: str, bill_number: str) -> list:
        """Fetch cosponsors JSON from Congress.gov (HTTP only, no DB writes)."""
        url = f"{CONGRESS_API_BASE}/bill/{self.congress}/{bill_type}/{bill_number}/cosponsors"
        limit = _COSPONSOR_PAGE_LIMIT
        offset = 0
        cosponsors: list[dict] = []
        seen_page_signatures: set[str] = set()
        try:
            while True:
                params = {
                    "api_key": settings.congress_api_key,
                    "limit": limit,
                    "offset": offset,
                    "format": "json",
                }
                resp = await self._rate_limited_get(url, params=params)
                body = resp.json()
                page = body.get("cosponsors", [])
                if not isinstance(page, list):
                    raise ValueError("Congress.gov cosponsors payload is not a list")
                page_signature = content_hash(
                    json.dumps(page, sort_keys=True, separators=(",", ":"))
                )
                if page and page_signature in seen_page_signatures:
                    raise ValueError(f"repeated cosponsor page for {bill_type}/{bill_number}")
                seen_page_signatures.add(page_signature)
                cosponsors.extend(page)
                pagination = body.get("pagination", {})
                total = pagination.get("countIncludingWithdrawnCosponsors")
                if isinstance(total, str) and total.isdigit():
                    total = int(total)
                if not isinstance(total, int) or isinstance(total, bool):
                    total = pagination.get("count")
                if isinstance(total, str) and total.isdigit():
                    total = int(total)
                if isinstance(total, bool) or not isinstance(total, int) or total < 0:
                    total = None
                if (
                    not page
                    or len(page) < limit
                    or (isinstance(total, int) and len(cosponsors) >= total)
                ):
                    return cosponsors
                if len(cosponsors) >= _MAX_COSPONSOR_RECORDS:
                    raise ValueError(
                        f"cosponsor pagination exceeds {_MAX_COSPONSOR_RECORDS} records"
                    )
                offset += len(page)
        except httpx.HTTPError:
            logger.warning("Failed to fetch cosponsors for %s/%s", bill_type, bill_number)
            return []

    async def _process_actions_data(self, bill_id: str, actions: list) -> None:
        """Upsert actions and update bill status from action list."""
        if not actions:
            return

        action_values = []
        best_status = "introduced"
        for i, action in enumerate(actions):
            action_date_str = action.get("actionDate")
            action_text = action.get("text", "")
            if not action_date_str or not action_text:
                continue
            try:
                action_date = date.fromisoformat(action_date_str)
            except ValueError:
                continue

            action_values.append(
                {
                    "bill_id": bill_id,
                    "action_date": action_date,
                    "description": action_text,
                    "action_order": i,
                    "chamber": action.get("sourceSystem", {}).get("name", ""),
                }
            )

            action_status = normalize_bill_status(action_text)
            if STATUS_PRECEDENCE.get(action_status, 0) > STATUS_PRECEDENCE.get(best_status, 0):
                best_status = action_status

        if action_values:
            stmt = pg_insert(BillAction).values(action_values)
            stmt = stmt.on_conflict_do_nothing(
                index_elements=["bill_id", "action_date", "description"],
            )
            await self.session.execute(stmt)

        await self.session.execute(
            sa_update(Bill).where(Bill.id == bill_id).values(status=best_status)
        )

    async def _process_cosponsors_data(
        self, bill_id: str, cosponsors: list, *, source_url: str | None = None
    ) -> None:
        """Upsert cosponsor Person + Sponsorship records from JSON data."""
        if not cosponsors:
            return

        person_values = []
        sponsorship_values = []

        retrieved_at = datetime.now(tz=UTC)
        source_url = source_url or f"{CONGRESS_API_BASE}/bill/{self.congress}/cosponsors"
        provenance = SponsorshipProvenance(
            source_name="congress.gov-api",
            source_url=source_url,
            retrieved_at=retrieved_at,
        )
        for cosponsor in cosponsors:
            person, sponsorship = _extract_json_cosponsor_values(
                cosponsor,
                bill_id,
                provenance=provenance,
            )
            if person is not None:
                person_values.append(person)
                sponsorship_values.append(sponsorship)

        await self._upsert_people_and_sponsorships(person_values, sponsorship_values)

    # ------------------------------------------------------------------
    # Bill-text corpus backfill (GovInfo BILLS bulkdata -> bill_texts)
    # ------------------------------------------------------------------

    async def backfill_bill_texts(
        self, doc_classes: tuple[str, ...] = ("hr", "s"), limit: int | None = None
    ) -> dict:
        """Rebuild the introduced bill-text corpus for self.congress from GovInfo BILLS bulkdata.

        Deletes the congress's existing bill_texts (homogeneous rebuild from the one extractor),
        downloads the per-(session, type) USLM ZIPs, attaches introduced text only to bills
        already present, and batch-upserts. Returns a coverage report. Deterministic -- a re-run
        reconstructs the same corpus (resumable by reconstruction). `limit` caps total rows for
        smoke runs.
        """
        await self.start_run("text")
        session_id = f"us-{self.congress}"
        try:
            known_rows = (
                await self.session.execute(select(Bill.id).where(Bill.session_id == session_id))
            ).all()
            known_bill_ids = {row[0] for row in known_rows}

            # Delete-and-rebuild: drop ALL existing text for the congress so the corpus is
            # homogeneous (one extractor); scoped via subquery on the congress's bills.
            await self.session.execute(
                sa_delete(BillText).where(
                    BillText.bill_id.in_(select(Bill.id).where(Bill.session_id == session_id))
                )
            )
            await self.session.commit()

            sessions = await self._fetch_bills_sessions()
            totals = {"entries": 0, "introduced": 0, "resolved": 0, "missed": 0, "errors": 0}
            inserted = 0
            for session in sessions:
                for doc_class in doc_classes:
                    if limit is not None and inserted >= limit:
                        break
                    remaining = None if limit is None else limit - inserted
                    zip_bytes = await self._download_bills_zip(session, doc_class)
                    if zip_bytes is None:
                        continue
                    rows, stats = _bill_text_rows_from_zip(
                        zip_bytes, self.congress, session, doc_class, known_bill_ids, remaining
                    )
                    inserted += await self._insert_bill_text_rows(rows)
                    for key in totals:
                        totals[key] += stats[key]
                if limit is not None and inserted >= limit:
                    break

            coverage = await self._bill_text_coverage(session_id)
            report = {**totals, "inserted": inserted, **coverage}
            if self.run:
                self.run.records_created = inserted
                self.run.metadata_ = report
            await self.finish_run("completed")
            logger.info("Bill-text backfill for Congress %d complete: %s", self.congress, report)
            return report
        except Exception as e:
            logger.error("Bill-text backfill failed: %s", e)
            await self.finish_run("failed")
            raise

    async def _fetch_bills_sessions(self) -> list[str]:
        """Enumerate the congress's session numbers from the BILLS bulkdata listing."""
        url = GOVINFO_BILLS_LISTING_URL.format(congress=self.congress)
        resp = await self.client.get(
            url, headers={"Accept": "application/json"}, follow_redirects=True
        )
        resp.raise_for_status()
        sessions = _parse_sessions_from_listing(resp.json())
        if not sessions:
            raise RuntimeError(f"No BILLS sessions found for Congress {self.congress}")
        return sessions

    async def _download_bills_zip(self, session: str, doc_class: str) -> bytes | None:
        """Download one BILLS bulkdata ZIP. A 404 (no such session/type) is skipped; other
        HTTP errors fail the run loudly."""
        url = GOVINFO_BILLS_ZIP_URL.format(
            congress=self.congress, session=session, doc_class=doc_class
        )
        try:
            resp = await self.client.get(url, follow_redirects=True, timeout=180.0)
            resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                logger.warning(
                    "No BILLS ZIP for %d/%s/%s (404) -- skipping", self.congress, session, doc_class
                )
                return None
            raise
        return resp.content

    async def _insert_bill_text_rows(self, rows: list[dict], batch_size: int = 200) -> int:
        """Batch-upsert BillText rows (on_conflict_do_nothing backstop). Returns rows inserted."""
        inserted = 0
        for i in range(0, len(rows), batch_size):
            batch = rows[i : i + batch_size]
            async with self.session.begin_nested():
                stmt = pg_insert(BillText).values(batch)
                stmt = stmt.on_conflict_do_nothing(index_elements=["id"])
                result = await self.session.execute(stmt)
            inserted += result.rowcount
        if rows:
            await self.session.commit()
        return inserted

    async def _bill_text_coverage(self, session_id: str) -> dict:
        """Coverage = distinct bills with text / distinct HR+S ('bill'-class) bills in the congress.

        Measured from rows present (not rows inserted), so an idempotent re-run still reports
        the true corpus size.
        """
        denom = (
            await self.session.execute(
                select(func.count())
                .select_from(Bill)
                .where(Bill.session_id == session_id, Bill.classification.op("@>")(["bill"]))
            )
        ).scalar_one()
        present = (
            await self.session.execute(
                select(func.count(func.distinct(BillText.bill_id)))
                .select_from(BillText)
                .join(Bill, Bill.id == BillText.bill_id)
                .where(Bill.session_id == session_id)
            )
        ).scalar_one()
        pct = round(100.0 * present / denom, 1) if denom else 0.0
        return {"bills_with_text": present, "distinct_bills_hr_s": denom, "coverage_pct": pct}

    async def close(self) -> None:
        await self.client.aclose()
