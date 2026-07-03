---
title: "Round 2R — dev/holdout split salt pre-commitment (addendum)"
date: 2026-07-02
plan: docs/plans/2026-07-02-feat-lab-round2r-compound-eval-grounding-plan.md
status: COMMITTED — immutable before the first Phase-2 dev screen
---

# Split Salt Pre-Commitment (Round 2R)

Committed at the Phase-1/2 boundary, BEFORE any E1 dev screen and BEFORE any per-side balance
inspection (panel BLOCKER: dial-tuning is hill-climbing on the task definition; the split it
runs on must be immutable first). REV 4.7 references this document's committed SHA.

## The rule

- **Salt:** `round2r-condorcet-2026-07-02` (pinned in `lab/experiments/lift_instances.py::SPLIT_SALT`).
- **Assignment:** member-keyed — `sha256(f"{salt}:{person_id}")`, first 8 hex digits mod 5:
  buckets 0–3 → **dev** (80%), bucket 4 → **holdout** (20%). Seed-independent; one member is
  dev-or-holdout everywhere (no cross-family leakage). Pairwise-style instances pair within a
  side; a mixed pair (possible only under `all`) tags `mixed`, never a side.
- **Exempt:** refusal twins (synthetic ids; generated-not-run in the matrix).
- **Pathology rule (pre-registered):** re-salt **iff** either side of any family has fewer than
  25 members; any re-salt is a documented deviation recorded in REV 4.7, and the replacement
  salt is committed before further screening.
- **Discipline:** dial-tuning screens run on **dev only** (E1 templates default `--split dev`;
  `holdout`/`all` are explicit acts). Holdout is untouched until the Phase-4 report. The leakage
  audit (`lift_analysis.audit_split`) RE-DERIVES membership from this salt on every load — the
  generator's params tag is corroborating output, not proof.

Balance was NOT inspected before this commit. Any balance numbers appear only in artifacts
dated after this document's commit.
