"""Round-5 gold-motion audit (plan D9): snapshot the person_party_spans-derived gold surface
BEFORE the recorded-party rebuild, re-run AFTER, diff. The rebuild moves DB state that frozen
gold SQL reads with NEITHER contract nor content hash moving — this artifact is the only
witness.

Captured (sufficient statistics — as-of party is a pure function of (spans, vote_date)):
  1. the full person_party_spans table (the direct diff object);
  2. `_party_eligible_events(...)` output (frozen party_breakdown/defection eligibility — its
     gate 3 drops events where any voter maps to !=1 span as-of the date, so span-boundary
     movement can change ELIGIBILITY, not just splits);
  3. as-of (vote_event, party) facts for every PARTY-SWITCHER's dated votes (>1 DISTINCT
     party across spans — the only members whose as-of party can move under a
     switch-boundary fix; movement anywhere else would surface in section 1's diff
     regardless). NOT merely multi-span: spans are per-term, so COUNT(*)>1 is most of the
     chamber (first cut produced 5.26M rows / 390MB).

Usage: python -m lab.experiments.gold_snapshot <tag>     (tag: prerebuild | postrebuild)
Writes lab/runs/round5_gold_snapshot_<tag>.json. Any section-hash difference between tags =
a declared gold-provenance event (plan D9), never a silent one.
"""

import hashlib
import json
import sys

from lab.harness import get_connection
from lab.precompute import precompute
from lab.templates import _party_eligible_events


def _sha(obj) -> str:
    payload = json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(payload).hexdigest()


def build_snapshot(conn) -> dict:
    cur = conn.cursor()
    cur.execute(
        "SELECT person_id, party, start_date, end_date FROM person_party_spans "
        "ORDER BY person_id, start_date"
    )
    spans = [[pid, party, str(s), str(e)] for pid, party, s, e in cur.fetchall()]

    eligible = sorted(_party_eligible_events(conn, precompute(conn)))

    cur.execute(
        "SELECT vr.vote_event_id, vr.person_id, pps.party "
        "FROM vote_records vr "
        "JOIN vote_events ve ON ve.id = vr.vote_event_id "
        "JOIN person_party_spans pps ON pps.person_id = vr.person_id "
        "AND ve.vote_date >= pps.start_date AND ve.vote_date < pps.end_date "
        "WHERE ve.vote_date IS NOT NULL AND vr.person_id IN "
        "(SELECT person_id FROM person_party_spans GROUP BY person_id "
        "HAVING COUNT(DISTINCT party) > 1) "
        "ORDER BY vr.person_id, vr.vote_event_id"
    )
    multispan_asof = [list(r) for r in cur.fetchall()]

    return {
        "artifact": "round5_gold_snapshot",
        "plan": "docs/plans/2026-07-07-feat-lab-round5-transfer-widening-plan.md (D9)",
        "sections": {
            "person_party_spans": {"rows": len(spans), "sha256": _sha(spans), "data": spans},
            "party_eligible_events": {
                "rows": len(eligible),
                "sha256": _sha(eligible),
                "data": eligible,
            },
            "multispan_asof_votes": {
                "rows": len(multispan_asof),
                "sha256": _sha(multispan_asof),
                "data": multispan_asof,
            },
        },
    }


def main(*, admission_controller=None, admission_decision=None) -> None:
    from lab.qualification.diagnostic_reporting import (
        publish_json,
        require_diagnostic_publication,
    )

    admission_decision, output_dir = require_diagnostic_publication(
        admission_controller, admission_decision, run_id="round5-gold-snapshot"
    )
    tag = sys.argv[1]
    snap = build_snapshot(get_connection())
    snap["tag"] = tag
    out = output_dir / f"round5_gold_snapshot_{tag}.json"
    publish_json(
        out,
        snap,
        controller=admission_controller,
        decision=admission_decision,
    )
    for name, sec in snap["sections"].items():
        print(f"{name}: rows={sec['rows']} sha256={sec['sha256'][:16]}…", flush=True)
    print(f"WROTE {out}", flush=True)


if __name__ == "__main__":
    main()
