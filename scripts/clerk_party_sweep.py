"""Bounded two-stage Clerk party sweep (round-5 plan D7, Amendment C as ratified).

Stage A (exhaustive over the bug class): for every person_party_spans PARTY-CHANGE boundary,
fetch the member's roll calls in a +/-180d window (clipped to the adjacent spans), read the
Clerk/LIS RECORDED party, and derive the corrected boundary under the uniform
recorded-party-precedence rule (src/ingestion/clerk_boundaries.py). Contradicted boundaries
become machine-generated overrides consumed by `ingest legislator-terms`.

Stage B (divergence screen outside switch windows): a stratified random sample of vote events
(~10 per (congress, chamber) stratum); EVERY cast's recorded party is compared to the as-of
span party. Any mismatch outside a switch window = evidence of a SECOND bug class -> the
pinned escalation (full sweep + surface-and-stop) fires.

Outputs:
  - src/ingestion/data/clerk_party_boundaries.json  (overrides; only when nothing surfaced)
  - lab/runs/round5_clerk_sweep.json                (full report artifact)
XML fetches are cached in lab/runs/clerk_xml_cache/ (gitignored) so re-runs are cheap.
Read-only against the DB; writes no rows (the rebuild is a separate, deliberate step).

Usage: python -m scripts.clerk_party_sweep [--stage-a-only] [--sample-per-stratum N]
"""

import argparse
import json
import os
import random
import re
import time
from datetime import date, timedelta
from pathlib import Path

import httpx
import psycopg2
import yaml

from src.ingestion.clerk_boundaries import NON_MONOTONE, derive_corrected_boundary
from src.ingestion.congress_legislators import (
    CURRENT_LEGISLATORS_URL,
    HISTORICAL_LEGISLATORS_URL,
)
from src.ingestion.vote_parsers import (
    build_lis_bioguide_map,
    parse_house_roll_xml,
    parse_senate_vote_xml,
)

CACHE_DIR = Path("lab/runs/clerk_xml_cache")
REPORT_PATH = Path("lab/runs/round5_clerk_sweep.json")
OVERRIDES_PATH = Path("src/ingestion/data/clerk_party_boundaries.json")
WINDOW_DAYS = 180
THROTTLE_S = 0.8
DEFAULT_DB = "postgresql://legis:legis_dev@localhost:5432/legis"

_HOUSE_ID = re.compile(r"^us-house-(\d+)-(\d+)-(\d+)$")
_SENATE_ID = re.compile(r"^us-senate-(\d+)-(\d+)-(\d+)$")

# Recorded-party synonym normalization (NAMED-USER DECISION 2026-07-07, first sweep's
# surface-and-stop): the Senate LIS records Lieberman as "ID" (Independent Democrat) — the
# codebase's established equivalence is templates._norm_current_party (ID -> I; "ID lives only
# in current people.party, never in the spans"). Applied to CLERK-recorded values before any
# comparison; the span side is already canonical {D,I,L,R}.
_NORM_RECORDED = {"ID": "I"}


def _norm_recorded(party: str) -> str:
    return _NORM_RECORDED.get(party, party)


def _connect():
    return psycopg2.connect(re.sub(r"\+asyncpg", "", os.environ.get("DATABASE_URL", DEFAULT_DB)))


def _event_url(event_id: str) -> str | None:
    m = _HOUSE_ID.match(event_id)
    if m:
        _, year, roll = m.groups()
        return f"https://clerk.house.gov/evs/{year}/roll{int(roll):03d}.xml"
    m = _SENATE_ID.match(event_id)
    if m:
        congress, session, vote = m.groups()
        return (
            f"https://www.senate.gov/legislative/LIS/roll_call_votes/"
            f"vote{congress}{session}/vote_{congress}_{session}_{int(vote):05d}.xml"
        )
    return None


def _fetch(client: httpx.Client, event_id: str, tallies: dict) -> str | None:
    """Cached, throttled, retried fetch of one roll-call XML. None = gave up (tallied)."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache = CACHE_DIR / f"{event_id}.xml"
    if cache.exists():
        tallies["cache_hits"] += 1
        return cache.read_text(encoding="utf-8")
    url = _event_url(event_id)
    if url is None:
        tallies["unresolvable_ids"] += 1
        return None
    for attempt in range(4):
        time.sleep(THROTTLE_S)
        try:
            resp = client.get(url)
            if resp.status_code == 404:
                tallies["fetch_404"] += 1
                return None
            if resp.status_code in (429, 403, 503):
                time.sleep(10 * (attempt + 1) + random.uniform(0, 5))
                continue
            resp.raise_for_status()
            cache.write_text(resp.text, encoding="utf-8")
            tallies["fetched"] += 1
            return resp.text
        except httpx.HTTPError:
            time.sleep(2**attempt + random.uniform(0, 1))
    tallies["fetch_failed"] += 1
    return None


def _recorded_party(xml_text: str, event_id: str, bio_to_lis: dict[str, str], bioguide: str):
    """The recorded party for ONE member in one roll XML, or None if absent."""
    if event_id.startswith("us-house-"):
        parsed = parse_house_roll_xml(xml_text)
        party = parsed.cast_parties.get(bioguide) if parsed else None
    else:
        parsed = parse_senate_vote_xml(xml_text)
        lis = bio_to_lis.get(bioguide) if parsed else None
        party = parsed.cast_parties.get(lis) if lis else None
    return _norm_recorded(party) if party else None


def _boundaries(cur) -> list[dict]:
    """Every party-change boundary with its evidence window (clipped to adjacent spans)."""
    cur.execute(
        """
        WITH s AS (
          SELECT person_id, party, start_date, end_date,
                 LAG(party) OVER w AS prev_party,
                 LAG(start_date) OVER w AS prev_start
          FROM person_party_spans
          WINDOW w AS (PARTITION BY person_id ORDER BY start_date))
        SELECT person_id, prev_party, party, start_date, prev_start, end_date
        FROM s WHERE prev_party IS NOT NULL AND prev_party <> party
        ORDER BY person_id, start_date
        """
    )
    out = []
    for pid, pa, pb, d0, prev_start, span_end in cur.fetchall():
        lo = max(prev_start, d0 - timedelta(days=WINDOW_DAYS))
        hi = min(span_end, d0 + timedelta(days=WINDOW_DAYS))
        out.append(
            {
                "person_id": pid,
                "old": pa,
                "new": pb,
                "yaml_boundary": d0,
                "win_lo": lo,
                "win_hi": hi,
            }
        )
    return out


def _member_events(cur, pid: str, lo: date, hi: date) -> list[tuple[str, date]]:
    cur.execute(
        "SELECT vr.vote_event_id, ve.vote_date FROM vote_records vr "
        "JOIN vote_events ve ON ve.id = vr.vote_event_id "
        "WHERE vr.person_id = %s AND ve.vote_date >= %s AND ve.vote_date <= %s "
        "ORDER BY ve.vote_date",
        (pid, lo, hi),
    )
    return cur.fetchall()


def stage_a(cur, client, bio_to_lis, bioguide_of, tallies) -> tuple[list[dict], list[dict]]:
    overrides, report = [], []
    for b in _boundaries(cur):
        pid = b["person_id"]
        evidence: list[tuple[date, str]] = []
        events = _member_events(cur, pid, b["win_lo"], b["win_hi"])
        missing = 0
        for event_id, vote_date in events:
            xml_text = _fetch(client, event_id, tallies)
            party = (
                _recorded_party(xml_text, event_id, bio_to_lis, bioguide_of.get(pid, pid))
                if xml_text
                else None
            )
            if party is None:
                missing += 1
                continue
            evidence.append((vote_date, party))
        v = derive_corrected_boundary(b["yaml_boundary"], b["old"], b["new"], evidence)
        entry = {
            "person_id": pid,
            "old": b["old"],
            "new": b["new"],
            "yaml_boundary": b["yaml_boundary"].isoformat(),
            "rule": v.rule,
            "corrected": v.corrected.isoformat() if v.corrected else None,
            "n_old_evidence": v.n_old_evidence,
            "n_new_evidence": v.n_new_evidence,
            "n_window_events": len(events),
            "n_missing_evidence": missing,
        }
        report.append(entry)
        print(
            f"[stage A] {pid} {b['old']}->{b['new']} @ {entry['yaml_boundary']}: "
            f"{v.rule} -> {entry['corrected']}",
            flush=True,
        )
        if v.corrected is not None:
            overrides.append(
                {
                    k: entry[k]
                    for k in (
                        "person_id",
                        "yaml_boundary",
                        "corrected",
                        "rule",
                        "n_old_evidence",
                        "n_new_evidence",
                    )
                }
            )
    return overrides, report


def stage_b(cur, client, bio_to_lis, per_stratum: int, tallies) -> dict:
    """Stratified out-of-window divergence screen. One XML = every voter's recorded party."""
    cur.execute(
        """
        SELECT id FROM (
          SELECT ve.id, ROW_NUMBER() OVER (
            PARTITION BY split_part(ve.id, '-', 2), split_part(ve.id, '-', 3)
            ORDER BY md5(ve.id)) rn
          FROM vote_events ve WHERE ve.vote_date IS NOT NULL) t
        WHERE rn <= %s ORDER BY id
        """,
        (per_stratum,),
    )
    sample = [r[0] for r in cur.fetchall()]
    # (person, event) pairs inside ANY switch window are stage A's domain — excluded here.
    cur.execute(
        """
        WITH b AS (
          SELECT person_id, start_date,
                 LAG(party) OVER (PARTITION BY person_id ORDER BY start_date) prev_party,
                 party
          FROM person_party_spans)
        SELECT DISTINCT vr.person_id, vr.vote_event_id
        FROM b JOIN vote_records vr ON vr.person_id = b.person_id
        JOIN vote_events ve ON ve.id = vr.vote_event_id
        WHERE b.prev_party IS NOT NULL AND b.prev_party <> b.party
          AND ve.vote_date BETWEEN b.start_date - INTERVAL %s AND b.start_date + INTERVAL %s
        """,
        (f"{WINDOW_DAYS} days", f"{WINDOW_DAYS} days"),
    )
    in_window = set(cur.fetchall())

    compared = 0
    unmatched_members = 0
    mismatches = []
    fetched_events = 0
    for event_id in sample:
        xml_text = _fetch(client, event_id, tallies)
        if not xml_text:
            continue
        parsed = (
            parse_house_roll_xml if event_id.startswith("us-house-") else parse_senate_vote_xml
        )(xml_text)
        if not parsed or not parsed.cast_parties:
            continue
        fetched_events += 1
        cur.execute(
            "SELECT vr.person_id, p.bioguide_id, pps.party "
            "FROM vote_records vr JOIN people p ON p.id = vr.person_id "
            "JOIN vote_events ve ON ve.id = vr.vote_event_id "
            "LEFT JOIN person_party_spans pps ON pps.person_id = vr.person_id "
            "AND ve.vote_date >= pps.start_date AND ve.vote_date < pps.end_date "
            "WHERE vr.vote_event_id = %s",
            (event_id,),
        )
        for person_id, bioguide, asof in cur.fetchall():
            key = bioguide if event_id.startswith("us-house-") else bio_to_lis.get(bioguide)
            recorded = parsed.cast_parties.get(key) if key else None
            recorded = _norm_recorded(recorded) if recorded else None
            if recorded is None or asof is None:
                unmatched_members += 1
                continue
            compared += 1
            if recorded != asof and (person_id, event_id) not in in_window:
                mismatches.append(
                    {
                        "person_id": person_id,
                        "event": event_id,
                        "recorded": recorded,
                        "asof_span": asof,
                    }
                )
    return {
        "sampled_events": len(sample),
        "events_with_parties": fetched_events,
        "member_votes_compared": compared,
        "unmatched_or_unspanned": unmatched_members,
        "out_of_window_mismatches": mismatches,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage-a-only", action="store_true")
    ap.add_argument("--sample-per-stratum", type=int, default=10)
    args = ap.parse_args()

    conn = _connect()
    cur = conn.cursor()
    tallies = {
        "fetched": 0,
        "cache_hits": 0,
        "fetch_404": 0,
        "fetch_failed": 0,
        "unresolvable_ids": 0,
    }
    client = httpx.Client(
        timeout=60.0,
        follow_redirects=True,
        headers={"User-Agent": "legislative-research-tool data-integrity"},
    )

    legs = yaml.safe_load(httpx.get(CURRENT_LEGISLATORS_URL, follow_redirects=True).text)
    legs += yaml.safe_load(httpx.get(HISTORICAL_LEGISLATORS_URL, follow_redirects=True).text)
    bio_to_lis = {bio: lis for lis, bio in build_lis_bioguide_map(legs).items()}
    cur.execute("SELECT id, bioguide_id FROM people WHERE bioguide_id IS NOT NULL")
    bioguide_of = dict(cur.fetchall())

    overrides, a_report = stage_a(cur, client, bio_to_lis, bioguide_of, tallies)
    surfaced = [e for e in a_report if e["rule"] == NON_MONOTONE]
    b_report = None
    if not args.stage_a_only:
        b_report = stage_b(cur, client, bio_to_lis, args.sample_per_stratum, tallies)
        if b_report["out_of_window_mismatches"]:
            surfaced.append({"stage_b_escalation": b_report["out_of_window_mismatches"]})

    report = {
        "artifact": "round5_clerk_sweep",
        "plan": "docs/plans/2026-07-07-feat-lab-round5-transfer-widening-plan.md (D7)",
        "window_days": WINDOW_DAYS,
        "stage_a": a_report,
        "stage_b": b_report,
        "tallies": tallies,
        "surfaced": surfaced,
    }
    REPORT_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"WROTE {REPORT_PATH}", flush=True)

    if surfaced:
        print(
            "SURFACE-AND-STOP: divergence the rule cannot resolve — no overrides written. "
            "Named-user review required (plan D7).",
            flush=True,
        )
        raise SystemExit(2)

    OVERRIDES_PATH.parent.mkdir(parents=True, exist_ok=True)
    OVERRIDES_PATH.write_text(
        json.dumps(
            {
                "artifact": "clerk_party_boundaries",
                "generated_by": "scripts/clerk_party_sweep.py (machine-generated; never hand-edit)",
                "rule": "recorded-party precedence (src/ingestion/clerk_boundaries.py)",
                "overrides": overrides,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"WROTE {OVERRIDES_PATH} ({len(overrides)} overrides)", flush=True)


if __name__ == "__main__":
    main()
