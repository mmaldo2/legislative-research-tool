---
date: 2026-07-05
topic: Round 4 — RLVR pipeline validation (SFT-gated), training an open model inside the evolved harness
scope-mode: selective-expand
status: approved
follows: docs/scopes/2026-07-03-round3-harness-evolution-loop-scope.md (Round 3 complete, PR #56 @ cb6f5f3)
---

# Scope: Round 4 — Prove the Reward Trains a Model (SFT-gated RLVR pipeline)

## Problem
The program's thesis ladder has one unproven link left. Round 2R validated the gold-free
`grounded` reward channel (grounded⇔correct non-overlapping, 100% coverage). Round 3 made the
harness an evolvable, attributable artifact and promoted scaffold-psgc-v1 (haiku all-pass
0.35→0.80 at powered n; sonnet 0.97 pooled). What remains unproven is that the environment +
reward channel can *create* capability rather than only scaffold it: that a small open-weights
model, trained inside our harness against our verifiable reward, climbs into the band. Until
that link exists, the trace corpus and reward channel are claimed assets, not demonstrated ones.

**Round purpose framing (pinned): this is a PIPELINE-VALIDATION round, not a production-training
round.** The deliverable is proof the flywheel turns — trajectories → curated SFT corpus →
trained policy → (contingent) RL against the live verifier → measured lift on held-out members —
not the model that powers the product. Once the loop demonstrably works, every future family
built is automatically training data; the production-scale run over a widened suite is a cheap
re-execution (LoRA + per-token pricing), a later round. The gate language follows this framing:
we gate on "the pipeline turns and lifts," not "the trained model beats haiku."

**Why now, not later with a richer suite (ratified in-conversation 2026-07-05):** (1) the
matched-pair training target (HarnessForge prior) required an evolved, frozen, hashed harness —
scaffold-psgc-v1 exists as of this week and this round is what it was built for; (2) a suite
widened before the pipeline is proven is built blind — if the reward channel is insufficient for
training (unforeseen hacking, sparse gradient, non-converting trajectories) we want to learn it
small; training feedback is also what makes the coverage axis (C in V/D/G/C) measurable;
(3) "later" is cheap to reach from here — sequencing pipeline-first costs almost nothing.

**Four decisions locked by the user (2026-07-05):**
1. **Deliverable = staged: SFT gate, RLVR contingent.** Full pipeline through a real SFT run
   with measured before/after on dev-eval members; the online-RL phase proceeds only if the SFT
   result and remaining budget justify it. (HarnessForge prior: SFT on curated trajectories
   captures most of the gain at ~4× fewer rollouts.)
2. **Substrate = Tinker API as the interface, Thinking Machines managed service as the executor,
   native lab driver for the environment.** SkyRL implements the Tinker API, so the training
   loop is portable to self-hosted GPUs unchanged — the escape hatch that neutralizes lock-in.
   Harbor was assessed and REJECTED for the env layer (wrong layer: container-per-rollout
   orchestration for terminal agents solves a problem we don't have; our env is bespoke, local,
   already isolated where it matters, and the walls/attribution machinery is ours) — but its
   token-bookkeeping requirement is adopted as a driver spec (see below). Economics favor
   managed per-token pricing decisively: our env stepping is slow (DB + Docker + grading), and
   per-token billing means env think-time costs zero, vs. wall-clock GPU rental idling.
3. **Portfolio = calibration pass decides.** Difficulty-in-band is trainee-relative: families
   retired because *Claude* models aced them (member_summary, pairwise, covoting) re-enter the
   candidate portfolio for a 4–8B open model. Phase 1 baselines the trainee under
   scaffold-psgc-v1 across briefing5 + the retired-as-saturated families; measured failure rates
   pick the training portfolio by the V/D/G/C axes.
4. **Reward = grounded-gated (this decision IS the REV 4.9 contract bump).** RL/SFT-selection
   reward = graded-correct AND grounded-reconciled. Round 2R showed grounded⇔correct
   non-overlapping on this data; gating on grounded closes the lucky-guess reward-hacking
   channel. Shaped/partial-credit reward REJECTED (classic hacking surface; furthest contract
   movement). Exactly ONE declared contract bump (REV 4.9), bundled with the record-level
   `criteria_*`/`harness_hash` trace channels flagged since Round 3.

**Deferred to /ce:plan (user directive):** trainee model selection. Working center =
Qwen3-8B, fallback Qwen3-4B; the Phase-1 calibration pass decides empirically (want meaningful
failure under the harness pre-training: not ~0%, not ~100%), and the plan phase verifies
Tinker's current model menu first (several Qwen3 variants were retired June 2026).

## In Scope

### Phase-1 unconditionals (needed by every variant of the round)
- **Open-model driver**: a new solver in OUR stack that drives a non-Claude policy through the
  existing tool surface (SQL research tools, `--network none` run_python, interceptor,
  scaffolds, graders). Speaks to Tinker's sample endpoint (and any OpenAI-compatible endpoint
  for calibration). Solver-side only — no contract movement; attribution reuses existing
  plumbing (policy dict gains trainee model + adapter/checkpoint id; module_hashes gains the
  driver module).
- **Token-preserving by design (the Harbor lesson, adopted as spec)**: the driver records the
  exact per-turn token IDs and masks the policy experienced — not flattened text. With Tinker
  the tokens exist client-side (sampling comes FROM the trainer); the driver must keep them.
  `TraceRecord` today logs tool-call events, not token streams — the token channel is additive
  telemetry, shape pinned at plan time.
- **Trainee calibration pass**: baseline the candidate trainee(s) under scaffold-psgc-v1 AND
  under BASELINE config across briefing5 + member_summary + pairwise + covoting on dev.
  Output: the training portfolio (V/D/G/C-scored), the trainee pick, and the trainee's
  flip-rate (needed to size the SFT gate's min_delta — Claude flip-rates don't transfer).
- **SFT corpus curation + export**: teacher = sonnet under scaffold-psgc-v1 (~0.97 pooled);
  the ~600 banked reward-labeled trajectories seed it, a dedicated teacher-generation pass on
  dev supplies volume. Curation is by EXPLICIT filter (graded-correct ∧ grounded), never by
  assuming the bank is unbiased — promoted-config rows post-select grounded (pinned Round-3
  caveat). Rejection→retry→correction events inside trajectories are retained as training
  signal (teach the retry behavior), not stripped. Export re-renders trajectories through the
  trainee's own chat/tool-call template.
- **REV 4.9 contract bump** (the round's single declared bump): grounded folds into the
  reward predicate for training-facing consumers; record-level `criteria_*` and
  `harness_hash` channels added. Golden pins re-referenced once with provenance, same
  discipline as the Round-3 normalization re-pin.

### The SFT gate (the round's committed experiment)
- One real SFT run on Tinker (LoRA), trained on the curated corpus, matched-pair (the scaffold
  text/system prompt the model will run with IS in the training context — train in the harness
  it runs in).
- Before/after measured on **dev-eval members** the corpus never saw: train/eval member split
  WITHIN dev (salted, committed before training — same discipline as the Phase-1/2 boundary
  salt in Round 2R); the true holdout stays sealed for the public-benchmark report.
- Pre-registered min_delta from the trainee's own calibration flip-rate; paired analysis reuses
  the Round-3 machinery (`graded_correct`, config-fixed comparisons, McNemar) — the trained
  policy is just another arm with attribution.

### RLVR phase (contingent; trigger = SFT gate passes + budget headroom)
- Online RL against the live verifier: Tinker-API loop (GRPO-family per the staged Thinking
  Machines recipe priors — GRPO + CISPO + interleaved per-task batches + OPD as the reference
  recipe; exact algorithm menu verified against Tinker at plan time), reward = the REV 4.9
  grounded-gated predicate, rollouts through the native driver on the calibrated portfolio.
- Same measurement protocol as the SFT gate (dev-eval members, pre-registered delta).

### Budget & economics (first round with external dollar spend)
- Tinker credits ($150 new-user) expected to roughly cover the SFT-gate phase; a HARD spend cap
  is pinned in the plan, and spend beyond credits is a named user decision, never autonomous.
- Plan phase verifies current Tinker pricing/model menu/rollout-latency fit BEFORE any spend.
- Round-3 economics conventions carry forward: build-lane tags (`codex-ok` for the driver's
  mechanical scaffolding vs `claude-core` for contract surface/reward/stats), session
  model-tiering, sleep-between-long-runs.

### Round gate
Pipeline demonstrated end-to-end with lift: SFT'd open model shows a min_delta improvement over
its own pre-SFT baseline (both under scaffold-psgc-v1) on dev-eval members, pre-registered
(REV 4.10 for the gate run), with full attribution (trainee + adapter id + harness config +
mechanisms/driver hashes) in every trace; exactly one contract bump (REV 4.9, declared);
holdout untouched; walls intact. The RLVR phase, if triggered, gates separately on its own
pre-registered delta. "Trained model ≥ haiku+harness (0.80 all-pass on briefing5)" is the
HEADLINE TARGET, reported wherever it lands — it is NOT the gate.

### Contingent (stretch, trigger-gated)
- **RLVR phase** (trigger above).
- **New family build**: only if calibration shows the existing portfolio has insufficient
  in-band coverage for the trainee (fewer than ~2 families with meaningful failure rates).

## Out of Scope
- **Production-scale training / the production model** — that is Round 5+, a re-execution of
  this pipeline over the widened suite.
- **Product integration of the trained artifact** (assistant stays Claude via Agent SDK); the
  cheap-specialist-for-bulk-analysis option is future value, not this round.
- **Harbor adoption** (assessed and rejected for the env layer); **self-hosted training
  execution** (SkyRL remains the documented escape hatch only — no GPU rental this round).
- **Holdout access, public-benchmark packaging/report** (the unseal milestone comes after
  training rounds).
- **Training Claude models** (not possible; the trainee is open-weights by necessity).
- Open items riding along untouched: haiku_web turn-cap re-examination, person_party_spans
  gold bug, completion-guard semantics for future loop rounds, frontend-branch review
  (product track, parallel).

## Key Constraints
- Frozen-contract discipline unchanged: REV 4.9 is the round's ONE declared bump; any other
  contract-hash movement is a red flag. Graders/tolerances/gold never weakened; gold trusted
  SQL only; golden pins move only with declared provenance.
- **The training loop optimizes the policy, never the eval**: reward computation imports the
  contract read-only; nothing training-side may touch grading, gold, tolerances, templates, or
  sampling. The trainee never sees `inst.gold`/`inst.params` (same wall as mechanisms).
- Matched-pair provenance per HarnessForge: every trained checkpoint records the exact harness
  config hash + mechanisms/driver module hashes it was trained against (the three-key policy
  attribution, extended with adapter id).
- Dev-only for all training/calibration; train/eval member split salted and committed before
  training; holdout sealed.
- No ingestion during runs (fresh run_id remedy, never override); multi-model comparison runs
  stay agent-sdk sequential; the open-model driver's rollout concurrency vs. the shared
  Postgres/Docker is a plan-phase decision (read-only DB parallelism is available if needed).
- External spend is capped and user-gated (see Budget); wall-clock remains the binding resource
  for env stepping.

## Codebase Context
Everything on main @ cb6f5f3: promoted scaffold-psgc-v1 as named default `ours` config
(config 1270f449…, mechanisms module a0595b7c…), walled `harness_frame.py` +
`harness_mechanisms.py`, three-key policy attribution, `graded_correct` shared predicate,
loop/analysis machinery (`loop_harness.py`, `lift_analysis.py` config axis), normalized hash
pins (contract 094ee8c4…, content d731706a…), REV 4.8 with r3conf results, ~600 reward-labeled
dev trajectories (r2rbrief 240 + screens ~200 + r3conf 240; promoted-config rows post-select
grounded), validated grounding recomputers (`grounding.py`, v2 contract), dev/holdout member
split + `audit_split`. Reference points: haiku_ours 0.80 all-pass / 0.937 pooled,
sonnet_ours 0.967 rollout all-pass / ~0.97 pooled on briefing5 under the promoted config.

## Open Questions (for /ce:plan)
- **Trainee model pick** (deferred by user): Qwen3-8B vs 4B vs menu-dependent alternative;
  verify Tinker's live model menu + exact prefill/sample/train prices; spend-cap sizing from
  those numbers.
- **Driver architecture**: how the trainee's tool-call format (Qwen3 chat template) maps onto
  our tool surface; how interceptor rejections and scaffold text render for a non-Claude
  policy; sync vs async rollout stepping against Tinker's sample endpoint; concurrency.
- **Token/mask channel shape**: additive telemetry on TraceRecord vs sidecar files (trace
  schema bump vs sidecar — leaning sidecar to avoid a schema bump beyond REV 4.9's channels).
- **SFT corpus mechanics**: volume target (is ~600 seed + how much teacher generation?);
  re-rendering banked Claude trajectories into the trainee template (tool-call format
  mismatch — what's translatable, what must be regenerated natively); whether retry events
  need special loss masking.
- **REV 4.9 exact shapes**: `criteria_*` per-field record channels; where `harness_hash` lands
  record-level; whether `grounded` folds into `score` for training consumers only or globally
  (leaning: training-facing reward predicate only, scoring formula unchanged — smaller bump).
- **SFT-gate min_delta procedure**: computed from trainee calibration flip-rate (Round-3
  power-calibration pattern, new subject); n for the before/after arms.
- **Train/eval member split mechanics**: fresh salt within dev; interaction with the existing
  dev/holdout split audit.
- **RLVR recipe mapping**: which parts of the TM recipe (GRPO/CISPO/interleaved/OPD) Tinker's
  primitives support directly vs. what the cookbook provides vs. what we'd write.
- **Autonomy envelope v2**: how much of calibration/teacher-generation/screening runs
  unattended under Round-3-style session grants (training launches themselves are user-gated
  by spend).
