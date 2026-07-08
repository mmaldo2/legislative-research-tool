---
date: 2026-07-07
topic: Round 5 — transfer, suite widening, and the probe-decided training round
scope-mode: selective-expand
status: approved
follows: docs/scopes/2026-07-05-round4-rlvr-sft-pipeline-scope.md (Round 4 complete, PR #57 @ a0c00eb)
---

# Scope: Round 5 — Does It Transfer, and Train Where the Gradient Is

## Problem
Round 4 proved the pipeline creates capability WITHIN trained families (Qwen3.5-4B:
0.05→1.000 majority all-pass on unseen dev-eval members, REV 4.10 all gates). Two things it
could not answer: (1) does the trained policy TRANSFER to families it never trained on — the
question that determines whether the learned thing is "the harness method" or "two task
recipes"; (2) can the pipeline scale beyond a two-family portfolio — which is also the only
source of remaining gradient, since the trained model saturates both trained families
(RLVR was declined for exactly this reason). Round 5 widens the suite (simultaneously the
difficulty supply), measures transfer, and runs the training round the transfer evidence
selects. The public-benchmark report and holdout unseal stay DOWNSTREAM as their own capstone
event (one-shot; lands at maximum strength).

**Four decisions locked by the user (2026-07-07):**
1. **Probe decides the training branch.** The transfer probe (r4sft0-ep2 on untrained
   families, ~$5) runs first; BOTH branches pre-registered with a pinned decision rule:
   strong transfer → RLVR from r4sft0-ep2 on the widened suite (the round-4 token-sidecar +
   REV 4.11 carry-forward specs finally execute); weak transfer → widened-corpus SFT-v2
   first, RLVR contingent after. The round-4 calibration-decides pattern, one level up.
2. **Widening = the pinned three + contingency:** covoting (grounding recomputer + split-aware
   lift variant), pairwise payload redesign (a compact columnar member-record tool — the
   round-2R bulk-tool precedent — so two members fit the 64K trainee window), and the
   person_party_spans gold fix to unfreeze family9. Net-new family design only on a pinned
   trigger (insufficient in-band coverage after these land).
3. **Corpus strategy = hybrid, probe-informed:** transfer-strong families →
   SELF-DISTILLATION (rejection-sample the trained model at ~$0.04/episode, curated by the
   SAME grounded training_reward filter); transfer-weak families → sonnet teaches (the
   proven 100%-yield round-4 recipe, wall-clock cost).
4. **Public report = capstone AFTER round 5** (confirmed out of scope; holdout stays sealed).

## In Scope

### Phase A — Transfer probe (the round's cheapest highest-value experiment; runs FIRST)
- r4sft0-ep2 vs base, paired, on UNTRAINED task shapes: covoting-class and
  pairwise-redesigned-class instances (dev-train members; small n, k=1–2; ~$5).
- **Pre-registered branch rule** (exact thresholds pinned at plan time from round-4/5
  calibration variance): transfer-strong / transfer-weak per family → selects RLVR-first vs
  SFT-v2-first AND the per-family teacher assignment (decision 3).
- NB the probe needs the widened families to EXIST first → Phase A executes after the
  widening builds (Phase B) but before any training spend; "first" = first experiment.

### Phase B — Suite widening (the build phase; ONE declared contract bump)
- **covoting:** grounding recomputer (contract-file edit — rides the round's single declared
  bump) + split-aware lift variant (dev/holdout + train/eval aware, refusal twins, the
  established lift pattern).
- **pairwise payload redesign:** a compact columnar variant of the member-record tool
  (distinct tool NAME per the round-2R precedent; name-keyed grounding parser allowlist), so
  2×member records fit 64K with headroom; pairwise lift variant regenerated on it; its
  recomputer joins the same bump if grounding semantics need touching.
- **family9 unfreeze:** fix the person_party_spans as-of divergence (gold-side; trusted SQL
  only), re-verify against the Clerk on the known cases (Kiley/Sablan), then family9's lift
  variant + recomputer (same bump) if it calibrates in-band for the trainee.
- **Exactly ONE contract bump** (REV 5.0 or 4.11 — naming at plan time) bundling all
  recomputers, executed with the full REV discipline (prereg doc → one commit → golden pins
  move once with provenance).
- Trainee-relative calibration of every widened family (base 4B + trained arm) — in-band
  membership decides the training portfolio, the round-4 pattern.

### Phase C — The training round (branch per Phase-A rule)
- **RLVR branch:** token sidecar (the round-4 pinned spec: write-ahead, single-writer,
  (run_id, instance_id, rep) keys) + REV-4.11-style prereg (importance_sampling/CISPO,
  group-centered advantages, remove_constant_reward_groups, pinned abort criteria, the
  laundering audit with token-stream ordering) from r4sft0-ep2 on the in-band widened
  portfolio; reward = the frozen training_reward predicate.
- **SFT-v2 branch:** hybrid corpus per decision 3 (self-distilled + sonnet-taught, both
  through the SAME exporter gates: two-stage gold wall, scans, Datum hashes), widened
  train/eval instance sets, LoRA per the round-4 recipe, probe-selected checkpoint, paired
  gate on dev-eval.
- Either branch gates on a pre-registered paired comparison (REV-numbered, McNemar,
  min_delta from calibration flip-rates with the absolute floor rule); the trained-v2
  artifact gets the full provenance chain (corpus hashes + adapter lineage: r4sft0-ep2's
  provenance chains INTO the new record if RLVR-from-adapter).
- The **trained arm becomes a standing baseline**: r4sft0-ep2 (and trained-v2) join the
  named-arm registry for all future comparisons.

### Round gate
Transfer probe answered under prereg; ≥2 new families live in the suite with recomputers +
lift variants + trainee-relative calibration; exactly one contract bump; the branch-selected
training round completes its pre-registered gate (pass OR clean pipeline-validated negative);
holdout untouched; provenance chains complete.

### Carried context (post-Fable-wall execution)
- Judgment work (this scope, the plan, prereg docs) is front-loaded; execution phases are
  spec-driven and runbook-committed so lower-tier sessions run them mechanically (the round-4
  pattern, proven across session boundaries). Build-lane tags + model-tiering conventions
  carry forward.
- Round-4 close-out residual: the adapter PEFT-export provenance commit lands on main when
  Tinker's archive queue delivers (nothing downstream blocked; the tinker:// path serves
  round 5).

## Out of Scope
- **The public-benchmark report + holdout unseal** (locked: its own capstone after round 5).
- **Production-scale/product integration** of trained artifacts (assistant stays Claude).
- **Frontend track** (parallel product work: branch review + live-backend QA — interleaved
  between lab runs, not part of this scope).
- Net-new family design unless the Phase-B trigger fires; haiku_web turn-cap and loop
  completion-guard semantics stay parked; no second contract bump (default zero further).

## Key Constraints
- Frozen-contract discipline: ONE declared bump; graders/tolerances/gold never weakened; gold
  by trusted SQL only; golden pins move only with provenance; holdout sealed.
- Training optimizes the policy, never the eval (walls unchanged); self-distilled corpus rows
  pass the SAME curation + integrity gates as teacher rows — self-distillation is a teacher
  swap, never a filter swap; its provenance marks the generating policy (adapter lineage).
- Train/eval member salt unchanged (round4-trainsplit-2026-07-05) — new lift variants adopt
  it; mixed-pair rule applies to covoting/pairwise (two-member instances).
- No module-hashed edits during live runs (the round-4 lesson, now a named rule).
- Spend: fresh round cap ~$250, per-phase sub-caps at plan time, meters/gates in code, overage
  = named user decision. Multi-model Claude comparisons stay agent-sdk sequential.

## Codebase Context
Everything on main @ a0c00eb: the full round-4 training pipeline (teacher_corpus_run →
sft_corpus exporter → tinker_runs → gate_run), OpenModelSolver + adapter cell axis,
train_split + fail-closed two-salt audit, frozen training_reward (contract 097f30f3),
scaffold-psgc-v1 (1270f449), r4sft0-ep2 (tinker://38b42e5c…, PEFT export in flight),
round-4 corpora (693 rows, hashes 357da57f/47121613), REV 4.9/4.10 with results, the
round-4 plan's Phase-5 RLVR specs (token sidecar design, REV 4.11 skeleton) as carry-forward
inputs, person_party_spans bug notes in memory, covoting frozen template
(family6.covoting_disagreement) as the variant's source.

## Open Questions (for /ce:plan)
- Transfer-probe thresholds: what delta over base on an untrained family = "transfer-strong"
  (pin from calibration variance; per-family, since covoting and pairwise may split).
- Probe instance shape for covoting BEFORE its lift variant exists (frozen-template probe on
  dev-train members vs build-variant-first ordering inside Phase B).
- The compact pairwise tool's payload design (columnar legend format; target ≤14k tokens per
  member) + whether pairwise grounding needs a recomputer edit or reuses the summary core.
- family9 in-band question: is member_party_at_vote even hard for a 4B under the scaffold
  (it may calibrate too easy → stays product-only).
- RLVR loop concurrency + episode budget under Tinker's clock-cycle model; group size at our
  episode cost; whether the RL eval reuses the r4gate0 instance set or draws fresh.
- Self-distillation volume/yield modeling (rejection-sampling a 4B on in-band-hard families:
  expected keep-rate vs sonnet's 100%).
- REV numbering (4.11 vs 5.0) + whether the pairwise tool addition moves content_hash
  (templates) — legitimate growth, declared at plan time.
