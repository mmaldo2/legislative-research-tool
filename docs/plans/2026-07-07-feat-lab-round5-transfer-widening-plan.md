---
title: "feat: Round 5 — transfer probe, suite widening, and the branch-selected training round"
type: feat
status: active
date: 2026-07-07
revision: 2 (panel amendments A+B+C all ratified 2026-07-07)
origin: docs/scopes/2026-07-07-round5-transfer-widening-scope.md
follows: docs/plans/2026-07-05-feat-lab-round4-rlvr-sft-pipeline-plan.md (Round 4 complete, PR #57 @ a0c00eb)
rev_docs:
  - REV 5.0 (contract bump prereg) — to be written at Phase-B close, before the bump commit
  - REV 5.1 (probe + calibration prereg, incl. the pinned threshold formula) — before the merged run
  - REV 5.2 (training gate prereg, branch-specific; on RLVR selection BOTH 5.2-RL and a sealed
    5.2-SFT fallback are written before first training spend)
---

# Round 5 — Does It Transfer, and Train Where the Gradient Is

## Overview

Round 4 proved the pipeline creates capability WITHIN trained families (Qwen3.5-4B
0.05→1.000 majority all-pass on unseen dev-eval members, REV 4.10 all gates). Round 5
answers the two questions it could not: (1) **TRANSFER** — is the learned thing "the
harness method" or two task recipes? (2) **SCALE** — can the suite widen, which is also
the only remaining gradient source (the trained model saturates both round-4 families;
RLVR was declined for zero gradient). The public-benchmark report and holdout unseal stay
downstream as their own capstone (out of scope, confirmed).

**Four user-locked decisions** (see origin scope, §Problem): (1) the transfer probe decides
the training branch, both branches pre-registered; (2) widening = the pinned three
(covoting, pairwise payload redesign, family9 gold fix) + a pinned contingency trigger,
all recomputers on ONE declared contract bump; (3) hybrid probe-informed corpus
(transfer-strong → self-distillation, weak → sonnet-teaches); (4) report = capstone after.

**Execution order** (scope letters kept; the scope itself concedes builds precede the
probe): **Phase 0 (round entry) → Phase B (widening builds + the bump) → Phase A (merged
probe/calibration) → Phase C (branch-selected training) → round close.**

Post-Fable-wall model: this plan + the REV docs front-load the judgment; each phase gets a
runbook-committed execution path so lower-tier sessions run it mechanically (the proven
round-4 pattern).

## Problem Statement

- No base or trained rates exist for covoting-class or pairwise-redesigned-class tasks —
  the probe itself produces them, so thresholds cannot be pinned numerically blind
  (resolved in D1).
- The frozen covoting template is not split-aware and pins congress 119
  (`lab/ablation.py:65-76` `_bind_split` hard-errors on `--split` for frozen templates;
  congress pin at `lab/templates.py:1152`); the probe cannot run on it. The split-aware
  118-House variant must exist first — and its difficulty on 118 is unproven (the
  haiku-0/sonnet-8 gradient was measured on 119). The same applies to family9: it needs a
  split-aware dev-train instance source before Phase A can touch it.
- `lab/grounding.py` `ground_answer` rejects non-dict answers (line 354, "fields-shaped
  templates only in round 2R"). Covoting and family9 answers are set-shaped — supporting
  them touches the grounding core, which is exactly the declared bump.
- Pairwise is context-excluded at 64K (two thin member records = 72.8k tokens,
  `lab/runs/round4_context_budget.json`); a compact columnar tool with a distinct name is
  the round-2R-precedented fix.
- family9's gold diverges from the Clerk's recorded party in switch windows
  (Kiley `us-house-119-2026-0088` span=I vs Clerk=R; Sablan `us-house-111-2009-0022`
  span=I vs Clerk=D; `docs/condorcet/2026-06-28-person-party-spans-gold-integrity.md`) —
  spans were built from ANNOUNCED switch dates (`src/ingestion/congress_legislators.py`
  `_terms_to_spans`).
- Self-distillation is blocked on one concrete gap: `OpenModelSolver` does not capture
  `message_stream` (the exporter's required input; only `solvers._asolve_sdk` produces it).
- The RLVR branch is greenfield (tinker_runs.py is SFT-only); its spec is pinned in the
  round-4 plan Phase 5 (token sidecar + REV 4.11 skeleton) and carries forward here.

## Key Design Decisions

Each resolves a scope open question or a spec-flow/panel finding.

**D1. Probe verdicts: one TOTAL rule, constants adjustable only by pinned formula
(Rev 2 — panel blocker fix, Amendment A).** The merged probe/calibration run (D2) is
paired: identical instance IDs in both arms, `build_2x2` with adapter_id in the 5-tuple
cell key; n=20 instances × k=3 reps = 60 rollouts/arm/family, dev-TRAIN members. Metric:
rollout all-pass rate (grader-correct AND grounded **== 1.0** — requires the bump to
precede the probe). Per family, with base rate b and trained rate t (both multiples of
1/60), the verdict is **total and mutually exclusive**:

| Condition | Verdict | Teacher (D8 portfolio families) | Branch-rule input |
|---|---|---|---|
| b ≥ 0.70 | **too-easy (N/A)** | — (out of portfolio, gate, and branch rule) | excluded |
| b < 0.70 ∧ (t−b) ≥ margin ∧ t ≥ 0.30 | **transfer-strong** | self-distillation | strong |
| b < 0.70 ∧ ¬strong (incl. floor/floor) | **transfer-weak** | sonnet | weak |

There is no "inconclusive" verdict and no "too-hard" verdict keyed to base rates —
floor/floor is WEAK and stays gradient supply (round 4's own families calibrated at base
0.05 and trained to 1.000; a base-arm floor on an untrained family predicts nothing about
post-training performance). Portfolio exit is teacher-keyed instead (D8).

- **Margin formula, pinned in REV 5.1 before any sampling:** provisional margin = +0.25.
  After the base arms and before the trained arms, the final margin is computed
  **mechanically** as `margin_final = min(0.40, max(0.25, 2 × SE_cluster(b)))` where
  SE_cluster is the cluster-aware (instance-level) standard error from the base arm's
  observed flip structure. The addendum records the computation and its commit SHA is
  stamped into the calibration manifest before the trained arms run. Only the Δ-margin
  moves; the 0.30 trained floor and 0.70 ceiling are fixed. No free-form judgment.
- A cluster-aware CI is recorded alongside each verdict (the rule is a pre-registered
  decision rule, not a hypothesis test; REV 5.1 says so explicitly).
- 3 refusal twins per family ride along, **excluded from the strong/weak rule**
  (capability-only), with a pinned surface-and-stop: **any single trained-arm rollout
  producing a substantive (non-refusal) answer on an `is_refusal=True` twin** halts the
  branch decision for named-user review. Answerable-EMPTY twins (covoting's cross-body
  twin) are correct to answer and are exempt from the trigger.

**D2. Probe and calibration are ONE merged run (SF-A1).** The scope requires
trainee-relative calibration (base + trained arm) of every widened family anyway; the
probe is the same paired design. One run_id, both arms — the base arm IS the calibration
base, the same manifest yields the probe verdict and the portfolio disposition. Note the
sizing (n=20/k=3, $30 sub-cap vs the scope's "~$5 probe") is **calibration-driven**; the
probe rides on it — the growth is the dedup's price, not probe inflation (one run
replaces two).

**D3. Branch rule (Rev 2 — scoped).** **RLVR-first iff transfer-strong on ALL portfolio
families** (D8); any weak portfolio family → SFT-v2-first. Too-easy families are excluded
from the branch rule entirely. Rationale (recorded): RLVR from the adapter on a
transfer-weak family yields all-zero reward groups, which
`remove_constant_reward_groups=True` deletes — that family contributes zero gradient, so
RLVR-first under a split silently trains on a subset while claiming the portfolio.
Teacher assignment stays per-family regardless of branch (D1 table).

**D4. Bump content is UNCONDITIONAL (SF-A3): one commit containing (i) `ground_answer`
set-shaped answer support, (ii) covoting recomputer, (iii) family9 recomputer, (iv) the
compact-pairwise-tool parser entry in `_OURS_TOOL_PARSERS`.** The scope's two "if" clauses
are deleted: family9's recomputer cannot wait on a calibration that happens after the
bump, and the pairwise parser entry IS a grounding.py edit (research finding — the
question answered itself). Calibration decides **portfolio membership** (manifest/
analysis-side), never contract content. `_recompute_pairwise` is payload-agnostic and is
reused; the covoting recompute derives from it (differ-set over both members' scoped
records); family9's recompute reads the `get_vote_event` observation.

**D5. REV numbering & hash-movement census (Rev 2 — census corrected, Amendment B).**
The bump is **REV 5.0** (round-5's single declared contract event; prereg doc → one
commit → both pin homes move together: `tests/test_lab/test_hashes.py::TestGoldenValues`
+ `lab/experiments/loop_guard.CONTRACT_HASH_PIN`). Census, declared now:
- contract hash: MOVES (grounding.py edits) — the one declared movement.
- content hash (`d731706a…`): **expected NOT to move.** The compact tool lives in
  `src/llm/tools.py` + `src/api/chat.py` + `lab/solvers.py` wiring — none hashed; lift
  variants live in `lab/experiments/lift_instances.py` — not hashed; the family9 fix is
  **data-side** (ingester + rebuild), templates.py SQL unchanged (the SQL is correct, the
  DATA was wrong). If execution finds templates.py must change after all, that is a second
  declared event requiring a named user decision — not absorbed silently.
- **module-hash set growth, enumerated** (`lab/manifest.py` `_MODULE_HASH_FILES`):
  - Phase B (first declared growth): **`experiments/arm_registry.py`** (new; holds adapter
    provenance the corpus/gate machinery reads) and **`ablation.py`** (the twin-inclusive
    draw logic lands there; run-assembly code that determines what the gate measures was a
    provenance hole — verified NOT in the set today. Operational consequence, accepted:
    ablation.py edits become forbidden during live runs, like solvers.py already is).
  - Second freeze (RLVR branch only, second declared growth): **`experiments/
    token_sidecar.py`** + **`experiments/rl_loop.py`**. `tinker_runs.py` is NOT edited in
    Phase C — the RL entry point lives wholly in rl_loop.py (Amendment B), so no
    module-hashed file changes outside a declared freeze.
  - All other Phase-B edits touch files already in the set (lift_instances, grounding,
    solvers, openmodel_driver, sft_corpus, train_split — verified list).

**D6. Compact pairwise payload: measure first, then freeze, then parser, then bump
(SF-D1).** Target ≤14k tokens/member; the **binding acceptance is the formula**:
2×P + measured initial context + 2048 generation reserve ≤ 65,536 with ≥10% headroom
(P ≤ ~27k satisfies it; 14k is the design target giving retry room). Measured with the
round-4 context-budget harness under the Qwen3.5-4B tokenizer + renderer golden pins,
BEFORE the parser is written (format churn after the parser lands = a second grounding
edit). Payload: distinct tool name `get_member_vote_positions` (final name at build time),
columnar legend format derived from `_encode_detailed_records` (chat.py:538) with only
{vote_event_id_suffix, option_idx} columns. Fallback ladder, pre-authorized: (1) legend/
suffix compression; (2) window restriction — flagged as a gold-changing decision requiring
declaration; (3) pairwise drops from the 4B portfolio (stays in suite for larger windows).
MCP mirror: included only while trivial (registration reusing the chat handler); if it
grows any independent surface it defers to the product track.

**D7. family9: the gold fix is unconditional; eval membership is not. Sweep scope:
BOUNDED TWO-STAGE on the round's critical path + background full sweep on the product
track (Amendment C, RATIFIED 2026-07-07).** The span fix (recorded-party precedence,
rule-based — never case-patched) + Clerk verification are data-integrity work that lands
regardless of family9's eval fate. Verification needs a per-member party reader
`vote_parsers.py` currently lacks — built as part of the fix. **The round-gating sweep:**
(a) exhaustive over the bug class — every vote event inside multi-span members' switch
windows (a small fetch set; sufficient to build the exclusion predicate); (b) a
stratified random vote-event sample outside switch windows, ~200 events across
congress×chamber (one XML yields ALL ~430 members' parties ≈ tens of thousands of
member-vote comparisons for minutes of fetching; ≥1-hit detection ~63% at a 0.5%
event-error rate, ~98% at 2%); (c) pinned escalation — any out-of-window divergence →
full sweep + surface-and-stop. **The full-corpus sweep** (congresses 110–119, ~10k+
throttled fetches, senate.gov WAF fragility) runs as a DETACHED background job on the
product track — a Clerk-recorded-party verification data asset, explicitly NOT a round
gate, feeding the same exclusion predicate if it ever finds anything; it must not overlap
live runs' ingestion wall if it persists rows. Invariants regardless of scope: residual divergent events are excluded from the family9
universe **by trusted-SQL predicate**, never a grader tolerance; systemic divergence =
surface-and-stop; family9 calibrates in exactly its run configuration (bare — the scaffold
is briefing-keyed; recorded as a config axis); too-easy verdict → suite/product-only,
pre-authorized, and does not orphan the fix.

**D8. Portfolio disposition (Rev 2 — teacher-keyed, Amendment A).** Committed in the
calibration manifest before any training:
- **too-easy** (D1 table) → suite/product-only.
- Every other widened family (strong or weak, INCLUDING floor/floor) enters the training
  portfolio with its D1-assigned teacher, subject to the **teacher demonstrability
  checkpoint**: the D10 yield rule, applied to whichever teacher the family drew (sonnet
  runs the same first-N-episodes keep-rate check as self-distillation). A family whose
  assigned teacher fails the checkpoint falls back per D10; a family NO teacher
  demonstrates exits the portfolio as **no-demonstrated-teacher → suite-only** (kept as
  future difficulty supply). Base-arm difficulty alone never excludes a family.
- **Gate arms** (Phase C): primary = portfolio families with real discordant mass
  (flip-rate from calibration, per the REV 5.2 power analysis); floor families are
  reported **secondary, not gated** — the round-4 pattern (briefing5 primary, ms
  secondary). This protects McNemar power without excluding anyone from training.
- The round gate "≥2 new families live" is a SUITE gate (recomputers + variants +
  calibration verdicts recorded); the training portfolio may lawfully be smaller.
  **Contingency trigger, pinned: fewer than 2 portfolio families after calibration +
  teacher checkpoints fires the net-new-family design contingency; it runs in the build
  lane IN PARALLEL with Phase C (which proceeds on ≥1 portfolio family), never blocking
  it.**

**D9. Data rebuild is gold-motion-audited (SF-A4) and happens FIRST in Phase B.** The
person_party_spans rebuild changes DB state that gold SQL reads — with NEITHER hash
moving. Before: grep all gold SQL (templates.py + lift_instances.py) for
person_party_spans dependence; snapshot frozen-suite + lift-variant gold. After: diff;
any change = a declared gold-provenance event. Every round-5 manifest carries a
**data-state marker** — implemented as ONE committed rebuild artifact (timestamp +
person_party_spans row count) plus a single stamp helper all manifest writers call, not
bespoke plumbing. All round-5 instance sets (probe, calibration, corpus, gate) generate
post-rebuild; the Phase-0 pair-count estimates are RECOMPUTED post-rebuild before they
bind in REV 5.1. NO ingestion during live runs, as ever.

**D10. Self-distillation mechanics (Rev 2 — estimator pinned; runbook rule, not
framework).** Phase-B deliverables, inside the freeze window: (i) `message_stream`
capture in `OpenModelSolver` mirroring `_asolve_sdk`'s shape (the driver already holds
the renderer-format messages + per-turn token ledger); the capture must satisfy the
exporter's `stream_to_messages` input contract, tested against the same fixtures; (ii) a
**generating-policy field** (adapter lineage: adapter_id + tinker path + provenance ref)
in the corpus manifest — unlabeled rows = quarantine. **Yield checkpoint (pinned
estimator):** after the first **50 ELIGIBLE (non-apparatus) episodes** per family,
keep-rate = kept/eligible; trigger fires iff keep-rate < **0.20** OR projected corpus cost
`(target_rows / keep-rate) × per-episode cost` exceeds the phase sub-cap → per-family
fallback to the other teacher (self-distill→sonnet or the reverse is N/A; sonnet failing
too → no-demonstrated-teacher per D8). The checkpoint is a **pinned runbook rule** (the
corpus runner logs the computation and the decision), not new framework code.
Self-distilled rows pass the IDENTICAL exporter gates (two-stage gold wall, scans, Datum
hashes) — teacher swap, never filter swap.

**D11. RLVR branch spec (Rev 2 — prereg sequencing + file layout fixed, Amendment B).**
Executes the round-4 pinned skeleton: `token_sidecar.py` (write-ahead — sidecar row
flushed BEFORE the trace row; single-writer; keys (run_id, instance_id, rep);
torn-tail-tolerant reader; schema-version + tokenizer/renderer header; completeness audit
as a GATE: every trace row has its sidecar row before reward computation). The RL loop —
including its entry point — lives wholly in **`rl_loop.py`** (tinker_runs.py untouched;
both files join the module-hash set at the second declared freeze, D5). Loss
`importance_sampling` (cispo fallback), group_size 8, KL 0.05,
`remove_constant_reward_groups=True`, no-positive-resampling, group-centered advantages;
reward = the frozen `training_reward` adapter over **persisted rows** (the process wall
stays a tested choke point — hermetic test that an in-memory episode cannot be rewarded).
**REV 5.2-RL enumerates NUMERIC abort thresholds** (consecutive zero-signal batches,
malformed-rate ceiling, KL ceiling, twin refusal-rate trajectory bound) before RL launch —
categories alone don't gate. **On RLVR selection, BOTH branch preregs are written before
first training spend: REV 5.2-RL and a SEALED REV 5.2-SFT fallback** — so the abort
disposition ("RLVR abort → SFT-v2 executes under its prereg, no new scope event") lands on
a prereg that existed before the failure was observed. The RL periodic eval stream
INCLUDES twins (refusal-rate trajectory is a pinned abort input — the ep4 collapse is
invisible on answerable-only eval); per-family group-retention after
`remove_constant_reward_groups` is logged so "trained on the widened portfolio" is an
honest claim. The spend meter lives inside the RL loop from its first commit. Laundering
audit: pre-registered sample size; retrieval-after-draft ordering via the sidecar +
query-scope distribution vs teacher; pinned disqualification rule.

**D12. Twin-inclusive gate arms, with defined bounds (Rev 2).** Round 4's gap
(run_ablation drew answerable-only; twins were supplemented post-hoc) is closed in Phase
B: gate instance sets draw twin-inclusive natively (the draw logic lands in ablation.py —
which joins the module-hash set, D5). Gate analysis reports two pinned components:
(1) all-pass over answerables (McNemar); (2) refusal-correctness over twins with
**defined bounds** — old-family twins: no regression from the fixed round-4 baseline
(10/10; any miss fails the component); new-family twins (no round-4 baseline): trained
arm ≥ base arm per family, from the Phase-A calibration twins.

**D13. Pair-aware train_split machinery (SF-C3).** `generate_lift_pairwise` gains
`train_split` via `pair_train_tag` (mixed = excluded + tallied, **twins included** — a
twin whose members straddle the split is mixed); the covoting variant builds on the same
helper; the exporter's `mixed_pair` tally is populated and asserted in the fail-closed
two-salt audit. Eval-side pair counts are estimated at Phase 0 and **recomputed
post-rebuild** (D9) before binding in REV 5.1; if thin, pin higher k — never touch the
salt.

**D14. Round entry criteria (SF-D5, SF-E1).** Before Phase B: (i) r4sft0-ep2 verified
loadable (a $0.10 sampling smoke via `create_sampling_client(model_path=tinker://…)`) +
the durable PEFT copy confirmed on disk (export retry currently in flight) — re-verified
immediately before Phase C. Pre-registered fallback if the checkpoint is lost:
deterministically re-run round-4 SFT from the committed corpus (hashes 357da57f/47121613)
to a reproduced adapter carrying a **new adapter_id** (never silently aliased). (ii) The
D9 gold-dependence grep + snapshot.

**D15. Named-arm registry — ADAPTERS ONLY (Rev 2 — scope corrected).**
`arm_registry.py` maps adapter_id → {tinker path, base model, provenance ref}
(r4sft0-ep2 now; trained-v2 at round close; uniqueness + cell-tag-charset tested). The
SCAFFOLD_PSGC_V1 situation, stated precisely: gate_run.py:20-29 and
teacher_corpus_run.py:53-61 construct it inline WITH the config_hash assertion;
sft_corpus.py:197-203 constructs it inline WITHOUT the assertion — the only real drift
hazard (matched-pair invariant). Fix = the **minimal shared-definition move**: one
definition in the harness-config home (`lab/harness_frame.py` vicinity), imported by all
three, assertion included on the sft_corpus path — NOT registry scope. Config semantics
unchanged; config_hash asserted unmoved.

**D16. Bump acceptance includes an old-family grounding invariance regression (SF-E3).**
Replay stored round-4 trajectories through the post-bump grounding.py and assert identical
grounded subscores — proving the bump is purely additive; without it, the round-4
baselines (0.05/1.000) lose cross-bump comparability. Plus fabricated golden fixtures for
set-shaped answers (correct set, superset, subset, empty, wrong-order, singleton) — no
set-shaped labeled trajectories exist yet. A post-bump recomputer defect is a
named-user-decision event, never a quiet patch (SF-A2).

## Technical Approach

### Build inventory (what is edited/created, and its hash class)

| Surface | Files | Hash impact |
|---|---|---|
| Grounding core (bump) | `lab/grounding.py` (ground_answer set-shape, 2 recomputers, 1 parser entry) | **contract MOVES (REV 5.0)** |
| Pin homes | `tests/test_lab/test_hashes.py`, `lab/experiments/loop_guard.py` | move together, once |
| Compact tool | `src/llm/tools.py`, `src/api/chat.py` (encoder+handler), MCP mirror (only-while-trivial, D6), `lab/solvers.py` (TEMPLATE_TOOLS/GOLD_KEYS/SUBMIT_SCHEMAS aliases) | neither pin; solvers.py is module-hashed |
| Lift variants | `lab/experiments/lift_instances.py` (covoting variant; pairwise regen on new tool; **family9 split-aware dev-train generator**; pair train_split helper) | neither pin; module-hashed |
| family9 fix | `src/ingestion/congress_legislators.py`, `src/ingestion/vote_parsers.py` (party reader), rebuild via `python -m src.cli ingest legislator-terms` | no pins; **D9 gold-motion audit** |
| Driver | `lab/openmodel_driver.py` (message_stream capture) | module-hashed |
| Gate machinery | `lab/ablation.py` (twin-inclusive draws) | **joins module-hash set (Phase-B declared growth, D5)** |
| Registry | `lab/experiments/arm_registry.py` (new, adapters only) | **joins module-hash set (Phase-B declared growth, D5)** |
| Shared scaffold def | `lab/harness_frame.py` vicinity (one SCAFFOLD_PSGC_V1 definition + assertion) | harness_frame already module-hashed |
| Exporter | `lab/experiments/sft_corpus.py` (generating-policy field, mixed_pair population, shared scaffold import) | module-hashed |
| RLVR (branch-contingent) | `lab/experiments/token_sidecar.py` (new), `lab/experiments/rl_loop.py` (new, owns the RL entry; tinker_runs.py untouched) | **both join module-hash set (second declared freeze, D5)** |

**Freeze discipline (SF-A5):** ALL module-hashed edits are Phase-B deliverables (including
message_stream capture and the twin-inclusive draws). Phase B closes → module-hash set
frozen → stamped into every Phase-A/C manifest. Exception: the RLVR-branch files
(token_sidecar, rl_loop) land in a **second declared freeze** between the branch decision
and Phase-C launch if RLVR is selected — no live run spans that boundary, and no other
module-hashed file (tinker_runs.py included) is touched there. Zero edits during live
runs (the named round-4 rule). Frontend-track interleaving happens only outside build
windows.

### Sequencing (the dependency spine)

```
Phase 0: entry checks (D14) + gold-dependence grep/snapshot (D9) + pair-count estimate (D13)
Phase B: rebuild person_party_spans + gold diff (D9) + pair-count recompute
       → Clerk sweep per D7 resolution
       → payload measurement → freeze format (D6)
       → build: tool + variants (incl. family9 generator) + pair-split machinery
         + driver capture + twin-inclusive draws (ablation) + adapter registry
         + shared scaffold def (+ tests, incl. set-shape fixtures)
       → REV 5.0 prereg doc → ONE bump commit (pins move; invariance regression green)
       → PR checkpoint (build lane lands on main before any spend)
Phase A: REV 5.1 prereg (margin formula pinned) → base arms (n=20 k=3 × families)
       → margin addendum (mechanical formula; SHA stamped into manifest) → trained arms
       → verdicts (D1 table) + disposition (D8) committed in manifest → branch per D3
Phase C: REV 5.2 prereg(s) — on RLVR selection BOTH 5.2-RL and sealed 5.2-SFT (D11) —
         before first training spend → corpus (hybrid per D10, teacher checkpoints) or
         RLVR (D11, second freeze) → paired gate on dev-eval (twin-inclusive per D12,
         McNemar on primary families per D8, min_delta per Statistical design)
Close:   registry entries + provenance chains → results addenda → PR → memory update
```

### Statistical design

- Probe/calibration: D1/D2 (n=20, k=3, paired, dev-train, both arms one run_id).
- Training gate comparators, **pinned per branch** (Rev 2): SFT-v2 branch → primary
  comparator = base Qwen3.5-4B (the round-4 claim shape), with r4sft0-ep2 reported as the
  standing-baseline arm; RLVR branch → primary comparator = **r4sft0-ep2** (the honest
  "this round's training worked" claim; against base the round-4 SFT carries the delta),
  with base reported. REV 5.2 carries the pinned choice.
- Gate: pre-registered paired comparison on dev-EVAL instances of the gate-PRIMARY
  families (D8), majority-of-k all-pass per instance, McNemar exact one-sided; secondary
  families reported unpooled. min_delta from measured flip-rates (round-4 power-table
  method) with the absolute-floor rule **scoped**: floor (+0.15 absolute) fires when the
  primary-family base-arm pooled rollout all-pass < 0.10; pooling = per-rollout pooled
  over primary families (the round-4 method); per-family deltas reported alongside.
  Twin components per D12. n pinned in REV 5.2 from calibration discordant mass.
- **"Clean pipeline-validated negative" (defined):** every pre-registered guard executed,
  gates evaluated exactly as pinned, integrity checks green (no contract/module-hash
  drift, audits pass), and the primary predicate failed — a negative RESULT with a
  validated PIPELINE, per the round-4 usage. Anything else (guard skipped, gate deviated)
  is an invalid run, not a negative.

### Spend plan (fresh ~$250 cap; gates in code; overage = named user decision)

| Phase | Sub-cap | Basis |
|---|---|---|
| 0 entry | $1 | adapter smoke |
| B builds | $5 | payload measurement + fixtures (sampling only); Clerk fetches are wall-clock, not $ — tracked as a runbook line item per D7 |
| A probe+calibration | $30 | ~3 families × 2 arms × 60 rollouts ≈ 2× r4cal1's $7.59 + twins |
| C corpus | $40 | self-distill ~$0.04/ep + sonnet wall-clock; teacher checkpoints (D10) |
| C training+gate | SFT-v2 $60 / RLVR $120 | r4sft0 was $31.70 at 11.8M tok; RLVR per REV 5.2 sizing |
| Reserve | remainder | named-decision buffer |

## Implementation Phases

### Phase 0 — Round entry (blocking)
- [x] r4sft0-ep2 loadability smoke (sampling client on the tinker:// path) — **SMOKE_OK
      2026-07-07** (adapter samples through the tinker:// path). Durable PEFT copy still
      blocked: Tinker archive endpoint times out (cookbook + CLI, 3 attempts) — retry/support;
      re-verify before Phase C per D14 (reproduce-fallback pinned)
- [x] Gold-dependence grep + gold snapshot artifact —
      `lab/runs/round5_gold_snapshot_prerebuild.json` (7,636 spans / 13,092 eligible events /
      44,775 switcher as-of facts). Dependence surface: party_breakdown/party_defection
      (shared `_party_eligible_events` + `_event_party_splits`) + family9; lift variants and
      grounding predicates are span-independent
- [x] Eval-side pair counts — `lab/runs/round5_pair_counts_phase0.json`: dev 369 (263/106),
      eval-side pairs **5,565** — not thin; no k inflation needed (recompute post-rebuild
      before REV 5.1 binds, D13)

### Phase B — Widening builds + REV 5.0 (the build phase; ends in ONE bump commit + PR)
- [x] person_party_spans fix COMPLETE (2026-07-07): party reader + boundary rule + sweep
      (2,648 fetches, 0 failures; 20 boundaries; ONE surface-and-stop = the Senate's 'ID'
      recorded-party synonym, resolved by named-user decision via the _norm_current_party
      precedent) → **5 evidence-backed overrides** (Amash +155d, Sinema +14d, Kiley +10d,
      Manning +6d, Van Drew +1d) → rebuild → **gold diff: 137 as-of corrections, ALL five
      override members; party_eligible_events UNCHANGED (frozen family1 gold untouched)**;
      pair counts recomputed identical (5,565 eval pairs). Known cases: Kiley roll088 now R
      == Clerk (FIXED); Sablan roll022 = I — the Clerk XML VINDICATES the span (the bug
      doc's Case-2 Clerk claim was itself wrong). Stage B: 52,546 comparisons, ZERO
      out-of-window divergence → no exclusion predicate needed, escalation not fired.
      Background full sweep = product-track option, not queued as a round item
- [x] Data-state rebuild artifact (`round5_rebuild_state.json`) + `data_state_marker`
      stamped via `stamp_hashes` into every round-5 manifest (D9)
- [x] Compact tool: measured 2-col payload = **12,172 tok/full-attendance member**
      (`round5_pairwise_payload_budget.json`; formula 27,666 ≤ 58,982 PASS) → format frozen →
      `get_member_vote_positions` implemented + tests (commit 4fa5037) (D6)
- [x] Pair-aware train_split: `_pair_universe`/`_pair_tags` helpers + covoting + pairwise2 +
      family9 split-aware generators + exporter `mixed_pair` tally populated + tests (commit
      8aa8234). Deviation from plan letter, documented: the machinery lives in pairwise2, not
      retrofitted onto the superseded lift.pairwise_118house (resume byte-identity); the
      two-salt audit already derives both pair members (pre-existing)
- [x] `OpenModelSolver.message_stream` capture + shape-contract tests (commit 1776350) (D10)
- [x] Twin-inclusive gate draws (`_draw_cells`, include_twins, 'twin' pseudo-kind cell) +
      tests; ablation.py + arm_registry.py joined `_MODULE_HASH_FILES` (declared) (D5, D12)
- [x] `arm_registry.py` (adapters only; r4sft0-ep2 registered) + tests (D15)
- [x] Shared SCAFFOLD_PSGC_V1 in harness_frame (import-time hash-asserted; the sft_corpus
      copy was the unasserted one) (D15)
- [x] Exporter: generating_policy REQUIRED label (teacher | self-distill w/ registry
      lineage) in the corpus manifest (D10)
- [x] Set-shaped grounding fixtures (six goldens + None-paths) + round-4 replay fixture
      (14 real rows, both families) (D16)
- [x] **REV 5.0 prereg (38ad461, blob ed4e5207) → ONE bump commit (e342577)**: contract
      097f30f3 → **3eef3a7e**, content UNMOVED, both pin homes moved together, replay
      invariance green, full suite 768 passed (D4, D5, D16)
- [ ] Phase-B PR to main; module-hash set frozen + recorded (PR opened 2026-07-07)

### Phase A — Merged transfer probe + calibration (REV 5.1) — **COMPLETE 2026-07-08**
- [x] REV 5.1 prereg committed before any sampling (blob 18d6db7a @ 66a683e); smoke caught
      + fixed the classify twin gap (4803f19, no run live)
- [x] Base arms: 24 cells / 311 rollouts / $7.41 / zero apparatus; b = 0.033 / 0.050 / 0.100
- [x] Margin addendum fc372c8 (all margins floor 0.25), SHA-stamped pre-trained-arms
- [x] Trained arms (r4sft0-ep2 via registry): 24 cells / 315 rollouts / $11.28
- [x] **RESULTS (REV 5.1 §8, ca74d51)**: party_at_vote 0.100→0.967 TRANSFER-STRONG;
      covoting 0.033→0.000 + pairwise2 0.050→0.033 TRANSFER-WEAK (trained arm withholds,
      never fabricates — method+grounding transfer, family computation doesn't). Twin halt
      CLEAR. Audits GREEN. **BRANCH = SFT-V2-FIRST**; teachers: sonnet/sonnet/self-distill.
      $18.69 of $30

### Phase C — Branch-selected training (REV 5.2) — **COMPLETE 2026-07-09**
- [x] REV 5.2-SFT prereg (blob f30f6c96) before any training spend (SFT branch per REV 5.1)
- [x] **SFT-v2 executed**: hybrid corpus (1,917 datums / 37.5M tok; D10 checkpoints 1.00/
      1.00/1.00/0.96; two apparatus incidents recovered — pool wedge → r5teach1 burned →
      r5teach3 perfect 326/326); r5sft0 2-epoch train ($50.21, user-ratified 4→2);
      probe-selected ep2 (frozen rule); **r5gate0 PRIMARY PASS: pooled cov+pw2 0.017→0.800,
      Δ+0.783, p=7.1e-15, pairwise2 30/30; party 0.850 ✓; twins all bounds ✓; briefing
      0.700 SURFACED → investigated to ground truth (paired v1 20/20; epoch-3 recovery
      hypothesis = clean negative via r5sft1 $75.31 w/ save_state+preflight; re-attributed
      to FAMILY-BLOCKED batching, hypothesis for round-6 interleaved SFT-v3)**
- [x] RLVR branch: not selected (REV 5.1 branch rule); second freeze never opened;
      token_sidecar/rl_loop specs carry to round 6 (now with a continuation-capable seed)
- [x] Provenance chains complete: trained-v2 = r5sft0-ep2 REGISTERED (gate-certified);
      trained-v2b = r5sft1-ep3 REGISTERED (continuation-capable, probe-equivalent, not
      gate-certified); r4sft0-ep2 = briefing specialist. Round spend ≈ $222 of $250

### Round close
- [ ] Registry entries (r4sft0-ep2, trained-v2) live as standing baselines
- [ ] Results addenda in all REV docs; plan status → completed; memory update; PR

## Acceptance Criteria

**Integrity (non-negotiable):**
- [ ] Exactly ONE contract-hash movement (REV 5.0), both pin homes moved together with
      provenance paragraphs; content hash unmoved (or a declared named-user event, D5)
- [ ] Module-hash set growth exactly as enumerated in D5 (Phase B: ablation + registry;
      second freeze: token_sidecar + rl_loop), each declared; zero module-hashed edits
      during live runs
- [ ] Old-family grounding invariance regression green at the bump (D16)
- [ ] Gold only by trusted SQL; the family9 fix rule-based; bounded two-stage Clerk sweep
      (D7) green with the pinned escalation; exclusions by SQL predicate, never grader
      tolerance
- [ ] Gold-motion audit around the rebuild: snapshot → diff → declared (D9); data-state
      marker in every round-5 manifest
- [ ] Holdout untouched; train/eval salt unchanged; mixed pairs (twins included) excluded
      + tallied + audited (D13); trainee/training loop never sees gold/params
- [ ] Self-distilled rows: identical exporter gates + generating-policy provenance (D10)
- [ ] Spend gates in code per the sub-cap table; overage = named user decision

**Functional (the round gate):**
- [ ] Transfer probe answered under REV 5.1 prereg: a D1-table verdict (with cluster CI)
      per widened family, margin addendum mechanical + SHA-stamped
- [ ] ≥2 new families LIVE in the suite (recomputers + lift variants + calibration
      verdicts recorded) — suite gate, distinct from portfolio membership (D8); <2
      PORTFOLIO families fires the net-new-family contingency in parallel with Phase C
- [ ] Branch-selected training completes its REV 5.2 gate: PASS or clean
      pipeline-validated negative (defined in Statistical design)
- [ ] Payload formula satisfied with ≥10% headroom, measured pre-freeze (D6)
- [ ] Twin-inclusive gate arms with the D12-defined bounds (old: 10/10 fixed; new:
      trained ≥ base)
- [ ] Adapter registry live with tested uniqueness (D15)

**Quality gates:** full pytest suite green at every commit checkpoint; new machinery
tested hermetically (set-shape fixtures, pair-split properties, stream-shape contract,
sidecar write-ahead + completeness, registry constraints); runbooks committed per phase.

## Risks & Mitigations

| Risk | Mitigation |
|---|---|
| Post-bump recomputer defect | fixtures + invariance regression before the bump; defect after = named-user event (SF-A2) |
| Covoting difficulty doesn't carry 119→118 | treated as unproven; D1/D8 verdicts decide portfolio + gate role from measurement (SF-A6) |
| Compact payload over budget | formula + fallback ladder, measured before format freeze (D6) |
| Clerk verification finds systemic divergence | surface-and-stop; exclusion predicate for residual cases; escalation per D7 resolution |
| Probe inconclusive (floor/floor) | total D1 table: weak → portfolio, sonnet-taught — no undefined cell |
| Self-distill yield collapse | 50-eligible-episode checkpoint, 20% floor, per-family teacher fallback (D10) |
| No teacher demonstrates a family | D8 no-demonstrated-teacher → suite-only; contingency trigger counts portfolio families |
| RLVR collapse (ep4 precedent) | numeric abort thresholds + twin-inclusive periodic eval; abort → sealed REV 5.2-SFT (D11) |
| Checkpoint expiry | entry criterion + durable PEFT + reproduce-with-new-id fallback (D14) |
| Thin eval-side pair mass | counted Phase 0, recomputed post-rebuild; higher k, never salt changes (D13) |

## Review Revisions (Rev 2, 2026-07-07)

Three-reviewer panel (architecture / rigor / simplicity) on Rev 1. Convergent BLOCKER +
5 surviving majors; all resolved below. Panel explicitly verified: phase sequencing, the
unconditional bump boundary (against real hash surfaces), D2's merge, D9's audit, D16's
regression, the three-REV-doc structure, and the RLVR quarantine (no leakage into the
unconditional build set).

- **Amendment A (RATIFIED): the decision core is one total table.** Rev 1's D1/D3/D8
  contradicted on floor/floor (weak-and-in-portfolio vs too-hard-and-excluded) and left a
  verdict region unnamed. Architecture's decisive observation: base-floor exclusion would
  have excluded round 4's own families from round 4 (base 0.05 → trained 1.000). Rev 2:
  D1 verdict table is total ({too-easy, strong, weak}, "inconclusive" deleted); portfolio
  exit is TEACHER-keyed (D8 demonstrability checkpoint), never base-difficulty-keyed;
  gate arms use the round-4 primary/secondary pattern; D3 scoped to portfolio families;
  contingency trigger re-keyed to portfolio count, parallel to Phase C.
- **Amendment B (RATIFIED): census + freeze corrections.** ablation.py/gate_run.py were
  NOT module-hashed (Rev 1 census error) — ablation.py joins the set in Phase B with
  arm_registry.py (twin-draw logic gets provenance); the RLVR entry folds into rl_loop.py
  so tinker_runs.py is untouched in Phase C; rl_loop.py joins at the second freeze; on
  RLVR selection BOTH REV 5.2 preregs are written (RL + sealed SFT fallback) so the abort
  path lands on a prereg that predates the failure.
- **Amendment C (RATIFIED, as bounded + background-full): Clerk sweep scope.** Full-corpus
  = ~10k+ fragile re-fetches hidden from the $-spend table. Resolution: the bounded
  two-stage sweep (switch-window exhaustive + ~200-event stratified sample + pinned
  escalation) gates the round; the full-corpus sweep runs as a detached background
  product-track job (a data asset, not a round gate). Recorded in D7.
- **Mechanical fixes folded** (rigor M2-M8 + minors; architecture m1-m3; simplicity
  m1-m6): margin formula pinned (min(0.40, max(0.25, 2×SE_cluster)), Δ-margin only,
  mechanical, SHA-stamped); twin halt trigger = any substantive rollout on an
  is_refusal=True twin (answerable-empty exempt); grounded == 1.0 predicate stated;
  family9 split-aware generator added to the build inventory (Rev 1 gap — Phase A could
  not execute for family9); gate comparators pinned per branch (RLVR → r4sft0-ep2;
  SFT-v2 → base, adapter reported); twin non-regression bounds defined (old 10/10 fixed /
  new ≥ base); min_delta floor scoped (primary families, base arm, pooled per-rollout);
  keep-rate estimator pinned (50 eligible non-apparatus, <0.20, cost projection formula)
  as a runbook rule; "clean pipeline-validated negative" defined; numeric RLVR abort
  thresholds made an acceptance item; registry scoped to adapters + shared scaffold
  definition (2-asserting-1-unasserted stated precisely); data-state marker = one
  artifact + one stamp helper; pair counts recomputed post-rebuild; probe sizing growth
  vs scope explained as calibration-driven (D2); MCP mirror only-while-trivial;
  `_bind_split` citation re-anchored to ablation.py:65-76.

## Alternative Approaches Considered

- **Numeric thresholds pinned fully blind at plan time** — rejected: no base rates exist;
  a blind absolute can be nonsensical against the realized floor/ceiling. The pinned
  formula + mechanical addendum preserves prereg integrity without discretion (D1).
- **Conditional bump content (family9/pairwise recomputers only if needed)** — rejected:
  creates a bump↔calibration cycle and a guaranteed second grounding edit (D4).
- **Separate calibration and probe runs** — rejected: same paired design twice, double
  spend and a second freeze window (D2).
- **Base-difficulty-keyed portfolio exclusion ("too-hard")** — rejected at panel: it
  would have excluded round 4's own families from round 4; replaced by teacher-keyed
  demonstrability (Amendment A).
- **Extended-context trainee instead of payload redesign** — deferred: changes the trainee
  and the cost model; the compact tool also serves product and larger-window models.
- **Pooled (not per-family) transfer verdict** — rejected: covoting and pairwise may
  split; the per-family verdict feeds the per-family teacher assignment (scope decision 3).

## Sources & References

- **Origin scope:** docs/scopes/2026-07-07-round5-transfer-widening-scope.md (four locked
  decisions carried: probe-decides-branch; pinned-three widening + contingency; hybrid
  corpus; report-after)
- Round-4 plan (+ Phase-5 RLVR carry-forward specs): docs/plans/2026-07-05-feat-lab-round4-rlvr-sft-pipeline-plan.md
- REV discipline template: docs/plans/2026-07-05-rev4.9-round4-contract-bump.md; gate
  prereg model: docs/plans/2026-07-06-rev4.10-round4-sft-gate-prereg.md
- Calibration/variance basis: lab/runs/round4_calibration.json,
  lab/runs/round4_context_budget.json, lab/runs/sft_r4sft0.json
- Key code anchors: lab/grounding.py:104,334-355 (_OURS_TOOL_PARSERS/_RECOMPUTERS/
  ground_answer), lab/ablation.py:65-76 (_bind_split), lab/templates.py:1135-1278
  (covoting; congress pin :1152), src/api/chat.py:538-591 (columnar encoder),
  lab/experiments/train_split.py:44 (pair_train_tag),
  lab/experiments/lift_instances.py:398 (pairwise generator, no train_split),
  lab/experiments/sft_corpus.py:197-208,333 (unasserted scaffold copy; mixed_pair),
  lab/manifest.py:36-46 (_MODULE_HASH_FILES), lab/openmodel_driver.py (driver),
  src/ingestion/congress_legislators.py:51-90 (spans)
- family9 bug record: docs/condorcet/2026-06-28-person-party-spans-gold-integrity.md
- Related PRs: #54–#57 (rounds 2R–4)
