---
date: 2026-07-03
topic: Round 3 — H2 (harness-as-artifact) + H3 (autoresearch meta-loop), combined round
scope-mode: selective-expand
status: approved
follows: docs/scopes/2026-07-02-round2r-compound-eval-grounding-scope.md (Round 2R complete, PR #55 @ be3663f)
---

# Scope: Round 3 — Evolve the Harness (H2+H3 combined)

## Problem
Round 2R validated the gold-free `grounded` reward channel (P(wrong|ungrounded)=1.000 vs P(wrong|grounded)=0.000, 36 captures) and left a large, verifiable tier gap on briefing5: haiku_ours 38% all-pass / .811 pooled vs sonnet_ours 92% / .969. The harness is hand-built and frozen; the program's headline claim ("small + harness ≥ frontier + honest tools at a fraction of cost") requires the harness itself to become the improvable, attributable artifact, and the improvement process to be a repeatable loop rather than artisanal rounds. Two operational problems ride along: (a) every improvement cycle currently consumes a human-gated, expensively-sized run; (b) every cycle consumes the user's synchronous attention. Both are design flaws of the process, not costs of the science — this round fixes the process.

**Four decisions locked by the user (2026-07-03):** combined H2+H3 round; E2 second family as contingent stretch only; mutation surface = structured mechanism slots (not free-form code evolution); autonomy envelope = overnight-session scale.

## In Scope

### H2-min — harness as versioned artifact (no refactor round)
- Extract a **`HarnessConfig`**: the mechanism list + parameters the agent solver consumes. Structured **slots**, not free-form code: pre-submit validators, prompt policy, tool configuration, retry rules. Mechanisms are named, composable, diffable units.
- **Attribution reuses existing plumbing — zero contract movement, zero trace-schema bump**: per-record via `TraceRecord.policy` (already documented as "what GEPA optimizes", trace.py:116); per-run via `manifest.module_hashes` (already stamps solvers.py; add the mechanism module). Canonical serialized HarnessConfig + its hash go in both.
- Acceptance test for H2 is the loop running end-to-end — H2 has no standalone deliverable.

### H3 — the meta-loop
- **Roles**: proposer = Claude in an unsupervised session (copy-and-adapt ONE mechanism per candidate, Niklaus-style); evaluator/promoter = a deterministic loop-harness script (no LLM judgment in scoring or promotion).
- **Objective**: blended = pooled criterion rate + 0.5·all-pass − cost term, on **dev split, haiku_ours, briefing5** (the only family with haiku headroom; member_summary/pairwise are saturated 120/120). Sonnet_ours is a regression spot-check run only when a mechanism looks promotable (ceiling 92% must not regress).
- **Promotion rule**: min_delta calibrated from r2rbrief flip-rate noise (k=3 rollout variance); survivor population k=2; matched harness–policy provenance recorded per HarnessForge.
- **First candidate (banked)**: pre-submit grounding reject-and-retry — solver recomputes the answer from its own retrieved records via read-only import of `grounding.py` before submitting; on reconciliation failure, retry or refuse. Replay evidence: would have caught all 36 r2rbrief hallucinations. No gold leakage (grounding is gold-free by construction).
- **Baseline to beat** = the r2rbrief four-cell table (haiku_ours 38% / sonnet_ours 92% / sonnet_web 5% / haiku_web 0%).

### First-class req 1 — Autonomy envelope (pre-registered like a REV doc)
- **Session grant**: up to ~10–12 loop iterations OR ~10 h wall-clock, whichever first; haiku-only; dev-only; agent-sdk backend, strictly sequential.
- **Walls (structural, loop may never cross)**: no mutation of contract files (scoring.py/graders.py/grounding.py), gold SQL, templates, or the split; no holdout touch; no ingestion during runs; never weaken graders/tolerances to inflate pass rates.
- **Stop-and-surface triggers** (loop halts and reports instead of proceeding): any would-be contract-hash movement; any holdout access; a mechanism reaching promotion threshold (confirmatory run is a user decision); envelope breach.
- **Loop journal**: every iteration appends candidate, replay estimate, run_id, objective deltas, promotion decision + reason — the user reviews the journal, not the runs.

### First-class req 2 — Run-efficiency tiers
1. **Replay-first (tier 0, zero rollouts)**: every candidate mechanism gets an estimate from the 240 banked r2rbrief trajectories before any rollout; no replay signal → no run.
2. **Dev screens (tier 1)**: computed-n — the smallest n that clears min_delta over flip-rate noise (expected n≈8–12), never reflexive n=20; haiku-only.
3. **Confirmatory powered run (tier 2)**: one per promoted mechanism, REV 4.8-pre-registered, run with the user. This is the only tier that supports public claims.

### Round gate
≥1 promoted mechanism with a min_delta improvement on dev haiku_ours all-pass, confirmed in a REV 4.8 powered run against the r2rbrief baseline, with full harness attribution (policy + module_hashes) in every trace, holdout untouched, contract hash unmoved (or exactly one pre-declared bump if planning uncovers a forced one — default is zero).

### Contingent (stretch, trigger-gated)
- **E2 second compound family**: spec'd but built only if the loop plateaus early or shows family-overfit symptoms (dev gains not tracking pooled-rate structure, or mechanisms that read as briefing5-specific). Enables family rotation; until then the member-keyed dev/holdout split is the overfit defense.

## Out of Scope
- **Free-form solver-code evolution** — rejected for this round (audit/attribution risk in an autonomous loop); slots only.
- **R4 RLVR training**; record-level `criteria_*`/`harness_hash` trace channels (the pre-RLVR contract bump, when the training consumer defines their shape).
- **Cross-family transfer claims** — no second family this round unless the contingency triggers; transfer is next-round evidence.
- **Multi-day standing loop** — v2 of the envelope, after the overnight version has earned trust.
- **Holdout, public benchmark packaging, haiku_web turn-cap re-examination** (separate open item), party-dependent gold (person_party_spans bug still open).

## Key Constraints
- Frozen-contract discipline unchanged: contract-hash movement is a red flag requiring justification; graders byte-identical; gold trusted SQL only.
- The loop optimizes the harness, never the eval: any candidate that touches grading, gold, tolerances, or instance sampling is structurally rejected, not merely discouraged.
- Pre-submit mechanisms importing `grounding.py` do so read-only; grounding.py stays contract-hashed and untouched.
- Cost per rollout recorded (feeds the blended objective's cost term); ingestion quiescence during runs; multi-model anything = agent-sdk, sequential.
- Wall-clock is the binding resource for dev iterations (subscription backend ≈ low marginal dollars); the envelope is denominated in iterations + hours, with a dollar cap only on the tier-2 confirmatory run.

## Codebase Context
Everything the loop needs exists on main @ be3663f: agent solver + `policy` dict (solvers.py, unhashed = mutable surface), `manifest.module_hashes` with equality guard, `grounding.py` recomputers (v2 contract), `grounding_sidecar.py` (the replay-analysis pattern to generalize), dev/holdout split + `audit_split`, 240 reward-labeled dev trajectories (`manifest_r2rbrief.json`), per-field failure catalog (haiku's losing_side result-class bugs — direct mechanism fodder), `lift_analysis.py` comparison machinery, flip-rate data from k=3 rollouts for min_delta calibration.

## Open Questions (for /ce:plan)
- Slot taxonomy final form + HarnessConfig canonical serialization (what exactly hashes; how policy dict encodes mechanism params without bloating traces).
- **Replay fidelity asymmetry**: replay of reject-and-retry gives the *detection* rate on banked trajectories but not the *correction* rate (the retry never ran) — pre-register how replay estimates translate to go/no-go for tier-1 runs.
- min_delta exact formula from r2rbrief flip-rate; computed-n procedure (and its floor).
- Promotion semantics: does a promoted mechanism become the default `ours` arm for future baselines (re-baselining rule)? How k=2 survivors seed the next session.
- Loop-harness enforcement mechanics: where envelope counters and walls are checked in code vs. convention.
- Sonnet regression cadence: per-promotion-candidate (recommended) vs per-session.
- Whether the loop journal lives in `lab/runs/` (convention: untracked) or `docs/` (tracked, reviewable) — leaning tracked.
