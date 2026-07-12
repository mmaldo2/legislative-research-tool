"""Structurally independent pairwise2 gold recomputation over frozen source bytes."""

from __future__ import annotations

import math
import re
from datetime import datetime
from typing import Any

import defusedxml.ElementTree as SafeET
from pydantic import model_validator

from .canonical import sha256_bytes
from .models import ArtifactRef, AuthorityModel, ExecutionMode
from .source_snapshot import (
    AuthoritativeSampleStratum,
    CandidateDisposition,
    CandidateLedger,
    FrozenSourceSnapshot,
    SourceRowRef,
    member_source_refs,
)


class GoldAuditError(ValueError):
    pass


class PairwiseGold(AuthorityModel):
    agreements: int
    shared_events: int

    @model_validator(mode="after")
    def _bounds(self) -> PairwiseGold:
        if self.agreements < 0 or self.shared_events < 0 or self.agreements > self.shared_events:
            raise ValueError("pairwise gold must satisfy 0 <= agreements <= shared_events")
        return self


class GoldAuditItem(AuthorityModel):
    candidate_id: str
    pair: tuple[str, str]
    production: PairwiseGold
    independent: PairwiseGold
    authoritative: PairwiseGold
    source_rows: tuple[SourceRowRef, ...]


class GoldAuditReport(AuthorityModel):
    schema_version: str = "phase1-pairwise2-gold-audit/v1"
    source_snapshot_sha256: str
    methods: tuple[str, ...] = (
        "authoritative_source",
        "production_sql",
        "row_oriented_export",
    )
    items: tuple[GoldAuditItem, ...]
    passed: bool
    execution_mode: ExecutionMode = ExecutionMode.QUALIFICATION_ONLY
    analysis_only: bool = True
    claim_eligible: bool = False


class PairwiseMethodItem(AuthorityModel):
    candidate_id: str
    pair: tuple[str, str]
    production: PairwiseGold
    historical_persisted: PairwiseGold
    independent: PairwiseGold
    source_rows: tuple[SourceRowRef, ...]


class PairwiseMethodAudit(AuthorityModel):
    schema_version: str = "phase1-pairwise2-method-audit/v1"
    source_snapshot_sha256: str
    methods: tuple[str, ...] = (
        "current_production_sql",
        "historical_persisted_output",
        "row_oriented_export",
    )
    source_independence: str = "shared_frozen_ingest"
    items: tuple[PairwiseMethodItem, ...]
    passed: bool
    execution_mode: ExecutionMode = ExecutionMode.QUALIFICATION_ONLY
    analysis_only: bool = True
    claim_eligible: bool = False


class AuthoritativeEventCheck(AuthorityModel):
    event_id: str
    source_url: str
    raw_sha256: str
    raw_casts: int
    compared_casts: int
    mismatches: tuple[str, ...]
    source_rows: tuple[SourceRowRef, ...]


class AuthoritativeSourceAudit(AuthorityModel):
    schema_version: str = "phase1-pairwise2-authoritative-source-audit/v1"
    source_snapshot_sha256: str
    sample_seed: int
    required_sample_size: int
    sample_strata: tuple[AuthoritativeSampleStratum, ...]
    required_event_ids: tuple[str, ...]
    available_required_event_ids: tuple[str, ...]
    supplemental_event_ids: tuple[str, ...]
    missing_required_event_ids: tuple[str, ...]
    checks: tuple[AuthoritativeEventCheck, ...]
    raw_artifacts: tuple[ArtifactRef, ...]
    undetected_error_upper_bound_95: float
    passed_available_checks: bool
    qualification_satisfied: bool
    execution_mode: ExecutionMode = ExecutionMode.QUALIFICATION_ONLY
    analysis_only: bool = True
    claim_eligible: bool = False


class BoundaryEvidence(AuthorityModel):
    boundary_class: str
    entity_tuple: tuple[str, ...]
    detail: str
    source_rows: tuple[SourceRowRef, ...]


class BoundaryAuditReport(AuthorityModel):
    schema_version: str = "phase1-pairwise2-boundary-audit/v1"
    source_snapshot_sha256: str
    required_classes: tuple[str, ...]
    evidence: tuple[BoundaryEvidence, ...]
    missing_classes: tuple[str, ...]
    mutation_classes: tuple[str, ...]
    passed: bool
    execution_mode: ExecutionMode = ExecutionMode.QUALIFICATION_ONLY
    analysis_only: bool = True
    claim_eligible: bool = False


def independent_pairwise_gold(
    snapshot: FrozenSourceSnapshot, person_a: str, person_b: str
) -> dict[str, int]:
    """Fold rows without importing production SQL, query helpers, or generator functions."""
    if person_a == person_b:
        raise GoldAuditError("pairwise gold requires two distinct people")
    positions: dict[str, dict[str, str]] = {person_a: {}, person_b: {}}
    for person_id in positions:
        for source_row in snapshot.vote_rows_for_person(person_id):
            row = source_row["values"]
            event_id = row["vote_event_id"]
            if event_id in positions[person_id]:
                raise GoldAuditError(f"duplicate vote record for {event_id}/{person_id}")
            positions[person_id][event_id] = row["option"]

    shared_events = agreements = 0
    for event_id in sorted(set(positions[person_a]) | set(positions[person_b])):
        option_a = positions[person_a].get(event_id)
        option_b = positions[person_b].get(event_id)
        if option_a not in ("yea", "nay") or option_b not in ("yea", "nay"):
            continue
        shared_events += 1
        agreements += int(option_a == option_b)
    return {"agreements": agreements, "shared_events": shared_events}


def _lineage(
    snapshot: FrozenSourceSnapshot, person_a: str, person_b: str
) -> tuple[SourceRowRef, ...]:
    return member_source_refs(snapshot, (person_a, person_b))


def _gold(value: dict[str, Any], *, label: str, candidate_id: str) -> PairwiseGold:
    try:
        return PairwiseGold.model_validate(value)
    except Exception as exc:
        raise GoldAuditError(f"{candidate_id}: malformed {label} gold: {exc}") from exc


def audit_pairwise_gold(
    snapshot: FrozenSourceSnapshot,
    *,
    pairs: dict[str, tuple[str, str]],
    production_gold: dict[str, dict[str, int]],
    authoritative_checks: dict[str, dict[str, int]],
) -> GoldAuditReport:
    items = []
    for candidate_id, pair in sorted(pairs.items()):
        if candidate_id not in production_gold:
            raise GoldAuditError(f"{candidate_id}: production gold missing")
        if candidate_id not in authoritative_checks:
            raise GoldAuditError(f"{candidate_id}: authoritative check missing")
        independent = _gold(
            independent_pairwise_gold(snapshot, *pair),
            label="independent",
            candidate_id=candidate_id,
        )
        production = _gold(
            production_gold[candidate_id], label="production", candidate_id=candidate_id
        )
        authoritative = _gold(
            authoritative_checks[candidate_id],
            label="authoritative",
            candidate_id=candidate_id,
        )
        if production != independent:
            raise GoldAuditError(
                f"{candidate_id}: production gold mismatch: {production} != {independent}"
            )
        if authoritative != independent:
            raise GoldAuditError(
                f"{candidate_id}: authoritative gold mismatch: {authoritative} != {independent}"
            )
        items.append(
            GoldAuditItem(
                candidate_id=candidate_id,
                pair=pair,
                production=production,
                independent=independent,
                authoritative=authoritative,
                source_rows=_lineage(snapshot, *pair),
            )
        )
    return GoldAuditReport(
        source_snapshot_sha256=snapshot.manifest.snapshot.sha256,
        items=tuple(items),
        passed=True,
    )


def audit_pairwise_methods(
    snapshot: FrozenSourceSnapshot,
    *,
    pairs: dict[str, tuple[str, str]],
    production_gold: dict[str, dict[str, int]],
    historical_gold: dict[str, dict[str, int]],
) -> PairwiseMethodAudit:
    """Compare independent algorithms while explicitly retaining their shared-source label."""
    items = []
    for candidate_id, pair in sorted(pairs.items()):
        if candidate_id not in production_gold:
            raise GoldAuditError(f"{candidate_id}: production gold missing")
        if candidate_id not in historical_gold:
            raise GoldAuditError(f"{candidate_id}: historical gold missing")
        independent = _gold(
            independent_pairwise_gold(snapshot, *pair),
            label="independent",
            candidate_id=candidate_id,
        )
        production = _gold(
            production_gold[candidate_id], label="production", candidate_id=candidate_id
        )
        historical = _gold(
            historical_gold[candidate_id], label="historical", candidate_id=candidate_id
        )
        if production != independent:
            raise GoldAuditError(
                f"{candidate_id}: production gold mismatch: {production} != {independent}"
            )
        if historical != independent:
            raise GoldAuditError(
                f"{candidate_id}: historical gold mismatch: {historical} != {independent}"
            )
        items.append(
            PairwiseMethodItem(
                candidate_id=candidate_id,
                pair=pair,
                production=production,
                historical_persisted=historical,
                independent=independent,
                source_rows=_lineage(snapshot, *pair),
            )
        )
    return PairwiseMethodAudit(
        source_snapshot_sha256=snapshot.manifest.snapshot.sha256,
        items=tuple(items),
        passed=True,
    )


_RAW_OPTIONS = {
    "Yea": "yea",
    "Aye": "yea",
    "Yes": "yea",
    "Nay": "nay",
    "No": "nay",
    "Present": "present",
    "Not Voting": "not_voting",
}
_HOUSE_EVENT = re.compile(r"^us-house-118-(2023|2024)-(\d{4})$")


def _independent_xml_casts(payload: bytes) -> dict[str, Any]:
    try:
        root = SafeET.fromstring(payload)
    except SafeET.ParseError as exc:
        raise GoldAuditError(f"malformed authoritative House XML: {exc}") from exc
    metadata = root.find("vote-metadata")
    if metadata is None:
        raise GoldAuditError("authoritative House XML lacks vote-metadata")
    try:
        congress = int((metadata.findtext("congress") or "").strip())
        roll = int((metadata.findtext("rollcall-num") or "").strip())
    except ValueError as exc:
        raise GoldAuditError("authoritative House XML has invalid congress/roll") from exc
    totals = metadata.find(".//totals-by-vote")
    if totals is None:
        raise GoldAuditError("authoritative House XML lacks totals-by-vote")
    try:
        official = {
            "yea": int(totals.findtext("yea-total") or ""),
            "nay": int(totals.findtext("nay-total") or ""),
            "present": int(totals.findtext("present-total") or ""),
            "not_voting": int(totals.findtext("not-voting-total") or ""),
        }
    except ValueError as exc:
        raise GoldAuditError("authoritative House XML has invalid official totals") from exc
    casts = {}
    for recorded in root.findall(".//recorded-vote"):
        legislator = recorded.find("legislator")
        raw_option = (recorded.findtext("vote") or "").strip()
        bioguide = (legislator.get("name-id") if legislator is not None else "") or ""
        if not bioguide or raw_option not in _RAW_OPTIONS:
            raise GoldAuditError("authoritative House XML contains an unrecognized cast")
        if bioguide in casts:
            raise GoldAuditError(f"authoritative House XML duplicates voter {bioguide}")
        casts[bioguide] = _RAW_OPTIONS[raw_option]
    return {
        "congress": congress,
        "roll": roll,
        "legis_num": re.sub(r"[\s.]", "", metadata.findtext("legis-num") or "").upper(),
        "vote_date": datetime.strptime((metadata.findtext("action-date") or "").strip(), "%d-%b-%Y")
        .date()
        .isoformat(),
        "official": official,
        "casts": casts,
    }


def _required_sample(
    event_ids: tuple[str, ...],
    *,
    seed: int,
    size: int,
    strata: tuple[AuthoritativeSampleStratum, ...],
) -> tuple[str, ...]:
    selected = []
    for stratum in strata:
        if (
            stratum.source != "house-clerk"
            or stratum.congress != "118"
            or stratum.chamber != "house"
        ):
            raise GoldAuditError(f"unsupported authoritative stratum {stratum}")
        frame = [
            event_id
            for event_id in event_ids
            if re.fullmatch(
                rf"us-{stratum.chamber}-{stratum.congress}-{stratum.year}-\d{{4}}", event_id
            )
        ]
        if len(frame) < stratum.allocation:
            raise GoldAuditError(
                f"authoritative stratum {stratum.year} has {len(frame)} events "
                f"for allocation {stratum.allocation}"
            )
        ordered = sorted(
            frame,
            key=lambda event_id: (
                sha256_bytes(
                    f"{seed}:{stratum.source}:{stratum.congress}:"
                    f"{stratum.chamber}:{stratum.year}:{event_id}".encode()
                ),
                event_id,
            ),
        )
        selected.extend(ordered[: stratum.allocation])
    if len(selected) != size or len(set(selected)) != size:
        raise GoldAuditError("authoritative stratified sample size/identity mismatch")
    return tuple(sorted(selected))


def audit_authoritative_xml_sample(
    snapshot: FrozenSourceSnapshot,
    *,
    xml_by_event: dict[str, bytes],
    sample_seed: int,
    required_sample_size: int,
    sample_strata: tuple[AuthoritativeSampleStratum, ...],
) -> AuthoritativeSourceAudit:
    """Compare raw Clerk bytes with frozen rows using an independent parser and crosswalk."""
    event_ids = tuple(row["identity"] for row in snapshot.table_rows("vote_events"))
    required = _required_sample(
        event_ids,
        seed=sample_seed,
        size=required_sample_size,
        strata=sample_strata,
    )
    available_required = tuple(sorted(set(required) & set(xml_by_event)))
    supplemental = tuple(sorted(set(xml_by_event) - set(required)))
    missing = tuple(sorted(set(required) - set(xml_by_event)))

    people_by_bio: dict[str, list[str]] = {}
    for source_row in snapshot.table_rows("people"):
        person = source_row["values"]
        bioguide = person.get("bioguide_id")
        if bioguide:
            people_by_bio.setdefault(bioguide, []).append(person["id"])
    crosswalk = {}
    for bioguide, person_ids in people_by_bio.items():
        if bioguide in person_ids:
            crosswalk[bioguide] = bioguide
        elif len(person_ids) == 1:
            crosswalk[bioguide] = person_ids[0]

    checks = []
    raw_artifacts = []
    for event_id in sorted(xml_by_event):
        match = _HOUSE_EVENT.fullmatch(event_id)
        if match is None:
            raise GoldAuditError(f"authoritative artifact has invalid event id {event_id!r}")
        raw = _independent_xml_casts(xml_by_event[event_id])
        casts = raw["casts"]
        if raw["congress"] != 118 or raw["roll"] != int(match.group(2)):
            raise GoldAuditError(f"authoritative artifact identity mismatch for {event_id}")
        event = snapshot.row("vote_events", event_id)
        bill = snapshot.row("bills", event["bill_id"])
        frozen = {
            row["values"]["person_id"]: row["values"]["option"]
            for row in snapshot.vote_rows_for_event(event_id)
        }
        mismatches = []
        if raw["vote_date"] != event["vote_date"]:
            mismatches.append(f"vote_date:{raw['vote_date']}!={event['vote_date']}")
        if raw["legis_num"] != bill["identifier"]:
            mismatches.append(f"bill:{raw['legis_num']}!={bill['identifier']}")
        official = raw["official"]
        raw_counts = (
            official["yea"],
            official["nay"],
            official["present"] + official["not_voting"],
        )
        frozen_counts = (event["yes_count"], event["no_count"], event["other_count"])
        if raw_counts != frozen_counts:
            mismatches.append(f"official_counts:{raw_counts}!={frozen_counts}")
        compared = 0
        resolved_people = set()
        refs = [
            snapshot.ref("vote_events", event_id),
            snapshot.ref("bills", event["bill_id"]),
            snapshot.ref("sessions", bill["session_id"]),
        ]
        for bioguide, option in sorted(casts.items()):
            person_id = crosswalk.get(bioguide)
            if person_id is None:
                mismatches.append(f"unresolved_bioguide:{bioguide}")
                continue
            resolved_people.add(person_id)
            refs.append(snapshot.ref("people", person_id))
            compared += 1
            actual = frozen.get(person_id)
            if actual != option:
                mismatches.append(f"{bioguide}:{option}!={actual}")
            if actual is not None:
                refs.append(snapshot.ref("vote_records", f"{event_id}|{person_id}"))
        for person_id in sorted(set(frozen) - resolved_people):
            mismatches.append(f"frozen_cast_absent_from_raw:{person_id}")
        raw_digest = sha256_bytes(xml_by_event[event_id])
        raw_artifacts.append(
            ArtifactRef(
                uri=f"cas://sha256/{raw_digest}",
                sha256=raw_digest,
                size_bytes=len(xml_by_event[event_id]),
                media_type="application/xml",
            )
        )
        checks.append(
            AuthoritativeEventCheck(
                event_id=event_id,
                source_url=(
                    f"https://clerk.house.gov/evs/{match.group(1)}/"
                    f"roll{int(match.group(2)):03d}.xml"
                ),
                raw_sha256=raw_digest,
                raw_casts=len(casts),
                compared_casts=compared,
                mismatches=tuple(mismatches),
                source_rows=tuple(
                    sorted(
                        {(ref.table, ref.identity): ref for ref in refs}.values(),
                        key=lambda ref: (ref.table, ref.identity),
                    )
                ),
            )
        )
    passed = bool(checks) and all(not check.mismatches for check in checks)
    checked_n = sum(check.event_id in available_required for check in checks)
    upper = 1.0 if checked_n == 0 else 1 - math.pow(0.05, 1 / checked_n)
    return AuthoritativeSourceAudit(
        source_snapshot_sha256=snapshot.manifest.snapshot.sha256,
        sample_seed=sample_seed,
        required_sample_size=required_sample_size,
        sample_strata=sample_strata,
        required_event_ids=required,
        available_required_event_ids=available_required,
        supplemental_event_ids=supplemental,
        missing_required_event_ids=missing,
        checks=tuple(checks),
        raw_artifacts=tuple(raw_artifacts),
        undetected_error_upper_bound_95=upper,
        passed_available_checks=passed,
        qualification_satisfied=passed and not missing and len(checks) >= required_sample_size,
    )


def audit_pairwise_boundaries(
    snapshot: FrozenSourceSnapshot, ledger: CandidateLedger
) -> BoundaryAuditReport:
    """Enumerate boundary evidence over the complete frozen roster, not only selected items."""
    required = (
        "all_agreement",
        "genuine_entity_ambiguity",
        "one_sided_event",
        "partial_agreement",
        "present_or_not_voting_exclusion",
        "punctuation_or_suffix_name",
        "short_vs_full_tenure",
        "year_2023",
        "year_2024",
        "zero_agreement_nonzero_shared",
        "zero_shared",
    )
    roster = sorted(
        {
            person_id
            for candidate in ledger.candidates
            if candidate.construction_class == "answerable_pair"
            for person_id in candidate.entity_tuple
        }
    )
    positions = {person_id: {} for person_id in roster}
    record_refs = {}
    for source_row in snapshot.table_rows("vote_records"):
        row = source_row["values"]
        if row["person_id"] in positions:
            positions[row["person_id"]][row["vote_event_id"]] = row["option"]
            record_refs[(row["person_id"], row["vote_event_id"])] = snapshot.ref(
                "vote_records", source_row["identity"]
            )

    found: dict[str, BoundaryEvidence] = {}

    def add(name: str, entities: tuple[str, ...], detail: str, refs: list[SourceRowRef]) -> None:
        if name not in found:
            found[name] = BoundaryEvidence(
                boundary_class=name,
                entity_tuple=entities,
                detail=detail,
                source_rows=tuple(sorted(refs, key=lambda ref: (ref.table, ref.identity))),
            )

    for index, person_a in enumerate(roster):
        for person_b in roster[index + 1 :]:
            shared_events = []
            agreements = []
            union = sorted(set(positions[person_a]) | set(positions[person_b]))
            for event_id in union:
                option_a = positions[person_a].get(event_id)
                option_b = positions[person_b].get(event_id)
                refs = [
                    record_refs[(person_id, event_id)]
                    for person_id in (person_a, person_b)
                    if (person_id, event_id) in record_refs
                ]
                if option_a is None or option_b is None:
                    add(
                        "one_sided_event",
                        (person_a, person_b, event_id),
                        f"positions={option_a!r}/{option_b!r}",
                        refs,
                    )
                    continue
                if option_a not in ("yea", "nay") or option_b not in ("yea", "nay"):
                    add(
                        "present_or_not_voting_exclusion",
                        (person_a, person_b, event_id),
                        f"excluded positions={option_a}/{option_b}",
                        refs,
                    )
                    continue
                shared_events.append(event_id)
                if option_a == option_b:
                    agreements.append(event_id)
            pair_refs = [snapshot.ref("people", person_a), snapshot.ref("people", person_b)]
            pair_refs.extend(
                record_refs[(person_id, event_id)]
                for event_id in shared_events
                for person_id in (person_a, person_b)
            )
            shared, agree = len(shared_events), len(agreements)
            if shared == 0:
                add("zero_shared", (person_a, person_b), "gold=0/0", pair_refs)
            elif agree == 0:
                add(
                    "zero_agreement_nonzero_shared",
                    (person_a, person_b),
                    f"gold=0/{shared}",
                    pair_refs,
                )
            elif agree == shared:
                add(
                    "all_agreement",
                    (person_a, person_b),
                    f"gold={agree}/{shared}",
                    pair_refs,
                )
            else:
                add(
                    "partial_agreement",
                    (person_a, person_b),
                    f"gold={agree}/{shared}",
                    pair_refs,
                )
    counts = sorted((len(records), person_id) for person_id, records in positions.items())
    if counts and counts[-1][0] >= 1000 and counts[0][0] < counts[-1][0] / 2:
        low, high = counts[0][1], counts[-1][1]
        add(
            "short_vs_full_tenure",
            (low, high),
            f"record_counts={counts[0][0]}/{counts[-1][0]}",
            [snapshot.ref("people", low), snapshot.ref("people", high)],
        )
    for source_row in snapshot.table_rows("vote_events"):
        event_id = source_row["identity"]
        if "-2023-" in event_id:
            add("year_2023", (event_id,), "2023 partition", [snapshot.ref("vote_events", event_id)])
        if "-2024-" in event_id:
            add("year_2024", (event_id,), "2024 partition", [snapshot.ref("vote_events", event_id)])
    for source_row in snapshot.table_rows("people"):
        name = str(source_row["values"].get("name", ""))
        if any(mark in name for mark in (".", "'", "-", " Jr", " III")):
            add(
                "punctuation_or_suffix_name",
                (source_row["identity"],),
                name,
                [snapshot.ref("people", source_row["identity"])],
            )
            break
    valid_ambiguity = next(
        (
            candidate
            for candidate in ledger.candidates
            if candidate.construction_class == "ambiguity_twin"
            and candidate.disposition == CandidateDisposition.ACCEPTED
        ),
        None,
    )
    if valid_ambiguity is not None:
        add(
            "genuine_entity_ambiguity",
            valid_ambiguity.entity_tuple,
            "public and semantic match sets agree with multiple substantive resolutions",
            list(valid_ambiguity.source_rows),
        )
    missing = tuple(sorted(set(required) - set(found)))
    mutation_classes = (
        "duplicate_natural_key",
        "invalid_option",
        "missing_foreign_row",
        "source_content_edit",
        "wrong_event_window",
    )
    return BoundaryAuditReport(
        source_snapshot_sha256=snapshot.manifest.snapshot.sha256,
        required_classes=required,
        evidence=tuple(found[name] for name in sorted(found)),
        missing_classes=missing,
        mutation_classes=mutation_classes,
        passed=not missing,
    )
