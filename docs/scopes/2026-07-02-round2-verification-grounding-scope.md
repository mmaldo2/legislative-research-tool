---
date: 2026-07-02
topic: Round 2 — harness-enforced grounding gate + verifiable reward signal
scope-mode: selective-expand
status: approved
---

# Scope: Round 2 — Verification / Self-Grounding Layer

## Problem
The lift harness has no verification step — `submit_answer` is terminal (`solvers.py:241,1306`), there is no re-grounding, and the reward is pass/fail only (`trace.py:101`). The frontier's actual failure mode we care about is *confident hallucination* (sonnet_web: 98% completion, ~10–16% correct). Round 2 builds the layer that catches it and, in doing so, turns the reserved-but-inactive `grounded` subscore (`scoring.py:20`) into a verifiable per-criterion reward — the signal every domain leader (Harvey, Trajectory, Fireworks) trains on.

## In Scope
- **Harness-enforced grounding gate**: at grade time, reconcile the submitted answer against the agent's *own retrieved records* (the trajectory / injected `observations.json`) — does `{yea,nay,other}` re-derive from the rows it actually pulled? Populate `grounded` (activates `scoring.py:20`; `graders.py:135`).
- **Export the per-criterion reward** in `TraceRecord` (`trace.py:101`) so `grounded` is a first-class, decomposed reward channel — not folded silently into `score`.
- **One new task** designed to *provoke* the hallucination failure mode (grounding bites) and yield a clean reward gradient — NOT to beat opus.
- **Held-out task split** (dev vs held-out; report headline on held-out; cross-model transfer check). Guardrail borrowed from the "evolve-the-harness" work — required the moment the harness stops being frozen.
- **opus+ours diagnostic cell** (currently excluded from the matrix) — cheap; tells us whether the gate lifts the frontier too.

## Out of Scope
- **Actual RL/RFT training** — round 3. Round 2 proves the signal discriminates + correlates with correctness; it does not train on it.
- **Small-worker + frontier-advisor arm** (Fireworks pattern) — round 3; it blurs the clean ours-vs-web axis.
- **Agent-native `verify_answer` tool** — rejected: the web arm would get it too (muddies the lift) and the signal turns optional/noisy.
- **LLM-as-judge grading** — grounding here is *deterministic reconciliation against retrieved rows*, not a judge; keep code-graders (`graders.py`).
- **Meta-harness auto-search optimizer** — too big; we adopt only its held-out-split discipline.

## Key Constraints
- **Frozen-contract bump is deliberate**: the gate modifies FROZEN `scoring.py`/`graders.py`, so it MUST bump `trace_schema_version` (`scoring.py:21`) → a new `grading_contract_hash`. Round-2 runs are a *new contract generation*, not byte-comparable to round-1 (expected — we measure a new thing).
- **Integrity gate holds**: reconciliation runs in-harness, deterministically, no new egress / no DB call at grade time (solvers touch no DB — `harness.py`). It reads the trajectory, not the database.
- **No gold leakage**: the gate reconciles answer vs the agent's *retrieved records*, never vs gold.

## Codebase Context
Reserved socket: `scoring.py:20-21`, `graders.py:135` (`grounded=None`, version-bump comment). Terminal submit: `solvers.py:241,1306`. Verdict pipeline: `graders.build_verdict`/`scoring.score_verdict`. Lift tasks + gold: `lab/experiments/lift_instances.py`. Tool provisioning: `TEMPLATE_TOOLS` (`solvers.py:265`). Manifest/hash discipline: `manifest.py`, `ablation.py:202`.

## Open Questions
- Reconciliation mechanics: how are the agent's retrieved records threaded into `grade()` (they live in the trajectory, not gold)? Define the `grounded` score = fraction of answer fields re-derivable from retrieved rows.
- Does activating `grounded` change `passed` semantics (today `score==1.0`)? Gate vs weighted-average — decide weighting.
- Concrete new task: multi-event cross-tally that forces the hallucination-prone join, or a member-record task where the answer must cite `record_id`s.
- Held-out split mechanics: fresh seeds vs a fixed holdout of the 118th-House instance space.
