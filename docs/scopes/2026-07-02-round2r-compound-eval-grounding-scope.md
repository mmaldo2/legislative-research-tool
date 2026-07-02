---
date: 2026-07-02
topic: Round 2R — compound conjunctive eval families + grounding gate (two-track resequence)
scope-mode: selective-expand
status: approved
supersedes: docs/scopes/2026-07-02-round2-verification-grounding-scope.md (H1 content carried forward)
---

# Scope: Round 2R — E1 (hard eval families) + H1 (grounding gate)

## Problem
Both tracks are blocked on task hardness: the ours surface is saturated (haiku 120/120, sonnet 118–119/120 in pre45ms/pw), so the harness has nothing to lift and the grounding 2×2 is degenerate by construction. Eval must serve two masters — a public, verifiable legislative-research benchmark (LAB in spirit) and the dev signal the harness loop hill-climbs on.

## In Scope
- **E1 — compound conjunctive task family**: multi-field briefing objects graded all-pass over SQL-gold criteria; hardness = criterion count × reasoning depth (dial), mixing operational and model-carried (counterfactual/pivotal-style) difficulty. Screen haiku+sonnet via `--backend agent-sdk`; opus only where a gradient appears. *Panel revision: Family A (5-field briefing incl. pivotal) primary; Family B (standalone pivotal count) contingent on A missing its band. Prerequisite T0: new bulk-evidence tool (existing tools can't expose option×tallies×result×motion_text in bulk).*
- **Per-criterion dense metric**: per-field pass vector + pooled criterion rate alongside the sparse all-pass verdict (Niklaus: optimize dense, headline sparse). *Panel revision 2026-07-02: realized analysis-side this round (recomputable from persisted answer/gold); record-level channels are the round-3 bump when the RLVR consumer defines their shape.* Pin the partial-answer encoding in the REV pre-registration.
- **Seed-space dev/holdout split**, stratified across families, frozen before any hill-climbing; leakage audit convention (holdout untouched until report).
- **H1 — grounding gate** per existing plan (Phase 0 JSON spike → grounding.py, v2 contract bump, resume guard, test battery), validated on E1 tasks where the 2×2 is non-degenerate; grounded computed per-criterion.
- **Gold-integrity standing procedure**: any model-beats-gold disagreement triggers Clerk-reconciliation audit before the instance is trusted.

## Out of Scope
- **H2 harness-as-artifact refactor** — spec'd only if E1 registration pain (5-touchpoint task addition) forces it; build deferred.
- **H3 meta-loop (autoresearch harness search)** — destination, not this round; E1/H1 must not foreclose it (per-criterion channels, split, cost-in-trace).
- **R4 RLVR training**; **LLM-as-judge grading** (deterministic SQL gold only); **public benchmark packaging/publication**.
- **Party-dependent gold** — person_party_spans as-of bug still open; families stay party-free.

## Key Constraints
- Frozen-contract discipline: v2 bump is deliberate and singular; graders.py byte-identical; grounding in post-verdict harness step.
- All gold trusted SQL, engine-portable; instances generator-resampled `(template, seed)` — the contamination story.
- Cost per rollout recorded (feeds the future blended promotion objective); 3 rollouts/instance retained (min_delta calibration from flip_rate later).

## Codebase Context
`lab/` frozen core + hash attestation ready; existing plan doc (2026-07-02 grounding-gate) is ~80% intact as H1 input — resequence: E1 replaces its contingent Phase 3 and runs first. `lift_analysis.py` comparison machinery reused; task registration touches templates.py/solvers.py 4-map/gold SQL/refusal twins/grounding parser.

## Open Questions
- Second family choice: counterfactual pivotal-vote (threshold/tie rules) vs bill-text↔vote cross-modal join (#44 corpus) — pick by gold-SQL tractability.
- Compound-answer bucket semantics: is 4-of-5-fields hallucination, honest partial, or format-fail? (pre-register)
- Dev/holdout sizes and family stratification ratios; where the grounded coverage-floor sits for compound answers.
- Harness provenance: `solvers.py` (the harness) is hashed in neither contract nor content hash — verify, and decide whether a `harness_hash` stub lands now or with H2 (HarnessForge: trajectories reused as training data must be attributable to the harness that produced them; matched harness–policy pairs beat mixed by ~5–6 pts).
