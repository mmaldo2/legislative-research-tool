---
title: "feat(lab): Round 4 — SFT-gated RLVR pipeline (train an open model inside the evolved harness)"
type: feat
status: completed
date: 2026-07-05
origin: docs/scopes/2026-07-05-round4-rlvr-sft-pipeline-scope.md
---

# feat(lab): Round 4 — SFT-gated RLVR pipeline

> **Rev 2 (2026-07-05):** revised after the 3-reviewer panel (Python / simplicity / architecture).
> All material findings accepted and folded in; see §Review Revisions.
> **Rev 3 (2026-07-05): both scope amendments RATIFIED by the user.** (A) REV 4.9 = the
> `training_reward` predicate only — the record-level channel bundle is deferred (trace.py is
> unhashed, so those channels are additive/backfillable anytime with zero contract event).
> (B, as revised in-conversation) calibration primary pass = two Qwen candidates under
> scaffold-psgc-v1 only, with an ORDERED, trigger-pinned fallback queue — **Nemotron-3
> 30B-class first** (user-suggested; covers the uncovered "both Qwens too weak" failure
> direction; cookbook `nemotron3` renderer exists; Tinker discount promo — identity/pricing
> verified at 1a), gpt-oss-20b second — plus one BASELINE-config probe on the picked trainee.

## Overview

Round 4 proves the last unproven link in the program's thesis ladder: that the lab's environment +
gold-free reward channel can *create* capability, not just scaffold it. We build an **open-model
driver** (a new solver that runs a client-side tool loop against the existing tool surface via the
Tinker sampling API), **calibrate** candidate trainees under the promoted harness, generate a
**curated SFT corpus** from a sonnet teacher, run **one LoRA SFT pass** on Tinker, and gate the
round on a pre-registered before/after paired comparison on held-out dev-eval members. An online
**RLVR phase is contingent** on the SFT gate passing with clean guardrails and budget headroom.

**This is a pipeline-validation round, not a production-training round** (scope §Problem). The
gate is "the flywheel demonstrably turns and lifts"; "trained ≥ haiku+harness 0.80 all-pass" is
the headline *target*, reported wherever it lands.

Four user-locked decisions (scope, 2026-07-05): staged SFT gate with RLVR contingent; Tinker API
interface + managed executor + native token-preserving driver (Harbor rejected; SkyRL escape
hatch verified — LoRA weights are downloadable/PEFT-exportable); calibration-decides portfolio;
grounded-gated reward as the single REV 4.9 contract bump. **Trainee model pick deferred to this
plan's calibration phase** (user directive).

## Problem Statement

Rounds 2R–3 validated the reward channel (grounded⇔correct non-overlapping, 36 captures) and
evolved the harness (scaffold-psgc-v1: haiku 0.35→0.80 all-pass; sonnet 0.97 pooled). The trace
corpus and reward channel remain *claimed* training assets until a model nobody tuned for us,
trained inside our harness against our reward, measurably climbs. Everything the lab drives today
is Claude; nothing can currently roll out a non-Claude policy or compute a training-facing reward.

## Proposed Solution

Five phases, strictly ordered by the dependency analysis (spec-flow findings 1, 2, 4, 5, 7):

```
P1 Foundations: Tinker verify → train/eval salt commit → REV 4.9 bump → driver + acceptance gates
P2 Calibration (dev-train only): trainee pick, portfolio, min_delta, failure-mode rates
P3 SFT corpus: fresh teacher generation (dev-train) → curation → render → integrity gates
P4 SFT gate: REV 4.10 prereg → before-arm → LoRA SFT → after-arm → paired analysis
P5 (contingent) RLVR: token sidecar → REV 4.11 prereg → online GRPO-family loop → same eval
P6 Close-out: adapter export + provenance, docs, memory
```

### Key design decisions (resolving the scope's open questions; panel-revised)

1. **Reward predicate (REV 4.9 content, panel-corrected factoring):** `lab/scoring.py` gains the
   pure pinned core with ZERO new imports — `training_reward(answer_correct: float | None,
   grounded: float | None) -> int`, returning 1 iff `answer_correct == 1.0 and grounded == 1.0`,
   `None → 0` for both (an unreconcilable episode is never rewarded; strict `== 1.0` per the 2R
   non-overlap — partial-reconciliation gating is cheap and closes partial-launder channels).
   That function's bytes are THE contract movement. The **row adapter** lives training-side
   (`sft_corpus.py`): `training_reward_for_row(row)` composes population eligibility
   (`graded_correct(row) is None` → episode EXCLUDED — apparatus rows are discarded from corpus
   and RL batches, never reward-0; pinned in REV 4.9 because excluded-vs-zero differ under
   `remove_constant_reward_groups`) with the pure core. A property test pins the tie:
   `training_reward_for_row(row) == 1 ⟺ (graded_correct(row) is True ∧ grounded == 1.0)` over a
   synthetic population including infra, mechanism-crash, salvaged, and NO_ANSWER rows.
   `score_verdict`/`passed`/`_SCORED_SUBSCORES` BYTE-UNCHANGED.
   *(Panel blocker resolved: the original "predicate reads graded_correct in scoring.py" was a
   circular import — lift_analysis → harness → trace → scoring — or, via lazy import, contract
   laundering: hashed semantics delegating to an unhashed module.)*
2. **⚠ NO TraceRecord v3 this round** (amends the scope's REV 4.9 bundle; needs ratification).
   Plan-phase discovery: `trace.py` is in neither frozen hash, so record-level
   `criteria_*`/`harness_hash` channels are additive ANYTIME with zero contract event — the
   scope bundled them into REV 4.9 on a false economy. No round-4 consumer exists (shaped reward
   rejected; curation filter is binary; `harness_config_hash` is one `.get()` away in `policy`).
   Cutting them also dissolves two panel majors (the criteria computation had no cycle-free home
   without widening the bump; three extra version pins would move). Schema stays v2. The
   channels are added additively the day a consumer exists (e.g., ToolRL-style fine-grained
   fallback in RL — a REV 4.11 amendment path, user-gated).
3. **Token persistence is a Phase-5 component** (panel simplicity finding, consumer-traced):
   SFT masks come from the renderer at corpus-render time (`build_supervised_example` weights);
   calibration/eval rollouts never feed training. The only consumers of *persisted* token
   streams are the RL loop and the laundering audit — both Phase 5. So: the driver handles
   tokens internally from day one (it samples with token ids), and Phase 1e keeps a
   **token-fidelity assertion** — per-turn stored `{sampled, env}` ids concatenate to
   **identity with the `ModelInput` actually passed to `sample_async`** (asserted at send time
   on a sampled subset; NOT re-tokenization of decoded text, which is unstable at merge
   boundaries) — but `token_sidecar.py` (persistence, write-ahead ordering, orphan tolerance,
   completeness audit, `sidecar_schema_version` + tokenizer/renderer header) is built as
   **Phase 5's first task**, where its consumers live. Its pinned design spec (from the panel):
   sidecar row flushed BEFORE the trace row (write-ahead — crash yields only ignorable sidecar
   orphans, never a trace row missing its sidecar; "atomic pair writes" don't exist on
   Windows); rows keyed `(run_id, instance_id, rep)`; `token_sidecar.py` is the single writer
   of sidecar rows as `write_trace` is of trace rows; reader tolerates a torn trailing line.
4. **Covoting is OUT of the round-4 portfolio** (spec-flow BLOCKER 1): no split-aware lift
   variant, no grounding recomputer; adding one is contract movement that would break the
   one-bump rule mid-round. Candidate portfolio = the three recomputer-covered lift families:
   `lift.member_briefing5_118house`, `lift.member_summary_118house`, `lift.pairwise_118house`.
   Covoting's recomputer + lift variant is a named Round-5 widening item.
5. **Trainee menu (Amendment B as revised, RATIFIED):** primary pass = `Qwen/Qwen3-8B`
   (center: $0.13/$0.40/$0.40 per Mtok, 32K ctx, deprecation risk — last classic-Qwen3
   survivor) and `Qwen/Qwen3.5-4B` (64K ctx, $0.22/$0.67/$0.67), **scaffold-psgc-v1 cells
   only**. Rationale: the gate compares SFT'd-vs-base both under scaffold-psgc-v1; min_delta
   comes from scaffold-config flip rates; BASELINE cells gate nothing. **Ordered fallback
   queue, trigger pinned now:** if BOTH Qwens calibrate out-of-band on the weak side (baseline
   all-pass < ~5% with too few flips to size min_delta) or are eliminated by the
   context-budget check → (1) **Nemotron-3 30B-class** (a genuinely different capability tier
   covering the uncovered failure direction; cookbook `nemotron3` renderer exists first-class;
   Tinker discount promo — exact identity/size/pricing verified against the 1a menu snapshot;
   headline-dilution at 30B noted and accepted for the contingency), (2) `openai/gpt-oss-20b`
   (cheapest, but a harmony-format second renderer family). Fallback = one extra calibration
   pass paid only in the world where it's needed. ONE small BASELINE-config probe runs on the
   **picked** trainee post-pick — the descriptive "does the scaffold help an untrained open
   model" point AND the base-under-BASELINE comparator the Phase-4 scaffold-dependence cell
   needs. Renderer selected via `model_info.get_recommended_renderer_name()`, never hardcoded.
6. **Think-block policy: disable-thinking** (`Qwen3DisableThinkingRenderer`-class, empty think
   blocks), held byte-identical across SFT rendering, RL rollouts, and eval (Qwen3 SFT without
   think content permanently suppresses thinking — that is the *intended* configuration, chosen
   explicitly). Teacher prose renders as plain assistant text, never mapped into `<think>`.
   Corpus-level assertion enforces the policy.
7. **Matched-pair invariant, precisely, and now verifiable across time:** trainee's
   training-time rendered context == eval-time rendered context, byte-identical (same scaffold
   text, system prompt, tool schemas, renderer, think policy). Panel-added enforcement for the
   third-party layer: `tinker`/`tinker-cookbook` versions, renderer name, tokenizer id/revision,
   and think-policy flag are stamped into the corpus manifest AND every driver run's manifest
   params; a **renderer golden test** (pinned tiny message sequence → pinned token ids,
   committed with the corpus — the `TestGoldenValues` design) fails loudly on cookbook/tokenizer
   drift; `corpus_hash` is computed over the **rendered token-level Datums** (not the
   message-level export), so the hash transitively witnesses the renderer that produced it.
8. **Episode-outcome totality** (spec-flow 10/11/12 + panel): every driver episode maps to
   exactly one of {**`success`** (accepted submit — the literal several consumers key on:
   `_rep_success`, completion guardrails, `_classify_row`), salvaged exhaustion (keeps its
   error subtype, round-3 SDK semantics), `error_malformed_exhaustion`, `error_no_submit`,
   `error_context_overflow`, crashed-discarded (infra)}. The three new subtypes are
   answerable-wrong: outside `_INFRA_SUBTYPES`, in denominators, graded False, corpus/RL reward
   population per decision 1. Malformed tool call → structured parse-error `<tool_response>` +
   retry (parse-then-repair; counts against turn budget; terminal after 3 consecutive). Context
   overflow → terminal failure, never silent truncation. A hermetic state-table test pins the
   full mapping (the round-3 `test_harness_frame` idiom).
9. **SFT corpus is a first-class pinned artifact:** manifest with source run_ids, filter
   predicate + contract hash, per-family counts, exclusion tallies (mixed-pair / ungrounded /
   wrong / overflow / apparatus), split-audit result, renderer/tokenizer/version stamps
   (decision 7), `module_hashes()` snapshot, and the Datum-level corpus hash. Corpus hash +
   adapter id extend checkpoint provenance. Contamination remedy mirrors
   `lab/runs/contaminated_pre45ms/`: quarantine corpus, retire checkpoints by provenance.
10. **Banked ~600 trajectories are curation statistics / difficulty priors ONLY:** trajectory
    events carry no assistant text (trace.py:130) — not SFT-renderable. All corpus content is
    freshly generated through the full-fidelity recorder. No translation attempt.
11. **Gold-freedom is enforced structurally, scanned secondarily** (panel-corrected — the
    original "corpus gold scan zero-hit" was undecidable: low-entropy gold ints; params
    legitimately present post-retrieval; and a curated corpus of correct rows contains gold BY
    CONSTRUCTION in the final submit args). Following the `_build_sandbox_inputs` precedent
    (gold-free by construction, asserted on inputs):
    - **Structural (primary):** the driver's context-assembly function takes ONLY
      `(prompt, scaffold_text, tool_schemas, tool_results, feedback_strings)` — a signature
      that cannot receive `inst.gold`/`inst.params`; hermetic sentinel-gold test asserts the
      assembler is never handed it. The corpus exporter is split: "select row ids by reward"
      (reads verdict/grounded only) vs "export messages" (reads the message-stream channel
      only), with a test asserting the export path never touches `row["gold"]`/`row["params"]`.
    - **Scoped scan (secondary):** value scan over **input-sourced segments only** (system
      prompt, user turn, scaffold/feedback text — never assistant tokens or tool results), for
      high-entropy values only (serialized gold dict/JSON; person_ids before the first tool
      result containing them). Scope pinned in REV 4.9 so the gate is decidable and cannot be
      renegotiated under schedule pressure.
    - Reward/rollout process wall: reward computed post-episode from the persisted row, never
      inside the rollout loop; in Phase 5 this is a TESTED choke point (the RL reward entry
      takes a persisted-row dict; a hermetic test feeds an in-memory episode object and asserts
      it cannot be rewarded).
12. **Spend control = per-run `--max-spend` + pre-launch training-cost gates** (panel-simplified
    and ownership-corrected): the driver meters SAMPLING spend (token counts × the pinned price
    table) against a per-run `--max-spend` argument and halts; `tinker_runs.py` owns the
    TRAINING-side control — a pre-launch projected-cost gate (tokens × epochs × train price
    must fit the passed cap) plus a running training-token meter, because SFT/RL forward-backward
    spend never flows through the driver. Sub-caps (P2 ~$30 / P4 ~$60 / P5 ~$150; hard cap $250)
    live in the REV docs and are what the operator passes. `_PRICES` gains trainee entries keyed
    by the bare `policy["model"]` id; `PRICE_TABLE_VERSION` gets a dated bump. No phase-aware
    plumbing.

## Technical Approach

### Architecture: what is new, what is reused, what is walled

**New (all solver/analysis-side; the only contract movement is the declared scoring.py edit):**
- `lab/openmodel_driver.py` — `OpenModelSolver`: duck-typed solver exposing the FULL pinned
  surface `name`, `kind="agent"`, `policy`, `solve`, `trace_extras`, **`history`** (same key
  contract as AgentSolver: instance_id / is_refusal / retrieved / errored / result_subtype —
  ablation.py:188 reads it; panel catch), `close`. Client-side loop: renderer builds prompt
  (system prompt + scaffold text via `render_scaffolds` + hermes tool schemas from the existing
  Anthropic-format dicts in `RESEARCH_TOOLS`/`submit_tool_for`) → `sample_async` → 
  `parse_response` → dispatch through the SDK-free seams: `lab_execute_tool` (per-call DB
  sessions), `_exec_sandboxed_python`, `intercept_submit` (pure) with the same budget-aware +
  salvage semantics as `_sdk_submit` (`_salvage_answer` reused). Sequential episodes; one
  `asyncio.Runner` per solver lifetime; `strip_thinking_from_history=False` (sequence
  extension). **Import boundary (panel):** `tinker`/`tinker-cookbook` imports are
  FUNCTION-LOCAL only (the `claude_agent_sdk` precedent in `_asolve_sdk`); all pure logic
  (episode-outcome classifier, spend meter, malformed-call parser) is module-level and
  SDK-free; deps isolated in `lab/experiments/requirements-tinker.txt` (never project deps);
  one hermetic test imports the driver + tinker_runs under a blocked `sys.modules["tinker"]`
  to make the boundary a regression-tested contract.
- `lab/experiments/train_split.py` — second member-keyed salt within dev
  (`member_split_bucket` pattern): dev members → train (75%) / eval (25%). **Orthogonal
  channel** (panel catch — the sketched 3-way extension would have silently no-op'd the
  existing audit or hard-errored on every row): `params["split"]` stays `"dev"`, manifest
  `split_resolved` stays `"dev"`; the sub-split is `params["train_split"] ∈
  {"train","eval","mixed"}` + manifest `train_split_resolved`; **mixed-pair rule**: pairwise
  instances corpus-eligible iff both members train, gate-eligible iff both eval, mixed excluded
  and tallied. `audit_split` extended to re-derive BOTH salts and **fail closed** on any
  unrecognized non-None declaration (replacing today's silent skip). Declared small touches:
  `_split_universe`/`_bind_split` learn the dev-train/dev-eval universe filter.
- `lab/experiments/sft_corpus.py` — teacher-run curation (`training_reward_for_row` adapter,
  decision 1), split exporter (decision 11), renderer-based corpus build, corpus manifest +
  integrity gates.
- `lab/experiments/tinker_runs.py` — SFT config + (contingent) RL loop from tinker-cookbook
  primitives (`Datum` cross-entropy with renderer masks; RL: group-centered advantages,
  `importance_sampling` default / `cispo` pre-registered off-policy fallback,
  `remove_constant_reward_groups=True`, KL 0.05, group_size 8); pre-launch cost gate
  (decision 12). Function-local tinker imports.
- Full-fidelity teacher recorder: additive message-stream channel on the agent-sdk path
  (assistant text + tool calls + results in order) — banked trajectories lack assistant text.
- *(Phase 5 only)* `lab/token_sidecar.py` per decision 3's pinned spec.

**Reused unchanged:** graders/grading path (driver answers flow through `_map_submit_args` →
`SUBMIT_SCHEMAS` → `coerce` → grade — zero contract movement), grounding recomputers, ablation
resume pattern, `graded_correct` + `build_2x2` + `mcnemar_exact`,
`round3_calibration.power_table` (re-run on trainee flip data), REV/envelope doc patterns.

**Touched (each a declared change):**
- `lab/scoring.py`: `training_reward` pure core — THE bump (REV 4.9).
- `lab/experiments/lift_analysis.py`: `_cell_key` gains `policy.get("adapter_id")` as a 5th
  component (None on every existing row — the round-3 `harness_config_hash` precedent; panel
  BLOCKER: without it the before/after arms share all four key components and
  `pair_by_instance` silently pools them into garbage). Adapter comparisons call `build_2x2` on
  the two cells directly (the round-3 loop-harness pattern); `_comparisons` guarded for the
  5-tuple. `_PRICES` + trainee entries.
- `lab/ablation.py`: `_run_cell` solver-factory = a simple `if` on a **registry key** (panel:
  keep it a branch, not a registry class). Cell tags use short sanitized keys — trainee ids
  contain `/`/`.` and `_` corrupts the resume-prefix matching — construction-enforced regex
  `[a-z0-9.-]+` (no `_`), mirroring `_CONFIG_ID_RE`; adapter tag included so before/after arms
  never cross-skip on resume.
- `lab/manifest.py`: `_MODULE_HASH_FILES` grows ONCE in Phase 1 by
  {openmodel_driver.py, experiments/train_split.py, experiments/sft_corpus.py,
  experiments/tinker_runs.py} (panel: the training-code bytes that determine what the adapter
  IS must be in the provenance chain; REV SHAs cover declared hyperparameters, not
  implementations). Documented side effect: older manifests become non-resumable — restated
  here deliberately. A second declared growth (token_sidecar.py) happens at Phase-5 entry iff
  triggered. `module_hashes()` is stamped into the corpus manifest and adapter provenance.
- `lab/harness.py`, `lab/trace.py`, `lab/graders.py`, `lab/grounding.py`: **untouched** (v3 cut).

**Walled (unchanged, enforced by existing pins + tests):** graders.py / grounding.py / gold SQL /
templates / dev-holdout salt / holdout; the trainee never sees `inst.gold`/`inst.params`
(structural, decision 11). `loop_guard.walled_files()` auto-pins the new modules.

### Implementation Phases

#### Phase 1 — Foundations (gate: driver acceptance battery green; zero paid spend beyond smoke)

- [x] **1a. Tinker verification (no-spend):** account + key; live models.json snapshot →
      `lab/runs/round4_tinker_menu.json` (menu, prices, deprecation windows, renderer names via
      `get_recommended_renderer_name`); confirm checkpoint download / PEFT export on the account
      tier. ($150 credit NOT assumed.)
- [x] **1b. Train/eval salt commit — FIRST artifact:** fresh salt in `train_split.py` + salt
      addendum doc (round-2R pattern); orthogonal `train_split` channel + mixed-pair rule +
      fail-closed `audit_split` extension + tests. Pathology rule: re-salt iff either side of
      any portfolio family < 25 members (documented deviation).
- [x] **1c. REV 4.9 bump — ONE commit:** *(executed 2026-07-05: prereg 9ad6df3 → bump 92bdc0c; contract 094ee8c4→097f30f3, content unmoved; 437 tests)* `training_reward` pure core in scoring.py (decision 1
      semantics + the apparatus excluded-not-zero pin + the scoped-scan definition from
      decision 11); golden pins moved once with provenance (test_hashes.py + loop_guard
      CONTRACT_HASH_PIN together; declared-changes set is exactly these); REV 4.9 doc committed
      BEFORE the bump commit, bump SHA recorded in it. Row adapter + property tie-test land
      with sft_corpus (not contract-side).
- [x] **1d. Driver build** (`openmodel_driver.py`): loop, full duck-type surface incl.
      `history`, episode-outcome totality incl. `result_subtype="success"` on accepted submits,
      interceptor + scaffold wiring, salvage, `--max-spend` sampling meter, 429 backoff +
      rep-file resumability, structural context-assembly signature (decision 11), import
      boundary rules. *(executed 2026-07-05 @ 91ce669: + adapter_id 5th _cell_key component,
      _OPENMODEL_IDS factory branch, adapter-tagged cells, _PRICES/PRICE_TABLE_VERSION,
      _MODULE_HASH_FILES one-time growth, sft_corpus row adapter + tie-test, tinker_runs cost
      gate, requirements-tinker.txt; 462 tests)*
- [x] **1e. Driver acceptance battery (named gate artifacts, before any paid training call):**
      - Grounding-coverage gate: recomputer over ≥ 40 driver-produced trajectories (smoke, tiny
        spend), eligible-row coverage == 100% (spec-flow BLOCKER 8).
      - Structural gold-freedom: sentinel-gold hermetic test on the context assembler;
        interceptor-rejection gold-freedom upgraded from comment to test.
      - Token-fidelity assertion: per-turn ids concatenate to identity with the sent
        `ModelInput`, sampled subset (decision 3's definition).
      - Context-budget check: rendered portfolio episode lengths under each candidate's
        tokenizer vs its limit; overflow-rate projection; a candidate whose portfolio can't
        fit is eliminated here.
      - Renderer golden test committed (decision 7).
      - Hermetic: episode-outcome state table, malformed-call policy, spend-meter halt,
        blocked-`tinker`-import test, split audit fail-closed cases, cell-tag charset. Full
        suite green; ruff clean on touched files.

#### Phase 1 Results (2026-07-05) — GATE PASSED

Branch feat/lab-round4 through `1a8129b`; 466 tests; contract moved exactly once
(REV 4.9: 094ee8c4→097f30f3, prereg 9ad6df3, bump 92bdc0c); holdout untouched.

- **Context-budget gate (round4_context_budget.json): Qwen3-8B ELIMINATED** (member_summary's
  single tool result = 36.4k tokens > its whole 32K window; briefing5 leaves 2.5k working
  headroom). **Qwen3.5-4B survives (64K)** → candidate portfolio = {briefing5, member_summary}.
  **Pairwise context-excluded** for round 4 on all 64K candidates (2×36.4k = 72.8k). Fallback
  trigger NOT fired (one primary survives).
- **Live probe/smoke found and fixed three real driver defects** (each now hermetically
  pinned): int-for-string tool args → schema coercion pre-dispatch; missing stop sequences →
  runaway generation to max_tokens; cumulative-vs-per-episode extras accounting (caught BY the
  token-fidelity check — its designed purpose). Post-fix re-verify: fidelity 1.0.
- **Grounding-coverage gate: 5/5 eligible rows (100%)** on driver-produced trajectories under
  scaffold-psgc-v1 (config reconstructed from banked policy, hash-asserted 1270f449).
  Small-denominator caveat: only 5 substantive answers in 46 rollouts; coverage re-verifies
  automatically on every calibration load (audit_split + grounding run in load_run).
- **Episode-outcome totality exercised live**: success 26, malformed_exhaustion 17,
  max_turns 2, context_overflow 1 (handled terminally, never truncated); spend caps enforced
  per-solver; total smoke spend ≈ $4.8 (vs the report's $24 sum-of-cumulatives artifact,
  corrected by the accounting fix).
- **Dominant 4B behavior signal (capability, not apparatus): heavy OVER-REFUSAL on answerable
  items** (~16/21 first-smoke successes were refusals; repeated in re-verify) + meandering
  prose before submitting. Both are exactly what calibration quantifies and the sonnet SFT
  corpus targets.
- Tinker menu snapshot @ 14e5fa2 (Nemotron-3-Nano-30B-A3B = 3B-active/64K/discounted —
  strong fallback); billing live; deps isolated (tinker 0.22.7 / cookbook 0.4.3); renderer
  golden pins committed.

#### Phase 2 — Calibration (dev-train only; sub-cap ~$30)

- [x] Calibration runs (as-executed: 1 context-surviving trainee × scaffold-psgc-v1 × the 2
      context-feasible families, n=20, k=3, dev-train, T=0.7/top_p=0.95, via run_matrix —
      r4cal1 after the r4cal0 resume-prefix collision fix @ 6d7312d). Fallback not triggered.
- [x] Outputs committed (`lab/runs/round4_calibration.json`): briefing5 IN-BAND (majority
      0.05 / rollout 0.10 / flip 0.333); member_summary AT FLOOR (0.017); floor rule FIRED →
      min_delta = +0.15 absolute; coverage 12/12.
- [x] BASELINE probe (r4base0): scaffold on untrained 4B = HALLUCINATION SUPPRESSION
      (30% → ~8% at similar accuracy) — the verify-retry gate catches confident-wrong submits
      the model cannot yet convert to corrections (the SFT-target behavior).
- [x] Stop rules: the <2-in-band condition FIRED (member_summary at floor) and was
      stop-and-surfaced per the rule; user chose: both families in corpus, gate on briefing5
      only, no new-family build.
- [x] Gate: USER RATIFIED 2026-07-05 — trainee Qwen3.5-4B; corpus = both families, gate
      PRIMARY = briefing5 Δall-pass (majority k=3) ≥ +0.15 absolute, member_summary secondary;
      these freeze into REV 4.10.

#### Phase 3 — SFT corpus (teacher = sonnet_ours(scaffold-psgc-v1) on dev-train; subscription cost only)

- [ ] Wall-clock estimate from calibration/round-3 latencies BEFORE committing volume; target
      600–1,000 verified trajectories across the portfolio (evidence band 500–2K), in
      resumable overnight sessions (round-3 envelope mechanics + one session-terms addendum
      paragraph on the round-3 envelope doc — no envelope-v2 ceremony; ingestion freeze
      scheduled and journaled; fresh run_id on crash).
- [ ] Full-fidelity recorder captures assistant text turns; curation =
      `training_reward_for_row == 1`; **retain in-trajectory reject→retry→correct events** (the
      student must see the gate fire); mask = ALL_ASSISTANT_MESSAGES.
- [ ] Render via pinned renderer + think policy; corpus manifest per decision 9; integrity
      gates: structural exporter split + scoped scan, think-policy assertion, both-salt audit,
      mixed-pair tally, renderer golden test green, Datum-level corpus hash pinned.
- [ ] Gate: corpus manifest committed; all gates green.

#### Phase 4 — SFT gate (THE round's committed experiment; sub-cap ~$60 incl. eval arms)

- [ ] **REV 4.10 prereg committed BEFORE the before-arm**, contents: trainee + base snapshot id;
      portfolio; instance-set hash (dev-eval, both arms identical); k and aggregation =
      **McNemar on per-instance majority over k=3 reps** (avg@k, pass@k descriptive); decoding
      params; min_delta + discordant floor; guardrail bands (malformed / refusal / no-submit
      rates within ±0.10 of before-arm, ON-PORTFOLIO — off-portfolio family demoted to
      optional-descriptive) as the RLVR trigger condition; disposition rules; sub-caps;
      session terms.
- [ ] Before-arm: base trainee under scaffold-psgc-v1 on the pinned dev-eval instance set
      (explicit run — calibration rows are dev-train and cannot serve).
- [ ] SFT run: LoRA all-layer (rank 32, 10× LR rule), 3–10 epochs, small dev-train probe set
      for checkpoint selection; `tinker_runs` pre-launch cost gate.
- [ ] After-arm: identical everything except the adapter; `policy["adapter_id"]` set (cell-key
      5th component keeps arms separate; cell tag keeps resume safe).
- [ ] Analysis: `build_2x2` on the two adapter cells directly + `mcnemar_exact`; results
      addendum appended to REV 4.10; **gate verdict**: Δall-pass ≥ min_delta, p < 0.05
      one-sided, discordant ≥ floor, guardrails in band.
- [ ] Contingent on gate-pass + headroom (zero cost on a negative round): the descriptive
      scaffold-dependence cell (SFT'd under BASELINE vs the Phase-2 base-BASELINE probe).
- [ ] Gate: pass → RLVR trigger decision (user); fail → round closes with the
      pipeline-validated negative result + diagnosis (still a completed round per scope).

#### Phase 4 Results (2026-07-07) — GATE PASSED, ~6x over the bar (REV 4.10 §8)

Corpus 693 rows (yield 100%, both scans ZERO-HIT); SFT $31.70 (user-raised cap, documented);
checkpoint arc 92%→100%→42%→0% (ep2 selected by the frozen rule; ep4 = refusal collapse).
**briefing5 dev-EVAL majority 0.050→1.000 (Δ+0.950, p=3.6e-12, discordant 38/40); ms secondary
0.000→1.000 (no-scaffold family); guardrails all improved (twins 8/10→10/10 via documented
supplement); grounding coverage 100% (236/236 gate answers); HEADLINE: trained 4B (1.000)
EXCEEDS haiku+harness (0.80).** Round spend ≈$85/$250. Live findings fixed along the way:
teacher paste-mode steering, stamp-hash mid-run edit kill (fresh-run_id remedy), resume-prefix
template collision, scan-scope twin refinement — each documented + tested.

#### Phase 5 — RLVR (CONTINGENT: SFT gate pass + guardrails + budget headroom + user go; sub-cap ~$150)

**DECLINED BY USER 2026-07-07 (analyst rec accepted): post-SFT the policy is at 1.000 majority
on both portfolio families — no gradient for online RL to climb. RLVR moves to round 5's
widened suite, where the trained model has real headroom. The token sidecar + REV 4.11 specs
in this plan carry forward as round-5 inputs.**

- [ ] *(carried to round 5)* **Task 1: `token_sidecar.py`** per decision 3's pinned spec (write-ahead ordering,
      single-writer, orphan tolerance, schema header) + the second declared
      `_MODULE_HASH_FILES` growth.
- [ ] **REV 4.11 prereg**: loss (`importance_sampling`; `cispo` pre-registered off-policy
      fallback), group_size 8, KL 0.05, `remove_constant_reward_groups=True`,
      no-positive-resampling, reward = decision-1 adapter over persisted rows (the process
      wall becomes a TESTED choke point: hermetic test that an in-memory episode cannot be
      rewarded); **abort criteria pinned**: max consecutive zero-signal batches, malformed-rate
      ceiling, KL ceiling, checkpoint cadence, best-checkpoint-kept; entropy +
      distinct-tool-sequence monitoring.
- [ ] **Laundering audit pre-registered**: sample size, indicators (retrieval-after-draft
      ordering in the token stream — observable via the sidecar; query-scope distribution vs
      teacher), disqualification rule.
- [ ] Same eval protocol as Phase 4 on the same pinned instance set; results addendum.

#### Phase 6 — Close-out

- [ ] Adapter downloaded, hashed, provenance-recorded: base snapshot id + config hash +
      `module_hashes()` (incl. driver/train_split/sft_corpus/tinker_runs) + corpus hash
      (Datum-level) + renderer/tokenizer/version stamps + REV SHAs — before round close.
- [ ] lab/README.md (driver, reward predicate, corpus/checkpoint provenance); memory; metered
      spend-vs-cap table; retro.

## Alternative Approaches Considered

- **Harbor for the env layer** — rejected at scope time (wrong layer; walls/attribution are
  ours); its token-bookkeeping requirement adopted as the decision-3 spec.
- **Self-hosted training (verl/TRL/SkyRL)** — rejected this round: slow env stepping ×
  wall-clock GPU billing is the wrong cost shape; SkyRL implements the Tinker API (escape hatch
  verified: PEFT export).
- **RL-from-base without SFT** — rejected: applies when format is in-distribution; a 4–8B model
  on our scaffold + tool surface + grounding discipline is not (BFCL-class ≈ 40–47%);
  cold-start SFT is the standard recipe for narrow custom harnesses.
- **Translating banked trajectories** — rejected: no assistant text; regenerate natively.
- **Shaped/partial-credit reward** — rejected at scope (hacking surface); ToolRL fine-grained
  signals = pre-registered RL fallback only, user-gated, and the record channels it would need
  are additive without contract movement (decision 2).
- **TraceRecord v3 this round** — cut by the panel (decision 2 ⚠).

## System-Wide Impact

- **Interaction graph:** driver episode → renderer → Tinker `sample` → tool dispatch →
  `lab_execute_tool` (own DB session per call) / `_exec_sandboxed_python` (Docker,
  network-none) / `intercept_submit` (pure) → grade → `solve_grade_write` (unchanged) → trace
  row. Reward reads persisted rows only. Claude arms unaffected (driver never touches
  Anthropic env vars; the `_asolve_sdk` pop/restore convention is untouched).
- **Error propagation:** Tinker 429/timeout → typed retry with backoff; repeated failure →
  episode discarded as infra (fresh-run_id semantics unchanged); malformed/no-submit/overflow →
  answerable-wrong subtypes; mid-RL collapse → pinned abort criteria + cost-gate halt.
- **State lifecycle:** trace rows (append-only, single writer) → corpus manifest (pinned
  artifact) → checkpoints (provenance-chained) → (P5) sidecars (write-ahead, single writer,
  orphan-tolerant). Contamination → quarantine + provenance retirement.
- **API surface parity:** `OpenModelSolver` mirrors `AgentSolver`'s full duck-typed surface
  including `history`; `_run_cell` branch is the single orchestration touchpoint; analysis
  keys off `policy` (+ `adapter_id` in `_cell_key`).
- **Integration test scenarios:** (1) driver smoke through real DB + Docker + interceptor with
  grounding coverage asserted; (2) rejection→retry episode end-to-end; (3) resume mid-cell with
  adapter-tagged cells (before/after arms never cross-skip); (4) corpus export on a run
  containing a wrong-but-grounded row and an apparatus row (both excluded, tallied); (5) the
  blocked-`tinker`-import hermetic collection test.

## Acceptance Criteria

### Functional
- [ ] Driver rolls out all three portfolio families end-to-end under scaffold-psgc-v1 with
      episode-outcome totality.
- [ ] Calibration report + ratified trainee/portfolio/min_delta.
- [ ] Corpus ≥ 600 verified trajectories with committed manifest.
- [ ] SFT before/after paired result on dev-eval, REV 4.10-registered, verdict rendered.
- [ ] (Contingent) RLVR result under REV 4.11.

### Integrity (non-negotiable)
- [ ] Exactly ONE contract-hash movement (REV 4.9 = the `training_reward` pure core), pins
      moved together with provenance; any further movement = stop-and-surface.
- [ ] Driver grounding-coverage gate == 100% before any paid training call.
- [ ] Structural gold-freedom tests green (context assembler + exporter split + interceptor
      rejection); scoped scan zero-hit on its pinned scope, automated, pre-upload.
- [ ] Both-salt audit (fail-closed) green on every calibration, corpus, and gate run; mixed
      pairs tallied; holdout untouched; dev-eval members absent from corpus by construction
      and by audit.
- [ ] Token-fidelity assertion green; think-policy assertion green; renderer golden test green
      across Phase 3 → Phase 4 (byte-identity witnessed across time).
- [ ] Spend halts enforced in code (driver `--max-spend` + tinker_runs pre-launch cost gate);
      sub-caps P2 ~$30 / P4 ~$60 / P5 ~$150, hard cap $250; spend beyond a sub-cap = named
      user decision.
- [ ] Adapter + corpus provenance chain (incl. module_hashes + renderer/tokenizer stamps)
      recorded before round close.

### Quality gates
- [ ] Full pytest suite green hermetically WITHOUT the tinker SDK installed (blocked-import
      test enforces); `requires_pg` markers for live; ruff clean on touched files; no test
      weakened (declared pin moves listed in REV 4.9).
- [ ] REV 4.9/4.10(/4.11) committed before their executions, SHAs stamped via `--prereg-sha`.

## Success Metrics

- **Gate:** SFT'd trainee vs its own base, both under scaffold-psgc-v1, dev-eval:
  Δall-pass ≥ min_delta (calibrated; floor +0.15), McNemar p < 0.05 one-sided,
  discordant ≥ floor, on-portfolio guardrail deltas in band.
- **Headline target (reported, not gated):** trained trainee vs haiku+harness 0.80 all-pass.
- **Pipeline metrics:** corpus yield rate, grounding coverage, spend vs sub-caps, wall-clock
  per phase.
- **Narrative extras (contingent on pass + headroom):** scaffold-dependence cell; pass@k vs
  avg@k (did the grounded gate prevent the usual RLVR pass@k collapse?).

## Dependencies & Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| Qwen3-8B context (32K) too small for briefing5 tool results | Medium | Phase-1 context-budget check eliminates early; 64K Qwen3.5-4B fallback; overflow measured, never silent |
| Base-model retirement mid-round (classic Qwen3 nearly all retired 2026-06) | Medium | Deprecation window recorded at pick; adapter export verified Phase 1; base snapshot id in provenance |
| Silent grounded=None on driver rows | High impact, now Low | Named acceptance gate before any spend |
| Exporter gold leak | High impact, now Low | Structural tests + scoped scan (decision 11) |
| Renderer/tokenizer drift between corpus and eval | Medium | Version stamps + renderer golden test + Datum-level corpus hash (decision 7) |
| Trainee ~0% everywhere | Medium | Absolute min_delta floor; SFT-from-zero still measurable; context-fit stop rule |
| Teacher generation wall-clock (600–1,000 sequential sonnet episodes) | High | Estimated BEFORE volume commit; resumable overnight sessions; volume is a band, not a promise |
| Tinker 429s/outage/credit exhaustion (precedent: pre45ms) | Medium | Backoff + rep-file resume + cost gates + fresh-run_id discipline |
| RL collapse burning budget | Medium | Pinned abort criteria; zero-signal ceiling; checkpoint cadence; KL anchor |
| $150 credit not available post-GA | Medium | Budget assumes $0 credit |
| Grounding laundering under RL pressure | Low-Med | Pre-registered token-stream audit (sidecar) + disqualification rule |

Dependencies: Tinker account (GA, no waitlist); Docker + Postgres healthy; ingestion freeze
windows for teacher sessions; round-3 promoted config + machinery (main @ cb6f5f3).

## Resource Requirements

- Spend: hard cap $250 (sub-caps above); SFT ≈ $6–15; dominant paid item is RL sampling if
  triggered. Teacher generation is subscription wall-clock, not dollars.
- Sessions: P1 ≈ 1–2; P2 ≈ 1 + runs; P3 ≈ 2–4 overnight; P4 ≈ 1 + runs; P5 ≈ 1–2 + runs.
- Build lanes: driver/scoring/split/corpus-integrity = `claude-core`; menu-snapshot script,
  report plumbing = `codex-ok`.
- Session governance: round-3 envelope + one session-terms addendum paragraph (no envelope-v2
  doc); ANY paid training launch is user-gated (enforced by the cost gates).

## Future Considerations

- Round 5: production-scale re-execution over a widened suite (covoting recomputer + lift
  variant; new families — each a declared contract event); record-level criteria channels land
  additively when the consumer (fine-grained RL reward) exists.
- Public-benchmark report: holdout unseal; scaffold-dependence cell + trained-arm results are
  its spine.
- On-policy distillation is unavailable cross-vendor (no teacher logprobs from Claude); the
  documented substitute if SFT+RL plateaus: teacher-corrects-student-failures corpus — a
  Round-5 candidate mechanism.
- Cheap owned specialist for bulk backend analysis — the option this round's artifact buys.

## Sources & References

### Origin
- **Scope:** [docs/scopes/2026-07-05-round4-rlvr-sft-pipeline-scope.md](../scopes/2026-07-05-round4-rlvr-sft-pipeline-scope.md)
  — four locked decisions + pipeline-validation framing carried forward; model pick executed
  via Phase-2 calibration as directed; two plan-phase amendments flagged ⚠ (decisions 2, 5).

### Internal
- Solver seam: lab/solvers.py:1086 (AgentSolver), :369 (lab_execute_tool), :1316 (_sdk_submit),
  :600 (_salvage_answer), :1180 (history contract); harness_frame.py:254 (intercept_submit);
  harness.py:96 (solve_grade_write); trace.py:114 (TraceRecord v2), :130 (trajectory shape);
  scoring.py:36 (_SCORED_SUBSCORES), :59 (score_verdict); grounding.py:334 (_RECOMPUTERS),
  :367 (grounded_for_row); lift_instances.py:47 (member_split_bucket), :379 (mixed-pair
  precedent); lift_analysis.py:279 (graded_correct), :255 (_cell_key), :215 (audit_split),
  :412 (rollout_cost/_PRICES); ablation.py:135 (_cell_tag), :188 (history consumer), :317
  (resume); manifest.py:31 (_MODULE_HASH_FILES); round3_calibration.py (power_table).
- Doc patterns: docs/plans/2026-07-04-rev4.8-round3-prereg.md;
  docs/plans/2026-07-03-round3-autonomy-envelope.md;
  docs/plans/2026-07-02-round2r-split-salt-addendum.md.

### External (verified 2026-07-05)
- Tinker: [docs root](https://tinker-docs.thinkingmachines.ai/) · [models/pricing](https://tinker-docs.thinkingmachines.ai/tinker/models/) ·
  [deprecations](https://tinker-docs.thinkingmachines.ai/tinker/model-deprecations/) · [losses (CISPO)](https://tinker-docs.thinkingmachines.ai/tinker/losses/) ·
  [rendering](https://tinker-docs.thinkingmachines.ai/tutorials/core-concepts/rendering/) · [sequence extension](https://tinker-docs.thinkingmachines.ai/tutorials/advanced/sequence-extension/) ·
  [RL hyperparams](https://tinker-docs.thinkingmachines.ai/tutorials/advanced/rl-hyperparams/) · [search-tool recipe](https://tinker-docs.thinkingmachines.ai/cookbook/recipes/search-tool/) ·
  [PEFT export](https://tinker-docs.thinkingmachines.ai/tutorials/deployment/lora-adapter/) · [GA announcement](https://thinkingmachines.ai/blog/tinker-general-availability/) ·
  [LoRA Without Regret](https://thinkingmachines.ai/blog/lora/) · [cookbook](https://github.com/thinking-machines-lab/tinker-cookbook)
- Method literature: [Search-R1 (tool-token masking)](https://arxiv.org/abs/2503.09516) ·
  [ToolRL](https://arxiv.org/abs/2504.13958) · [ScaleRL](https://arxiv.org/abs/2510.13786) ·
  [MiniMax-M1/CISPO](https://arxiv.org/abs/2506.13585) · [STeP (retain corrections)](https://arxiv.org/abs/2505.20023) ·
  [LIMA](https://arxiv.org/abs/2305.11206) · [staged RFT comparison](https://arxiv.org/pdf/2509.23657) ·
  [reward hacking in RLVR](https://lilianweng.github.io/posts/2024-11-28-reward-hacking/) ·
  [Qwen3 report (think blocks)](https://arxiv.org/pdf/2505.09388)
- NOTE: the "HarnessForge" prior cited in earlier round memos was NOT findable as a source; the
  SFT-first design stands on the substitute literature above. Recipe language drops
  "interleaved per-task batches" (not a documented Tinker feature).

### Related work
- PR #56 (Round 3, merged @ cb6f5f3); PR #55 (Round 2R); REV 4.7/4.8.

## Review Revisions (panel, 2026-07-05 — all material findings accepted)

**Panel:** kieran-python-reviewer, code-simplicity-reviewer, architecture-strategist, each
reviewing the plan against the live codebase. Convergent findings resolved jointly:

1. **[BLOCKER, python+arch] `training_reward` placement** — original factoring was a circular
   import (scoring → lift_analysis → harness → trace → scoring) or, via lazy import, contract
   laundering (hashed semantics delegating to an unhashed module); a pure-subscores
   reimplementation would have silently forked semantics on fail-open apparatus rows.
   → Decision 1 rewritten: pure scalar core in scoring.py (zero imports), row adapter
   training-side, apparatus rows EXCLUDED (not reward-0, pinned), property tie-test.
2. **[BLOCKER, python] before/after arms pool in `pair_by_instance`** — all four `_cell_key`
   components identical for base and base+adapter; McNemar would run on silently pooled
   garbage. → `_cell_key` gains `policy.get("adapter_id")` (round-3 precedent; None on all
   existing rows); direct `build_2x2` comparison; cell-tag charset rule for resume safety.
3. **[MAJOR, arch] "corpus gold scan zero-hit" undecidable** — low-entropy gold; params
   legitimately present post-retrieval; a correct corpus contains gold in submit args BY
   CONSTRUCTION. → Decision 11 rewritten: structural enforcement primary
   (signature-cannot-receive-gold assembler; exporter split), scoped high-entropy scan on
   input-sourced segments secondary, scope pinned in REV 4.9.
4. **[MAJOR, arch] third-party provenance hole** — renderer/tokenizer/cookbook versions pinned
   nowhere; matched-pair byte-identity unverifiable across time. → Decision 7: version stamps
   in corpus + run manifests, renderer golden test, corpus hash over rendered Datums.
5. **[MAJOR, arch] training-code provenance** — tinker_runs/sft_corpus/train_split bytes
   determine what the adapter is but weren't hashed. → `_MODULE_HASH_FILES` grows once by all
   four Phase-1 modules; module_hashes stamped into corpus manifest + adapter provenance.
6. **[MAJOR, arch] tinker SDK import boundary unspecified** — a top-level import would break
   hermetic collection. → Function-local imports (claude_agent_sdk precedent), SDK-free pure
   logic, requirements-tinker.txt isolation, blocked-import regression test.
7. **[MAJOR, python] duck-type surface omitted `history`** (ablation.py:188 consumer) and never
   pinned `result_subtype="success"` (three consumers key on the literal; leaving None would
   degenerate completion guardrails silently). → Both pinned in the architecture section +
   decision 8.
8. **[MAJOR, python] 3-way audit_split as sketched** would silently no-op the existing audit
   (unknown declared values are skipped today) or hard-error on every row. → Orthogonal
   `train_split` channel; audit re-derives both salts and fails closed on unknown declarations.
9. **[simplicity] Round-5 infrastructure front-loaded into round 4** — accepted cuts:
   token sidecar persistence → Phase 5 first task (SFT consumes renderer-side masks; the
   fidelity assertion stays in Phase 1, redefined per python-minor as identity vs the sent
   ModelInput, not re-tokenization); **TraceRecord v3 cut entirely — Amendment A, RATIFIED
   2026-07-05** (amends scope decision 4's bundle — trace.py is unhashed, channels are
   additive/backfillable anytime; also dissolves the criteria-computation cycle and extra pin
   moves); **calibration menu 2 Qwens × scaffold-only — Amendment B as revised, RATIFIED
   2026-07-05** (amends scope's "under BOTH configs"; ordered fallback queue Nemotron-3
   30B-class → gpt-oss-20b on a pinned weak-side trigger, per user input; one BASELINE probe
   on the picked trainee post-pick); envelope v2 → session-terms addendum paragraph;
   phase-aware spend plumbing →
   per-run `--max-spend` + tinker_runs pre-launch cost gate (ownership fix from arch: training
   tokens never flow through the driver); off-portfolio guardrail family → optional-descriptive;
   scaffold-dependence cell → contingent on gate-pass + headroom.
10. **[MINORs accepted]** write-ahead sidecar ordering (Windows has no atomic pair-append) +
    single-writer + torn-tail tolerance folded into decision 3's Phase-5 spec; RL reward
    process wall upgraded to a tested choke point (Phase 5); `_PRICES` keyed on bare base-model
    id + PRICE_TABLE_VERSION dated bump; trace-version pin list — moot after the v3 cut.

**Retained against reviewer pressure:** the three new `result_subtype`s (guardrail metrics
need them; simplicity reviewer concurred), the corpus manifest, both salt audits, the
grounding-coverage gate, all prereg docs (load-bearing, not ceremony).
