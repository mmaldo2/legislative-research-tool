---
title: "Round 2R — Phase 0 findings (spikes & censuses)"
date: 2026-07-02
plan: docs/plans/2026-07-02-feat-lab-round2r-compound-eval-grounding-plan.md
status: complete — ALL GATES PASS
---

# Round 2R Phase 0 — Findings & Gate Verdict

All work read-only (live Postgres introspection, round-1 trace reads, 3 Clerk XML fetches). Captures in `lab/runs/phase0_captures/`.

## 0(a) Tool-result shape — PARSER ASSUMPTION VERIFIED

Real round-1 ours trajectory (pre45ms haiku cell): `get_member_voting_record` result is structured, `json.loads`-able JSON — `{person_id, congress, chamber, records: [{vote_event_id, option}, ...], count}`. No STOP. Also captured for Phase-1 fixtures: `find_people` shape, a **failure-shaped `run_python` result** (raw stderr text, non-JSON — the non-evidence fixture), `submit_answer` ack, and web-arm shapes (`fetch_url` saved-to-mount notice, empty `run_python`). **Bonus:** `vote_event_id` format `us-house-118-{year}-{roll:04d}` encodes the Clerk roll number directly.

## 0(b) Censuses & pivotal prototype — GATE PASSES, one exclusion-list amendment

| census | result |
|---|---|
| `result` vocab (118-House bill-linked, n=1,210) | exactly `Passed` 541 / `Failed` 510 / `Agreed to` 159 — pinned classes complete |
| NULL `motion_text` | **0** (rule kept as defensive predicate) |
| NULL tallies | **0** (rule kept as defensive predicate) |
| suspension events (`%suspend the rules%`) | 240 |
| distinct motion prefixes | 26 (fully enumerated in findings data) |

**Consistency-scan catch (the round's first save):** 7 events with `result=Failed` despite `yes>no` (e.g. 227–196) — **veto-override votes**, question text `"Passage, Objections of the President To The Contrary Notwithstanding"`. The word "veto" never appears; pattern-guessing missed them; the result↔tally assert caught them. **Finalized supermajority exclusion list:**

```
motion_text ILIKE 'On Motion to Suspend the Rules%'   -- 240 events
OR motion_text = 'Passage, Objections of the President To The Contrary Notwithstanding'  -- 7 events
```

Post-exclusion universe: **963** majority-question events. Re-scan of result↔tally consistency after exclusion: clean (the 7 were the only violations). The assert stays in gold construction as defense-in-depth.

**Family-A field distributions** (451 members, per pinned predicates; full per-member data in `phase0_captures/family_a_field_distributions.json`):

| field | min | p25 | median | p75 | max | zero-frac |
|---|---|---|---|---|---|---|
| votes_cast | 60 | 1,147 | 1,177 | 1,197 | 1,210 | 0 |
| losing_side | 5 | 236 | 399 | 563 | 664 | 0 |
| suspension_yea | 0 | 198 | 217 | 226 | 240 | 1.3% |
| narrow_wins | 0 | 17 | 24 | 97 | 101 | 0.7% |
| pivotal | 0 | 11 | 12 | 17 | 20 | **0.7%** |

**Zero-inflation floor: PASSED** — an always-answer-0 strategy scores ≤1.3% on any field. Values are large and member-specific (exact-match hard, no plausible guess). 49 margin-≤3 events exist; ties recorded `Failed` (tie-fails rule verified in data).

## 0(b2) Clerk cast-level spot-check — 15/15

Three margin-critical rolls fetched from `clerk.house.gov/evs/{year}/roll{NNN}.xml`:
- **2023-311** (216–216 tie → `Failed`): tally exact, 5/5 casts match. Tie-fails confirmed against reality.
- **2023-221** (218–217 `Agreed to`): tally exact, 5/5 casts.
- **2023-149** (veto override, 219–200 `Failed`): tally exact, 5/5 casts.

## 0(c) T0 payload sizing — ALL THREE BUDGETS PASS

Measured on a real full-attendance member (1,210 records, member B001278):

| encoding | chars | ~tokens | vs thin round-1 payload (76KB) |
|---|---|---|---|
| naive per-record objects (7 fields) | 216,693 | ~54k | 2.87× |
| compact columnar (legend tables) | 51,038 | ~12.8k | 0.68× |
| **compact + prefix-stripped ids** | **35,343** | **~8.8k** | **0.47×** |

The chosen encoding (columnar rows + legend: 26 motions, 3 results, options table, `id_prefix`) is **smaller than today's thin 2-field payload** while carrying full event context. Context ~8.8k of ~200k tokens; trace-at-rest +35KB/rollout (less than round 1's 76KB); `observations.json` duplication ~0.11MB at 3 `run_python` calls. Spec: `{person_id, congress, chamber, count, legend:{id_prefix, options, results, motions, columns}, rows:[[id_suffix, option_idx, result_idx, yes_count, no_count, motion_idx], ...]}`.

## 0(d) Web-arm exclusion resolvability — CONFIRMED

Our `motion_text` is **verbatim** the Clerk's public `vote-question` XML field (proven by the roll-149 fetch: exact string match). The exclusion is therefore reproducible from public data using the *same strings we pin* — phrase the prompt definition as: *"exclude votes whose roll-call question begins 'On Motion to Suspend the Rules' or is 'Passage, Objections of the President To The Contrary Notwithstanding'"*. VoteView carries the same field (`vote_question`); the 32MB fetch cap already accommodates the VoteView matrix (REV 4.4).

## Gate verdict — PROCEED TO PHASE 1

| gate | verdict |
|---|---|
| pivotal distribution ≥ floor | ✅ median 12, 0.7% zeros |
| exclusion list finalized | ✅ 2 patterns, consistency-scan clean after |
| payload fits budgets | ✅ compact encoding beats the current thin payload |
| parser assumption verified | ✅ structured JSON confirmed on real trajectory |

**Amendments flowing into Phase 1/2:** (1) exclusion list as above — the `%veto%`/`%two-thirds%` guesses are replaced by the empirically-derived pair; (2) NULL rules retained as defensive predicates only (bind nothing in-window); (3) T0 encoding spec as measured; (4) fixture inventory ready in `phase0_captures/` (ours happy-path, ours failure-shaped, web shapes, per-member field distributions).
