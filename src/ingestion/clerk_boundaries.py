"""Recorded-party precedence for person_party_spans switch boundaries (round-5 plan D7).

The unitedstates/congress-legislators YAML records party switches at ANNOUNCED dates, which
can lead or trail the party the House Clerk / Senate LIS actually RECORDED on each roll call
(the Kiley/Sablan divergence, docs/condorcet/2026-06-28-person-party-spans-gold-integrity.md).
The Clerk record is the citable, primary-source answer to "what party was recorded for this
vote" — so where Clerk evidence CONTRADICTS a YAML boundary, the boundary moves to what the
record supports. One uniform rule, evidence-driven, never case-patched.

`derive_corrected_boundary` is PURE (dates + evidence in, verdict out). The sweep script
(scripts/clerk_party_sweep.py) feeds it fetched evidence and writes the overrides artifact;
the ingester (congress_legislators.ingest_term_history) applies the artifact at span-build
time. Divergence the rule cannot resolve (non-monotone evidence) is SURFACED, never guessed.
"""

from dataclasses import dataclass
from datetime import date, timedelta

# Verdict tags (the overrides artifact records one per boundary; only the two *_yaml tags
# produce an override).
CONSISTENT = "consistent"  # evidence does not contradict the YAML date (incl. no evidence)
RECORDED_BEFORE_YAML = "recorded_before_yaml"  # new party recorded before the YAML flip (Sablan)
RECORDED_AFTER_YAML = "recorded_after_yaml"  # old party still recorded on/after the flip (Kiley)
NON_MONOTONE = "non_monotone"  # evidence self-contradicts -> surface-and-stop, no override


@dataclass(frozen=True)
class BoundaryVerdict:
    corrected: date | None  # None <=> no override (CONSISTENT or NON_MONOTONE)
    rule: str
    n_old_evidence: int
    n_new_evidence: int


def derive_corrected_boundary(
    yaml_boundary: date,
    old_party: str,
    new_party: str,
    evidence: list[tuple[date, str]],
) -> BoundaryVerdict:
    """One switch boundary (old_party -> new_party at `yaml_boundary`) vs Clerk evidence.

    `evidence` = (vote_date, recorded_party) for the member's roll calls in the boundary's
    window (both chambers; the caller scopes the window). Parties other than old/new are
    treated as non-monotone (unexpected third recording -> a human looks).

    The boundary moves ONLY on contradiction:
      - a new-party recording BEFORE the YAML date -> boundary = earliest new-party date;
      - an old-party recording ON/AFTER the YAML date -> boundary = latest old-party date + 1
        (half-open spans: that vote day stays with the old party).
    Monotonicity (every old-party date < every new-party date) is required for any override;
    under it the two contradictions are mutually exclusive. No contradiction -> no override
    (a gap in voting around the announced date is consistent with the YAML date; the record
    cannot distinguish, so the YAML date stands).
    """
    old_dates = sorted(d for d, p in evidence if p == old_party)
    new_dates = sorted(d for d, p in evidence if p == new_party)
    n_other = sum(1 for _, p in evidence if p not in (old_party, new_party))

    if n_other or (old_dates and new_dates and old_dates[-1] >= new_dates[0]):
        return BoundaryVerdict(None, NON_MONOTONE, len(old_dates), len(new_dates))
    if new_dates and new_dates[0] < yaml_boundary:
        return BoundaryVerdict(
            new_dates[0], RECORDED_BEFORE_YAML, len(old_dates), len(new_dates)
        )
    if old_dates and old_dates[-1] >= yaml_boundary:
        return BoundaryVerdict(
            old_dates[-1] + timedelta(days=1), RECORDED_AFTER_YAML, len(old_dates), len(new_dates)
        )
    return BoundaryVerdict(None, CONSISTENT, len(old_dates), len(new_dates))
