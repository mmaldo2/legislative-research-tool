"""Deterministic, network-free source builder for historical bill case briefs.

The builder consumes only digest-pinned GovInfo BILLSTATUS archives and
digest-pinned official roll-call XML files.  It deliberately stops at an
operator construction pool: selecting and publishing the held-out inventory is
owned by later freeze stages.
"""

from __future__ import annotations

import json
import re
import zipfile
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path, PurePosixPath
from typing import Any

import defusedxml.ElementTree as SafeET

from lab.eval_v2.bill_case_brief import (
    ArchivePin,
    EvidenceRecord,
    EvidenceType,
    SourceBinding,
    SourceCustodyReceipt,
    admit_records,
    atomize_sponsorship_episode,
    build_construction_pool,
    canonical_json_bytes,
    logical_members_sha256,
    sha256_bytes,
    sha256_file,
    sponsorship_state_at_cutoff,
    verify_source_custody,
)
from src.ingestion.normalizer import generate_bill_id, normalize_identifier
from src.ingestion.vote_parsers import (
    CHAMBER_HOUSE,
    CHAMBER_SENATE,
    OPTION_BUCKETS,
    house_vote_event_id,
    is_bill_ref,
    normalize_vote_option,
    normalize_vote_ref,
    parse_house_roll_xml,
    parse_senate_vote_xml,
    senate_vote_event_id,
)

SOURCE_INPUT_SCHEMA_VERSION = "bill-case-brief-source-input/v2"
SOURCE_MANIFEST_SCHEMA_VERSION = "bill-case-brief-source-manifest/v1"
VOTE_INVENTORY_SCHEMA_VERSION = "bill-case-brief-vote-inventory/v1"


class CandidateIneligibleError(ValueError):
    def __init__(self, bill_id: str, reason: str) -> None:
        super().__init__(reason)
        self.bill_id = bill_id
        self.reason = reason


@dataclass(frozen=True, slots=True)
class ArchiveMemberPin:
    path: str
    bytes: int
    sha256: str


@dataclass(frozen=True, slots=True)
class BillStatusArchivePin:
    path: str
    bytes: int
    sha256: str
    bill_type: str
    members: tuple[ArchiveMemberPin, ...] = ()

    def archive_pin(self) -> ArchivePin:
        return ArchivePin(path=self.path, bytes=self.bytes, sha256=self.sha256)


@dataclass(frozen=True, slots=True)
class VoteXmlPin:
    path: str
    bytes: int
    sha256: str
    chamber: str

    def archive_pin(self) -> ArchivePin:
        # A roll-call XML is itself the pinned authoritative file.  SourceBinding
        # uses the same digest for its archive and sole member.
        return ArchivePin(path=self.path, bytes=self.bytes, sha256=self.sha256)


@dataclass(frozen=True, slots=True)
class VoteInventoryPin:
    house_root: str
    senate_root: str
    house_count: int
    senate_count: int
    members_sha256: str


@dataclass(frozen=True, slots=True)
class SourceBuildSpec:
    congress: int
    billstatus_archives: tuple[BillStatusArchivePin, ...]
    vote_files: tuple[VoteXmlPin, ...]
    vote_inventory: VoteInventoryPin
    schema_version: str = SOURCE_INPUT_SCHEMA_VERSION

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> SourceBuildSpec:
        if raw.get("schema_version") != SOURCE_INPUT_SCHEMA_VERSION:
            raise ValueError("source input manifest schema mismatch")
        allowed = {
            "schema_version",
            "congress",
            "billstatus_archives",
            "vote_files",
            "vote_inventory",
        }
        unknown = sorted(set(raw) - allowed)
        if unknown:
            raise ValueError(f"unknown source input fields: {unknown}")
        try:
            congress = int(raw["congress"])
            archives = tuple(
                BillStatusArchivePin(
                    path=item["path"],
                    bytes=item["bytes"],
                    sha256=item["sha256"],
                    bill_type=item["bill_type"],
                    members=tuple(ArchiveMemberPin(**member) for member in item.get("members", ())),
                )
                for item in raw["billstatus_archives"]
            )
            votes = tuple(VoteXmlPin(**item) for item in raw.get("vote_files", ()))
            inventory = VoteInventoryPin(**raw["vote_inventory"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("invalid source input manifest") from exc
        if congress <= 0:
            raise ValueError("congress must be positive")
        if not archives:
            raise ValueError("at least one BILLSTATUS archive is required")
        paths = [item.path for item in (*archives, *votes)]
        if len(paths) != len(set(paths)):
            raise ValueError("source input paths must be unique")
        for archive in archives:
            if not re.fullmatch(r"[a-z]+", archive.bill_type):
                raise ValueError(f"invalid BILLSTATUS bill type: {archive.bill_type}")
            member_paths = [member.path for member in archive.members]
            if len(member_paths) != len(set(member_paths)):
                raise ValueError(f"duplicate member pins in archive: {archive.path}")
        for vote in votes:
            if vote.chamber not in {CHAMBER_HOUSE, CHAMBER_SENATE}:
                raise ValueError(f"invalid vote chamber: {vote.chamber}")
        _validate_vote_inventory_contract(votes, inventory)
        return cls(
            congress=congress,
            billstatus_archives=archives,
            vote_files=votes,
            vote_inventory=inventory,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "congress": self.congress,
            "billstatus_archives": [
                {
                    "path": item.path,
                    "bytes": item.bytes,
                    "sha256": item.sha256,
                    "bill_type": item.bill_type,
                    "members": [asdict(member) for member in item.members],
                }
                for item in self.billstatus_archives
            ],
            "vote_files": [asdict(item) for item in self.vote_files],
            "vote_inventory": asdict(self.vote_inventory),
        }


def vote_inventory_sha256(votes: tuple[VoteXmlPin, ...]) -> str:
    payload = {
        "schema_version": VOTE_INVENTORY_SCHEMA_VERSION,
        "members": [
            asdict(vote) for vote in sorted(votes, key=lambda item: (item.chamber, item.path))
        ],
    }
    return sha256_bytes(canonical_json_bytes(payload))


def _validate_vote_inventory_contract(
    votes: tuple[VoteXmlPin, ...], inventory: VoteInventoryPin
) -> None:
    if not inventory.house_root or not inventory.senate_root:
        raise ValueError("vote inventory requires House and Senate roots")
    if inventory.house_root == inventory.senate_root:
        raise ValueError("vote inventory chamber roots must be distinct")
    if inventory.house_count < 0 or inventory.senate_count < 0:
        raise ValueError("vote inventory counts must be non-negative")
    counts = {
        CHAMBER_HOUSE: sum(vote.chamber == CHAMBER_HOUSE for vote in votes),
        CHAMBER_SENATE: sum(vote.chamber == CHAMBER_SENATE for vote in votes),
    }
    expected_counts = {
        CHAMBER_HOUSE: inventory.house_count,
        CHAMBER_SENATE: inventory.senate_count,
    }
    if counts != expected_counts:
        raise ValueError(
            f"vote inventory count mismatch: expected {expected_counts}, observed {counts}"
        )
    observed_digest = vote_inventory_sha256(votes)
    if observed_digest != inventory.members_sha256:
        raise ValueError("vote inventory member digest mismatch")
    roots = {
        CHAMBER_HOUSE: PurePosixPath(inventory.house_root.replace("\\", "/")),
        CHAMBER_SENATE: PurePosixPath(inventory.senate_root.replace("\\", "/")),
    }
    for chamber, root in roots.items():
        if root.is_absolute() or ".." in root.parts or not root.parts:
            raise ValueError(f"vote inventory root escapes source root: {root}")
        for vote in (item for item in votes if item.chamber == chamber):
            vote_path = PurePosixPath(vote.path.replace("\\", "/"))
            if not vote_path.is_relative_to(root):
                raise ValueError(f"{chamber} vote is outside its inventory root: {vote.path}")


@dataclass(frozen=True, slots=True)
class BuiltSourceBundle:
    source_manifest: Mapping[str, Any]
    construction_pool: Mapping[str, Any]
    records: tuple[EvidenceRecord, ...]
    bill_identities: Mapping[str, Mapping[str, Any]]


def load_source_build_spec(path: Path) -> SourceBuildSpec:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read source input manifest: {path}") from exc
    if not isinstance(raw, dict):
        raise ValueError("source input manifest must be a JSON object")
    return SourceBuildSpec.from_dict(raw)


def _safe_path(root: Path, relative: str) -> Path:
    pure = PurePosixPath(relative.replace("\\", "/"))
    if pure.is_absolute() or ".." in pure.parts or not pure.parts:
        raise ValueError(f"source path escapes source root: {relative}")
    candidate = (root / Path(*pure.parts)).resolve()
    resolved_root = root.resolve()
    if candidate != resolved_root and resolved_root not in candidate.parents:
        raise ValueError(f"source path escapes source root: {relative}")
    return candidate


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(element: SafeET.Element, name: str) -> SafeET.Element | None:
    return next((item for item in element if _local_name(item.tag) == name), None)


def _text(element: SafeET.Element, name: str, *, required: bool = False) -> str | None:
    child = _child(element, name)
    value = "" if child is None or child.text is None else child.text.strip()
    if required and not value:
        raise ValueError(f"missing required BILLSTATUS field: {name}")
    return value or None


def _items(element: SafeET.Element, container_name: str) -> list[SafeET.Element]:
    container = _child(element, container_name)
    if container is None:
        return []
    return [item for item in container if _local_name(item.tag) == "item"]


def _parse_date(raw: str | None, *, label: str) -> date:
    if not raw:
        raise ValueError(f"missing date for {label}")
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError(f"invalid date for {label}: {raw}") from exc


def _parse_optional_date(raw: str | None, *, label: str) -> date | None:
    return None if not raw else _parse_date(raw, label=label)


def _parse_optional_bool(raw: str | None, *, label: str) -> bool | None:
    if raw is None:
        return None
    normalized = raw.casefold()
    if normalized == "true":
        return True
    if normalized == "false":
        return False
    raise ValueError(f"invalid boolean for {label}: {raw}")


def _bill_id(congress: int, identifier: str) -> str:
    return generate_bill_id("us", f"us-{congress}", identifier)


def _binding(
    *, authority: str, archive_sha256: str, member_path: str, member_sha256: str, locator: str
) -> SourceBinding:
    return SourceBinding(
        authority=authority,
        archive_sha256=archive_sha256,
        member_path=member_path,
        member_sha256=member_sha256,
        locator=locator,
    )


def _parse_bill_member(
    *,
    raw: bytes,
    member_path: str,
    member_sha256: str,
    archive: BillStatusArchivePin,
    congress: int,
) -> tuple[dict[str, Any], list[EvidenceRecord]]:
    try:
        root = SafeET.fromstring(raw)
    except (SafeET.ParseError, UnicodeError) as exc:
        raise ValueError(f"invalid BILLSTATUS XML: {member_path}") from exc
    bill = next((item for item in root.iter() if _local_name(item.tag) == "bill"), None)
    if bill is None:
        raise ValueError(f"BILLSTATUS XML has no bill element: {member_path}")
    member_congress = _text(bill, "congress", required=True)
    if member_congress != str(congress):
        raise ValueError(f"cross-congress BILLSTATUS XML: {member_path}")
    bill_type = (_text(bill, "type") or _text(bill, "billType", required=True) or "").lower()
    if bill_type != archive.bill_type:
        raise ValueError(f"cross-type BILLSTATUS XML: {member_path}")
    number = _text(bill, "number") or _text(bill, "billNumber", required=True)
    assert number is not None
    if not number.isdigit():
        raise ValueError(f"invalid bill number in {member_path}: {number}")
    identifier = normalize_identifier(f"{bill_type}{number}")
    bill_id = _bill_id(congress, identifier)
    introduced = _parse_date(
        _text(bill, "introducedDate", required=True),
        label=f"{member_path} introducedDate",
    )
    identity = {
        "bill_id": bill_id,
        "jurisdiction_id": "us",
        "session_id": f"us-{congress}",
        "identifier": identifier,
        "introduced_date": introduced.isoformat(),
    }

    records: list[EvidenceRecord] = []
    actions = _items(bill, "actions")
    if not actions:
        raise CandidateIneligibleError(
            bill_id,
            f"BILLSTATUS bill has no actions: {member_path}",
        )
    for order, action in enumerate(actions):
        try:
            action_date = _parse_date(
                _text(action, "actionDate", required=True),
                label=f"{member_path} action[{order}]",
            )
            description = _text(action, "text", required=True)
        except ValueError as exc:
            raise CandidateIneligibleError(
                bill_id,
                f"incomplete dated action: {member_path} action[{order}]",
            ) from exc
        source_system = _child(action, "sourceSystem")
        chamber = (_text(source_system, "chamber") if source_system is not None else None) or _text(
            action, "chamber"
        )
        if chamber is None:
            source_name = (
                _text(source_system, "name") if source_system is not None else None
            ) or ""
            source_name = source_name.casefold()
            if source_name.startswith("house"):
                chamber = CHAMBER_HOUSE
            elif source_name.startswith("senate"):
                chamber = CHAMBER_SENATE
        if chamber is None:
            recorded_votes = _child(action, "recordedVotes")
            recorded_chambers = {
                value.casefold()
                for vote in (recorded_votes or ())
                if (value := _text(vote, "chamber")) is not None
            }
            if len(recorded_chambers) == 1:
                chamber = recorded_chambers.pop()
        payload: dict[str, Any] = {"description": description}
        if chamber:
            payload["chamber"] = chamber.casefold()
        records.append(
            EvidenceRecord.create(
                record_type=EvidenceType.ACTION,
                bill_id=bill_id,
                effective_date=action_date,
                action_order=order,
                payload=payload,
                source=_binding(
                    authority="govinfo-billstatus",
                    archive_sha256=archive.sha256,
                    member_path=member_path,
                    member_sha256=member_sha256,
                    locator=f"bill/actions/item[{order + 1}]",
                ),
            )
        )

    sponsors = _items(bill, "sponsors")
    if len(sponsors) != 1:
        raise CandidateIneligibleError(
            bill_id,
            f"historical primary sponsor is not unique: {member_path}",
        )
    sponsor = sponsors[0]
    sponsor_id = _text(sponsor, "bioguideId", required=True)
    raw_sponsor_date = _text(sponsor, "sponsorshipDate")
    sponsor_date = (
        _parse_date(raw_sponsor_date, label=f"{member_path} primary sponsor")
        if raw_sponsor_date is not None
        else introduced
    )
    # GovInfo frequently omits a sponsor date and occasionally records the first
    # action on a later administrative date.  The direct, unique bill-level
    # sponsor plus authoritative introducedDate is the identity assertion; an
    # explicit conflicting sponsor date is not admissible.
    if sponsor_date != introduced:
        raise CandidateIneligibleError(
            bill_id,
            f"primary sponsor is not bound to introduction: {member_path}",
        )
    records.extend(
        atomize_sponsorship_episode(
            bill_id=bill_id,
            person_id=sponsor_id or "",
            classification="primary",
            episode=0,
            sponsorship_date=sponsor_date,
            withdrawn_date=None,
            is_original_cosponsor=None,
            source=_binding(
                authority="govinfo-billstatus",
                archive_sha256=archive.sha256,
                member_path=member_path,
                member_sha256=member_sha256,
                locator="bill/sponsors/item[1]",
            ),
        )
    )

    by_person: dict[str, list[tuple[date, date | None, bool | None, int]]] = defaultdict(list)
    for position, cosponsor in enumerate(_items(bill, "cosponsors"), start=1):
        person_id = _text(cosponsor, "bioguideId", required=True) or ""
        added = _parse_date(
            _text(cosponsor, "sponsorshipDate", required=True),
            label=f"{member_path} cosponsor[{position}]",
        )
        withdrawn = _parse_optional_date(
            _text(cosponsor, "sponsorshipWithdrawnDate"),
            label=f"{member_path} cosponsor[{position}] withdrawal",
        )
        original = _parse_optional_bool(
            _text(cosponsor, "isOriginalCosponsor"),
            label=f"{member_path} cosponsor[{position}] original flag",
        )
        if added < introduced:
            raise CandidateIneligibleError(
                bill_id,
                f"cosponsorship predates introduction: {member_path}",
            )
        if withdrawn == added:
            raise CandidateIneligibleError(
                bill_id,
                f"same-day sponsorship state is ambiguous: {member_path}/{person_id}",
            )
        by_person[person_id].append((added, withdrawn, original, position))

    for person_id, raw_episodes in sorted(by_person.items()):
        # Exact duplicate source rows are harmless.  Rows with the same natural
        # addition date but different facts are not.
        episodes = sorted(
            set(raw_episodes),
            key=lambda item: (item[0], item[1] or date.max, item[3]),
        )
        by_start: dict[date, set[tuple[date | None, bool | None]]] = defaultdict(set)
        for added, withdrawn, original, _ in episodes:
            by_start[added].add((withdrawn, original))
        if any(len(values) != 1 for values in by_start.values()):
            raise CandidateIneligibleError(
                bill_id,
                f"conflicting sponsorship natural key: {member_path}/{person_id}",
            )
        unique = []
        seen_facts: set[tuple[date, date | None, bool | None]] = set()
        for row in episodes:
            facts = row[:3]
            if facts not in seen_facts:
                unique.append(row)
                seen_facts.add(facts)
        for episode, (added, withdrawn, original, position) in enumerate(unique):
            if episode:
                previous_withdrawn = unique[episode - 1][1]
                if previous_withdrawn is None or previous_withdrawn >= added:
                    raise CandidateIneligibleError(
                        bill_id,
                        (
                            "overlapping or unordered sponsorship episodes: "
                            f"{member_path}/{person_id}"
                        ),
                    )
            records.extend(
                atomize_sponsorship_episode(
                    bill_id=bill_id,
                    person_id=person_id,
                    classification="original-cosponsor" if original else "cosponsor",
                    episode=episode,
                    sponsorship_date=added,
                    withdrawn_date=withdrawn,
                    is_original_cosponsor=original,
                    source=_binding(
                        authority="govinfo-billstatus",
                        archive_sha256=archive.sha256,
                        member_path=member_path,
                        member_sha256=member_sha256,
                        locator=f"bill/cosponsors/item[{position}]",
                    ),
                )
            )

    # This validates uniqueness of the primary sponsor and every sponsorship
    # episode through the bill's latest known sponsorship boundary.
    sponsorship_dates = [
        row.effective_date for row in records if row.record_type is not EvidenceType.ACTION
    ]
    try:
        sponsorship_state_at_cutoff(records, bill_id=bill_id, cutoff=max(sponsorship_dates))
    except ValueError as exc:
        raise CandidateIneligibleError(bill_id, str(exc)) from exc
    return identity, records


def _read_billstatus_archives(
    source_root: Path, spec: SourceBuildSpec
) -> tuple[
    dict[str, Mapping[str, Any]],
    list[EvidenceRecord],
    dict[str, bytes],
    list[dict[str, Any]],
    list[dict[str, str]],
]:
    identities: dict[str, Mapping[str, Any]] = {}
    records: list[EvidenceRecord] = []
    logical_members: dict[str, bytes] = {}
    member_receipts: list[dict[str, Any]] = []
    rejections: list[dict[str, str]] = []
    for archive in sorted(spec.billstatus_archives, key=lambda item: item.path):
        path = _safe_path(source_root, archive.path)
        try:
            zipped = zipfile.ZipFile(path)
        except (OSError, zipfile.BadZipFile) as exc:
            raise ValueError(f"invalid BILLSTATUS ZIP: {archive.path}") from exc
        with zipped:
            names = [
                item.filename
                for item in zipped.infolist()
                if item.filename.lower().endswith(".xml")
            ]
            if not names:
                raise ValueError(f"BILLSTATUS ZIP has no XML members: {archive.path}")
            if len(names) != len(set(names)):
                raise ValueError(f"BILLSTATUS ZIP has duplicate member names: {archive.path}")
            expected_members = {member.path: member for member in archive.members}
            if expected_members and set(names) != set(expected_members):
                raise ValueError(f"BILLSTATUS member manifest mismatch: {archive.path}")
            sorted_names = sorted(names)
            member_bytes = []
            for name in sorted_names:
                try:
                    member_bytes.append((name, zipped.read(name)))
                except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
                    raise ValueError(f"cannot read BILLSTATUS member: {name}") from exc
        for name, raw in member_bytes:
            pure_name = PurePosixPath(name)
            if pure_name.is_absolute() or ".." in pure_name.parts:
                raise ValueError(f"unsafe BILLSTATUS member path: {name}")
            member_sha256 = sha256_bytes(raw)
            member_pin = expected_members.get(name)
            if member_pin is not None:
                if len(raw) != member_pin.bytes:
                    raise ValueError(f"BILLSTATUS member size mismatch: {archive.path}#{name}")
                if member_sha256 != member_pin.sha256:
                    raise ValueError(f"BILLSTATUS member digest mismatch: {archive.path}#{name}")
            archive_path = PurePosixPath(archive.path).as_posix()
            logical_path = f"billstatus/{archive_path}/{pure_name.as_posix()}"
            try:
                identity, member_records = _parse_bill_member(
                    raw=raw,
                    member_path=logical_path,
                    member_sha256=member_sha256,
                    archive=archive,
                    congress=spec.congress,
                )
            except CandidateIneligibleError as exc:
                rejections.append(
                    {
                        "bill_id": exc.bill_id,
                        "member_path": logical_path,
                        "reason": exc.reason,
                    }
                )
            else:
                bill_id = str(identity["bill_id"])
                previous = identities.get(bill_id)
                if previous is not None and previous != identity:
                    raise ValueError(f"conflicting bill identity: {bill_id}")
                if previous is not None:
                    raise ValueError(f"duplicate bill across BILLSTATUS archives: {bill_id}")
                identities[bill_id] = identity
                records.extend(member_records)
            logical_members[logical_path] = raw
            member_receipts.append(
                {
                    "authority": "govinfo-billstatus",
                    "archive_path": archive.path,
                    "archive_sha256": archive.sha256,
                    "member_path": logical_path,
                    "bytes": len(raw),
                    "sha256": member_sha256,
                }
            )
    return identities, records, logical_members, member_receipts, rejections


def _parse_vote(
    *, raw: bytes, pin: VoteXmlPin, congress: int, member_path: str
) -> EvidenceRecord | None:
    try:
        xml = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError(f"roll-call XML is not UTF-8: {pin.path}") from exc
    parsed = (
        parse_house_roll_xml(xml) if pin.chamber == CHAMBER_HOUSE else parse_senate_vote_xml(xml)
    )
    if parsed is None:
        raise ValueError(f"unparseable roll-call XML: {pin.path}")
    if parsed.chamber != pin.chamber or parsed.congress != congress:
        raise ValueError(f"roll-call scope mismatch: {pin.path}")
    if parsed.vote_date is None:
        raise ValueError(f"roll-call has no authoritative date: {pin.path}")
    if not is_bill_ref(parsed.legis_num):
        return None
    if set(parsed.official) != set(OPTION_BUCKETS):
        raise ValueError(f"roll-call lacks complete official tallies: {pin.path}")
    computed = dict.fromkeys(OPTION_BUCKETS, 0)
    for _, raw_option in parsed.casts:
        option = normalize_vote_option(raw_option)
        computed[option] += 1
    if computed != parsed.official:
        raise ValueError(f"roll-call official tally does not reconcile: {pin.path}")
    identifier = normalize_vote_ref(parsed.legis_num or "")
    bill_id = _bill_id(congress, identifier)
    if pin.chamber == CHAMBER_HOUSE:
        event_id = house_vote_event_id(congress, parsed.vote_date.year, parsed.rollcall_num)
    else:
        try:
            session = int(parsed.session or "")
        except ValueError as exc:
            raise ValueError(f"Senate roll-call has invalid session: {pin.path}") from exc
        event_id = senate_vote_event_id(congress, session, parsed.rollcall_num)
    payload = {
        "vote_event_id": event_id,
        "identifier": identifier,
        "chamber": parsed.chamber,
        "rollcall_number": parsed.rollcall_num,
        "session": parsed.session,
        "question": parsed.vote_question,
        "vote_type": parsed.vote_type,
        "result": parsed.vote_result,
        "tallies": dict(sorted(parsed.official.items())),
    }
    return EvidenceRecord.create(
        record_type=EvidenceType.VOTE,
        bill_id=bill_id,
        effective_date=parsed.vote_date,
        payload=payload,
        source=_binding(
            authority=(
                "clerk-house-rollcall" if pin.chamber == CHAMBER_HOUSE else "senate-lis-rollcall"
            ),
            archive_sha256=pin.sha256,
            member_path=member_path,
            member_sha256=pin.sha256,
            locator="vote-metadata" if pin.chamber == CHAMBER_HOUSE else "roll_call_vote",
        ),
    )


def _read_vote_files(
    source_root: Path,
    spec: SourceBuildSpec,
    identities: Mapping[str, Mapping[str, Any]],
    rejected_bill_ids: set[str],
) -> tuple[list[EvidenceRecord], dict[str, bytes], list[dict[str, Any]]]:
    records: list[EvidenceRecord] = []
    logical_members: dict[str, bytes] = {}
    receipts: list[dict[str, Any]] = []
    natural: dict[tuple[str, str], bytes] = {}
    for pin in sorted(spec.vote_files, key=lambda item: item.path):
        path = _safe_path(source_root, pin.path)
        raw = path.read_bytes()
        logical_path = f"rollcalls/{PurePosixPath(pin.path).as_posix()}"
        record = _parse_vote(raw=raw, pin=pin, congress=spec.congress, member_path=logical_path)
        logical_members[logical_path] = raw
        receipts.append(
            {
                "authority": (
                    "clerk-house-rollcall"
                    if pin.chamber == CHAMBER_HOUSE
                    else "senate-lis-rollcall"
                ),
                "archive_path": pin.path,
                "archive_sha256": pin.sha256,
                "member_path": logical_path,
                "bytes": len(raw),
                "sha256": sha256_bytes(raw),
            }
        )
        if record is None:
            continue
        if record.bill_id not in identities:
            if record.bill_id in rejected_bill_ids:
                continue
            raise ValueError(f"bill-linked roll call has no pinned bill identity: {pin.path}")
        natural_key = (record.bill_id, str(record.payload["vote_event_id"]))
        canonical = canonical_json_bytes(record.to_dict())
        previous = natural.get(natural_key)
        if previous is not None and previous != canonical:
            raise ValueError(f"conflicting vote natural key: {natural_key}")
        natural[natural_key] = canonical
        records.append(record)
    return records, logical_members, receipts


def _verify_vote_inventory_files(source_root: Path, spec: SourceBuildSpec) -> None:
    expected = {PurePosixPath(pin.path).as_posix() for pin in spec.vote_files}
    observed: set[str] = set()
    for relative_root in (
        spec.vote_inventory.house_root,
        spec.vote_inventory.senate_root,
    ):
        inventory_root = _safe_path(source_root, relative_root)
        if not inventory_root.is_dir():
            raise ValueError(f"missing vote inventory root: {relative_root}")
        for path in inventory_root.rglob("*.xml"):
            if not path.is_file():
                continue
            relative = path.resolve().relative_to(source_root.resolve()).as_posix()
            if relative in observed:
                raise ValueError(f"duplicate vote inventory member: {relative}")
            observed.add(relative)
    missing = sorted(expected - observed)
    extra = sorted(observed - expected)
    if missing or extra:
        raise ValueError(
            f"vote inventory membership mismatch: missing={missing[:5]}, extra={extra[:5]}"
        )


def build_source_bundle(
    *,
    source_root: Path,
    spec: SourceBuildSpec,
    foundation_revision: str,
    expected_foundation_revision: str,
    foundation_clean: bool,
    migration_head: str,
    expected_migration_head: str,
) -> BuiltSourceBundle:
    """Verify custody and build deterministic artifacts without writing files."""

    _verify_vote_inventory_files(source_root, spec)
    pins = tuple(item.archive_pin() for item in (*spec.billstatus_archives, *spec.vote_files))
    custody: SourceCustodyReceipt = verify_source_custody(
        archive_root=source_root,
        archives=pins,
        foundation_revision=foundation_revision,
        expected_foundation_revision=expected_foundation_revision,
        foundation_clean=foundation_clean,
        migration_head=migration_head,
        expected_migration_head=expected_migration_head,
        extraction_mode="archive-only",
    )
    identities, bill_records, bill_members, bill_receipts, rejections = _read_billstatus_archives(
        source_root, spec
    )
    vote_records, vote_members, vote_receipts = _read_vote_files(
        source_root,
        spec,
        identities,
        {row["bill_id"] for row in rejections},
    )
    all_members = {**bill_members, **vote_members}
    if len(all_members) != len(bill_members) + len(vote_members):
        raise ValueError("logical source member path collision")
    records = admit_records((*bill_records, *vote_records))
    pool = build_construction_pool(
        custody=custody,
        records=records,
        bill_identities=identities,
    )
    manifest: dict[str, Any] = {
        "schema_version": SOURCE_MANIFEST_SCHEMA_VERSION,
        "input_schema_version": spec.schema_version,
        "congress": spec.congress,
        "source_custody": custody.to_dict(),
        "vote_inventory": {
            "schema_version": VOTE_INVENTORY_SCHEMA_VERSION,
            **asdict(spec.vote_inventory),
            "member_count": len(spec.vote_files),
        },
        "members": sorted(
            (*bill_receipts, *vote_receipts), key=lambda item: str(item["member_path"])
        ),
        "logical_members_sha256": logical_members_sha256(all_members),
        "bill_count": len(identities),
        "candidate_rejections": sorted(
            rejections,
            key=lambda row: (row["bill_id"], row["member_path"]),
        ),
        "record_count": len(records),
        "construction_pool_sha256": pool["construction_pool_sha256"],
    }
    manifest["source_manifest_sha256"] = sha256_bytes(canonical_json_bytes(manifest))
    return BuiltSourceBundle(
        source_manifest=manifest,
        construction_pool=pool,
        records=records,
        bill_identities=identities,
    )


def canonical_artifact_bytes(bundle: BuiltSourceBundle) -> dict[str, bytes]:
    return {
        "bill_case_brief_source_manifest.json": (
            canonical_json_bytes(bundle.source_manifest) + b"\n"
        ),
        "bill_case_brief_construction_pool.json": canonical_json_bytes(bundle.construction_pool)
        + b"\n",
    }


def verify_pin_files(source_root: Path, spec: SourceBuildSpec) -> None:
    """Small public preflight useful to callers that do not yet build the pool."""

    for pin in (*spec.billstatus_archives, *spec.vote_files):
        path = _safe_path(source_root, pin.path)
        if not path.is_file():
            raise ValueError(f"missing authoritative source: {pin.path}")
        if path.stat().st_size != pin.bytes:
            raise ValueError(f"authoritative source size mismatch: {pin.path}")
        if sha256_file(path) != pin.sha256:
            raise ValueError(f"authoritative source digest mismatch: {pin.path}")
