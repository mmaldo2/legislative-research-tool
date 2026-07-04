---
title: "feat: Round 3 — harness-as-artifact + autonomous evolution loop (H2+H3)"
type: feat
status: active
date: 2026-07-03
origin: docs/scopes/2026-07-03-round3-harness-evolution-loop-scope.md
---

# feat: Round 3 — Harness-as-Artifact + Autonomous Evolution Loop (H2+H3)

## Overview

Make the agent harness a **versioned, evolvable artifact** (H2-min: `HarnessConfig` with a mechanism slot, attributed through existing plumbing) and run an **autonomous improvement loop** over it (H3: propose → replay → paired dev screen → promote), under the frozen v2 grading contract. First mechanism: **pre-submit grounding reject-and-retry**. Target: a **min_delta improvement of promoted-config haiku_ours over re-measured baseline haiku_ours** on `lift.member_briefing5_118house` (dev split), McNemar-confirmed in a REV 4.8 powered run, without regressing sonnet_ours and without moving the grading contract hash. (Context: the round-2R reference numbers are haiku_ours 38% all-pass / sonnet_ours 92%; they are *reference*, not the comparison arm — this round changes solver exhaustion semantics, so baseline is re-measured under identical bytes in every screen and in the confirmatory run. See §Comparability.)

Two user-directed first-class requirements are designed in: a **pre-registered autonomy envelope** (structural walls enforced by byte-pins and commit-scope checks, stop-and-surface triggers) and **run-efficiency tiers** (replay-first over the 240 banked r2rbrief trajectories; computed-n paired dev screens; exactly one confirmatory powered run per promoted mechanism).

**Four decisions locked at scoping (2026-07-03)** (see origin scope doc): combined H2+H3 round; E2 second family contingent-only; mutation surface = structured slots (free-form code evolution rejected); envelope = overnight-session scale.

## Problem Statement

Round 2R banked a validated gold-free reward channel (`grounded`: P(wrong|ungrounded)=1.000 vs P(wrong|grounded)=0.000 on 240 rollouts) and a large verifiable gap: haiku_ours 38% all-pass / .811 pooled vs sonnet_ours 92% / .969, with failure mass concentrated in `losing_side` (0.56 per-field pass for haiku) and 36 captured hallucinations that pre-submit reconciliation would have flagged. The harness is hand-built and improvement cycles are artisanal: each consumes a human-gated powered run and the user's synchronous attention. This round converts the harness into an attributable artifact and the improvement process into a self-verifying loop.

## Proposed Solution

Four components, built in four phases:

1. **HarnessConfig (H2-min)** — minimal hashed identity: `{config_id, pre_submit_validators, max_rejections}`. Consumed by `AgentSolver`; attributed per-record via `TraceRecord.policy` and per-run via `manifest.module_hashes`. Reserved slots (`prompt_policy`, `tool_config`) **cut** per panel — added in the between-session edit that first needs them (config edits already invalidate resume, and configs are journaled by id + hash).
2. **Mechanism #1: `pre_submit_grounding_check`** — intercepts inside the `_sdk_submit` closure (`lab/solvers.py:1254-1259`); recomputes the submitted answer from the agent's OWN observations via read-only import of contract-hashed `lab/grounding.py`; on self-inconsistency returns bounded feedback (per-field booleans only) and lets the agent retry; after `max_rejections` (2), accepts. Never sees `inst.gold` or `inst.params`.
3. **Loop machinery** — `lab/experiments/loop_harness.py` (tier orchestration, tier-0 replay function, ITT objective, paired McNemar screen, promotion rule) + `lab/experiments/loop_guard.py` (coded pre-flight, JSONL journal two-phase writer + bidirectional reconcile, session lock) — the integrity-critical parts isolated and exhaustively tested.
4. **Autonomy envelope** — pre-registered grant (≤10–12 iterations OR ~10h; haiku-only; dev-only), byte-pin + commit-scope enforcement each iteration, stop-and-surface triggers, per-candidate git commits *before any evaluation*.

## Technical Approach

### Architecture: what changes, what is walled

| Surface | Status this round |
|---|---|
| `lab/scoring.py`, `lab/graders.py`, `lab/grounding.py` (contract, hash `d5f081af…`) | **FROZEN — zero byte movement.** Golden tests pin tuple + hash. Mechanisms import `grounding.py` read-only. |
| `lab/templates.py`, `lab/generate.py`, `lab/precompute.py` (content hash `aa61268f…`) | **FROZEN this round** (E2 contingency = supervised content growth only). |
| `lab/experiments/lift_instances.py` | **WALLED** (gold builders + split; module-hashed; loop may not edit). |
| `lab/harness_frame.py` (NEW, **WALLED**) | Config dataclass + hash + BASELINE + the **interceptor frame** (state machine, fail-open wrapper, feedback leak-guard). Module-hashed. Human-edited between sessions only. Named `_frame` (not `_config`) to avoid adjacency confusion with frozen `lab/harness.py`; module docstring states its wall status. |
| `lab/harness_mechanisms.py` (NEW) | **The loop's only editable code surface**: registry entries only — pure `(template_id, args, observations, max_rejections) -> Decision` functions. Module-hashed. |
| `lab/solvers.py` | Mutable by humans (module-hashed); walled against the loop by the whitelist check. H2 edits: config threading, interceptor wiring, exhaustion-path fix. |
| `lab/experiments/loop_harness.py`, `loop_guard.py` (NEW) | Loop machinery; walled against the loop by the whitelist check (the loop can never edit the code that constrains it). |
| `lab/ablation.py`, `lab/experiments/lift_analysis.py` | Extended (config threading; config-hash cell axis; shared outcome predicate). |

**Wall enforcement is a whitelist, not a blacklist** (panel BLOCKER resolution): during an autonomous session, the *only* paths the loop may modify are `lab/harness_mechanisms.py` and `docs/loops/**` (plus untracked `lab/runs/**` artifacts). Enforced two ways, each iteration: (a) on-disk sha256 of every walled file equals the **session-start byte pins** recorded in the journal header (survives the loop's own commits — diff-cleanliness does not); (b) `git diff <session_start_sha>..HEAD --name-only` is a subset of the allowlist. Optional belt: a loop-branch pre-commit hook rejecting wall paths.

### HarnessConfig design (revised per panel)

```python
# lab/harness_frame.py (NEW, WALLED, module-hashed)
@dataclass(frozen=True)
class MechanismSpec:
    name: str                                             # key into MECHANISM_REGISTRY
    params: tuple[tuple[str, str | int | float | bool | None], ...]  # JSON scalars ONLY
    # __post_init__: values in the scalar domain (no NaN/inf), keys unique AND sorted.
    # MechanismSpec.make(name, **params) sorts for you — callers can't get it wrong.

@dataclass(frozen=True)
class HarnessConfig:
    config_id: str                        # label; charset [a-z0-9-]+ enforced (filename-safe)
    pre_submit_validators: tuple[MechanismSpec, ...] = ()
    max_rejections: int = 2               # plain int (RetryRules struct cut per panel)

BASELINE = HarnessConfig(config_id="baseline")

def config_hash(cfg) -> str:
    # canonical_dict = validators + max_rejections; config_id EXCLUDED (identity = semantics;
    # renaming a config does not change what it does). Canonical JSON pinned:
    # sort_keys=True, separators=(",", ":"), ensure_ascii=True.
    ...
```

- **Attribution (three keys in `policy`, strict superset of today's)**: `harness_config` (canonical dict), `harness_config_hash`, and `mechanisms_module_hash` (sha256 of `harness_mechanisms.py`, same value as the manifest stamp). The third key is the panel's fix for re-run ambiguity: §fail-open permits "re-run after fix", which produces two journal entries with the same config hash and *different mechanism bytes* — rows are disambiguated by the pair `(config_hash, mechanisms_module_hash)`, which is also what makes round-3 trajectories record-level harness-attributable for round-4 training data even when cell files travel without their manifests.
- Hash-identity test: two configs built with params in different orders hash identically.
- `manifest.params` records the config ids + hashes that ran (run-level provenance, not only per-row).

### Mechanism #1: pre-submit grounding reject-and-retry

**Hook point** (verified): the `_sdk_submit` tool closure at `solvers.py:1254-1259`. Answer extraction takes the LAST submit (`solvers.py:1354-1356`, `_map_answer` 569-585) — retries supersede with zero mapper changes.

**Interceptor frame contract** (lives in walled `harness_frame.py`; panel-pinned concurrency semantics):
- Decision logic is a **synchronous pure function** `intercept_submit(config, template_id, args, observations, rejections_so_far) -> Accept | Reject(feedback)` — unit-testable per state-table cell without driving the SDK.
- Inside the closure: decision + `submit_box`/`rejected_submits` appends happen **before any `await`**; the ack/feedback call and observation append come after. Test simulates cancellation between append and observation write.
- Exception exits read **snapshot copies** (`list(submit_box)`, `list(rejected_submits)`), closing straggler races regardless of SDK task lineage. Implementation-time verification item: confirm `wait_for` cancellation quiesces the in-process tool handler (Python 3.12 awaits the cancelled task).

**Scope-from-own-retrieval (C1 resolution, window-corrected)**: `ground_answer` needs `params` for `_scoped()`, but `inst.params` is walled from the solver. The mechanism partitions parsed records by **`(person_id, congress, chamber)` as parsed from the records themselves** (None tolerated within a partition as `_scoped` tolerates it) and accepts iff the submitted fields reconcile against ≥1 complete partition. The window in the key is the panel's fix: person-only partitioning would pool cross-congress exploration into one partition, inflate every count, and false-reject *correct* submissions (unit test: two-window retrieval → correct-window partition reconciles → ACCEPT). Stated honestly: wrong-member retrieval self-reconciles and passes — entity-resolution errors are out of the mechanism's reach by design (grade-time grounding, which sees params, still catches them); the mechanism targets the dominant observed failure class (computation bugs, e.g. haiku's `result_idx==2` losing_side undercount). Mechanism inputs are exactly `{template_id, args, observations, max_rejections}` — asserted by signature+effect test.

**Feedback is never an oracle (C2)**: accept | reject(feedback) only; feedback carries per-field match/mismatch booleans + a retry license ("revise using your existing tool results") — never values, counts, or method hints. Enforced: (1) template has no numeric interpolation; (2) **runtime** FORBIDDEN-token + no-digits assertion on every emitted feedback string (guard lives in the walled frame, not the loop-editable module); (3) numeric-in-feedback hard-fails by test. Mechanisms can never rewrite the submitted payload.

**Interceptor state table (pinned; unit test per cell)**:

| Submitted payload | Recompute result | rejections < max | rejections == max |
|---|---|---|---|
| fields dict | reconciles vs some complete partition | ACCEPT | ACCEPT |
| fields dict | mismatch vs every partition | REJECT (booleans + retry license) | ACCEPT |
| fields dict | cannot-reconcile (None) | ACCEPT silently | ACCEPT |
| `refused: true` | never evaluated | ACCEPT silently | ACCEPT |
| malformed / both-set | never evaluated | ACCEPT silently | ACCEPT |
| any | validator raises | **FAIL-OPEN: ACCEPT** + sanitized crash event | same |

None → accept is deliberate (rejecting cannot-reconcile punishes paths the mechanism can't help; "cannot reconcile" is itself a method hint). Partial-fields answers reconciling on common keys pass the gate and fail grading — empirically vacuous (zero omitted fields in 240/240 r2rbrief rows); a completeness validator is a separate future candidate. `max_rejections` counts total rejections per episode.

**Mechanism-crash containment (C6, leak-corrected)**: validator exceptions fail-open (accept) and append `{"tool": "__mechanism_error__", ...}` to observations — `"tool"` key matching the observation convention (`solvers.py:1258`), NOT `"tool_name"` (the tool_calls convention), so scans see it and `records_from_trajectory`'s allowlist ignores it. **Payload is exception type name + a no-digits-sanitized message** — panel caught that `observations` is serialized into `observations.json` and mounted into the `run_python` sandbox (`solvers.py:1210,1224`), so a raw exception string carrying recomputed counts would be agent-readable, bypassing the C2 guard. Test: crash event passes the same no-digits check as feedback. Loop analysis excludes crash rows as apparatus failure (never scored against the model); any occurrence marks the screen invalid-apparatus.

**Exhaustion semantics (C4, extended per panel) — answer-preserving on ALL non-infra exits**: rejected submits are recorded; if no accepted submit exists at episode end, the last rejected submit is the answer. Salvage of closure state applies uniformly (both arms) to **every non-infra exception exit**: `TimeoutError`, *and* the raised `error_max_turns`/`error_max_budget` paths (`solvers.py:1340-1348`) — the panel caught that timeout-only salvage leaves the raised-error path destroying answers, and the mechanism makes turn exhaustion *more* likely by construction. `agent_infra` rows stay excluded as today. The salvage path also runs the model-drift guard (the `served_models` closure set is populated) so a drifted-then-exhausted rollout can't smuggle a scored answer; salvaged rows carry `cost: missing` (no ResultMessage), so the tier-1 cost guard reports **coverage alongside the delta**. Tests: {submit-then-max_turns clean}, {submit-then-timeout}, {submit-rejected-then-max_turns-raised}.

**One shared outcome predicate (panel MAJOR)**: a salvaged row has a graded answer with `result_subtype != "success"`, and today three consumers would disagree on it (`lift_analysis._rep_correct` gates on success; `ablation.classify` routes to `errored`; the new loop code grades the answer). Without unification, tier 1 and tier 2 could reach opposite verdicts on the same rows by definition alone. **Fix, shipped with the salvage change in Phase 1**: one `graded_correct(row)` predicate (infra-excluded / mechanism-crash-excluded / otherwise grade the persisted verdict, subtype-agnostic) defined once and threaded through `instance_outcome`, the loop objective, and `ablation.classify` bucket routing (salvaged rows: grade-on-answer, subtype still visible); cross-consumer test; REV 4.8 names this predicate as the confirmatory gate's key. `_rep_correct`/`_classify_row` are explicitly NOT the loop's predicates.

**Budget interaction**: retries consume the shared 450s / 20-turn / $3.50 envelope; `max_rejections=2` bounds added turns; the retry license instructs recompute-from-context, not re-retrieval.

### Loop machinery

**Tier 0 — replay** (a `tier0_replay(bank, mechanism_fn)` function inside `loop_harness.py` — the panel cut the standalone generalized module as premature; extraction waits for a second consumer): reuses `lift_analysis.load_run`; the replayed predicate and the runtime interceptor are the **same imported function** (true by construction; a unit test asserts both call sites bind the same function object). Bank pinned for the session: `manifest_r2rbrief.json` + cell files by hash; detection stats restricted to the haiku_ours briefing5 sub-population (60 rollouts). Artifact: detection rate on wrong rows, **false-fire rate on correct rows**, coverage (None fraction), bank hash, `mechanisms_module_hash`, config hash. **Go/no-go = net**: detection×failure-mass minus false-fire harm bound must exceed min_delta. Priors: detection 36/36; false-fire 0. Replay measures DETECTION only — correction is unknowable from replay (the retry never ran); stated in every artifact.

**Tier 1 — paired dev screen**: candidate vs baseline configs, same instances (**one in-process `prepare_run`, the instance list literally reused across both arms**; fingerprint guard as crash backstop), one run_id, haiku_ours, dev split. One-run-id design panel-endorsed as strictly superior: `stamp_hashes` then enforces dataset-fingerprint equality *across arms* — DB drift between arms is a hard error, which per-arm run_ids would let slide.
- Runner: `harness_config` threads through `run_matrix`/`run_ablation`/`_run_cell`; cell files named `ablation_{run_id}_{model}_{surface}_{kind}_{config_id}-{hash8}_{ts}.jsonl` (hash8 = first 8 config-hash chars, disambiguating same-id param tweaks); resume prefix extended to include the config tag (exact string pinned in code comments against `ablation.py:270`); `config_id` charset `[a-z0-9-]+` (no `_` — it's the field separator) enforced at construction.
- Analysis: `_cell_key` + `pair_by_instance` gain `policy.get("harness_config_hash")` (None-tolerant for old rows). **Full arity-ripple enumerated in Phase 1**: `analyze`/`_comparisons`/`_pair_report`/`arms` unpack 3-tuples (`lift_analysis.py:504-541`) — `_comparisons` is NOT config-aware and the loop's McNemar goes through `build_2x2` directly. `load_run` homogeneity already ignores policy (no change needed — panel corrected the plan's earlier claim of work there).
- **Primary key = paired 2×2 McNemar over `graded_correct` per-instance ITT outcomes**; computed-n in expected discordant pairs (floor ≥8) from the Phase-0/1 power calc (haiku flip_rate 0.65 makes pairing the only viable design at envelope scale); k (1 vs 3) from the power-vs-wall-clock table.
- **Guard metrics, pre-registered tolerances**: over-refusal delta on answerables; decision_correct on refusal twins; completion delta; cost delta **with coverage** (token×price proxy; price-table version pinned in the journal); exclusion counts.
- **Fresh dev instance sample per iteration** (seeded generator, new seed each iteration) — mechanisms must not be selected for one pinned subset. Multiple-comparison inflation across ≤12 screens is absorbed by tier 2; each false-positive promotion costs one user-gated run (stated, accepted).

**Objective (C3 — pinned, ITT denominators)**, computed by the loop harness over `graded_correct`-eligible rows (NOT the unwired `pooled_criterion_rate`, which skips None-answer rows):

```
pooled_ITT  = Σ correct fields / (5 × N_answerable_rollouts)   # NO_ANSWER rows contribute 0/5
allpass_ITT = # fully-correct rollouts / N_answerable_rollouts
objective   = pooled_ITT + 0.5 × allpass_ITT − λ_cost × mean_cost_proxy
```

Worked example as a test: converting a hallucinating rollout into NO_ANSWER cannot improve the objective. Infra + mechanism-crash rows excluded symmetrically in both arms.

**Promotion rule**: (a) tier-1 McNemar one-sided p below pre-registered threshold AND delta ≥ min_delta; (b) guard metrics inside tolerances; (c) objective delta positive. Promotion **triggers stop-and-surface**. The Phase-3 sonnet smoke is **cut** (panel: admittedly unpowered, costs a user-synchronous session, and tier 2 repeats it properly) — instead the REV 4.8 run is **sequenced sonnet-first with a pre-registered early-abort rule**, so a catastrophic regression halts the powered run before the haiku cells spend anything. Survivor memory: **k=2 as proposer convention, not code** (panel) — the next session's copy-and-adapt proposals seed from the two best journaled objectives (a two-line query over RESULT entries; baseline counts until beaten).

**Re-baselining rule**: after tier 2, the promoted config becomes the named default `ours` config for subsequent rounds; the previous baseline stays registered; every future comparison names both config ids + hashes.

### Journal + attribution chain (revised per panel)

- **`docs/loops/round3-loop-journal.jsonl`** (tracked; JSONL not markdown — code parses it; torn-tail check = last line parses as JSON; a human-readable summary can be rendered on demand).
- **Header entry at session start**: session_start commit sha, **byte pins (sha256) of every walled file**, dataset_fingerprint, replay-bank hash, objective constants (λ_cost, price-table version), min_delta, envelope-doc sha, session lockfile token.
- **Two-phase, bidirectional**: INTENT entry + **git commit of the candidate's mechanism source — atomically, BEFORE tier 0** (panel: with commit-before-tier-1 only, replay-killed candidates — the majority by design — would be the only unattributable ones). RESULT entry after evaluation (run_id or `tier0_no_go`, metrics, decision, elapsed wall+monotonic). Session-start reconcile sweeps both directions: manifests without RESULT → recorded; INTENTs without any evaluation → explicit `ABANDONED` RESULT (iteration numbers never reused). Crash-mid-screen resume decision pinned: **abandon the run_id, journal it, fresh run_id** (resume-after-mechanism-edit already trips the `stamp_hashes` module-hash guard — noted in the envelope doc as structural). **Session lockfile** checked in pre-flight (two concurrent sessions would race the journal and the env-var pop).
- **Attribution chain**: trace row → `policy.(harness_config_hash, mechanisms_module_hash)` → journal INTENT (keyed on the same pair) → commit sha → bytes. Unit tests cover the code-owned hops (policy keys present; journal entry carries commit sha; hash recomputation matches); the full row→bytes forensic walk is a **one-time Phase-2 gate checklist item + documented procedure** (panel: a pytest that shells out to `git show` is environment-brittle).

### Autonomy envelope (first-class req 1)

Pre-registered as `docs/plans/2026-07-XX-round3-autonomy-envelope.md` before the first unsupervised session; sha pinned in the journal header.

- **Grant**: ≤10–12 iterations OR ~10h wall-clock; haiku-only; dev-only; agent-sdk, strictly sequential; expected 4–6 tier-1 screens per the feasibility table, with a per-iteration abort budget.
- **Coded pre-flight, every iteration** (`loop_guard.py`): walled-file bytes == session-start pins; cumulative commit scope ⊆ allowlist; `grading_contract_hash()` == pinned constant; **dataset_fingerprint == session-start pin** (ingestion wall promoted from convention to code — panel); replay-bank hash unchanged; iteration counter derived from the journal (restart-proof); elapsed hours vs header; session lockfile held. (The earlier "model==haiku / split==dev assertion" items are cut as tautologies — those constants are hardcoded in `loop_guard.py`/`loop_harness.py`, which the whitelist itself walls.)
- **Convention walls (documented, few)**: no holdout access; no grader/tolerance edits ever. "No `--resume` of pre-round-3 manifests" is reclassified as **structurally enforced** (module-hash growth trips `stamp_hashes` — panel correction). The envelope doc names likely accidental crossings as explicit prohibitions (fixing a "bug" in grounding.py; enriching feedback text; `split=all` for more instances).
- **Stop-and-surface**: would-be contract-hash movement; holdout access; promotion threshold reached; envelope breach; ≥2 consecutive invalid-apparatus screens.
- **Windows overnight**: "disable sleep" is an envelope-doc checklist line (powercfg automation cut — restoring state after a crash is its own failure mode); wall-vs-monotonic elapsed per iteration in the journal detects suspend gaps (this is the part that protects the science).

### Run-efficiency tiers (first-class req 2)

| Tier | What | Cost | Gate to next |
|---|---|---|---|
| 0 — replay | pure function over the pinned 240-row bank | seconds, $0 | net gain (detection×mass − harm) > min_delta |
| 1 — paired dev screen | 2 config-tagged haiku_ours cells, computed-n, fresh dev sample | ~1.5–4h wall, ~$0 marginal (subscription) | promotion rule |
| 2 — confirmatory | REV 4.8 powered run, sonnet-first with early-abort, user-gated | one per promoted mechanism | round gate |

Rule: **no replay signal → no run.** Computed-n from the power calc, never reflexive n=20.

### Comparability with r2rbrief (panel MAJOR, pinned)

The exhaustion-semantics fix moves the baseline number by itself (r2rbrief had timeout-heavy losses). REV 4.8 pre-registers the **three-way decomposition**: r2rbrief 38% (old semantics — reference only, never a comparison arm) vs re-measured baseline X% (new semantics; the X−38 gap is attributed to the `solvers.py` salvage diff and quantified directly — count baseline-arm rows with non-success subtype + graded answer) vs promoted Y% (**the mechanism claim is Y−X, the only McNemar-gated number**). The old manifests are structurally non-resumable (module-hash growth); baseline-to-beat is the numbers, never the runs.

## Implementation Phases

### Phase 1 — Foundations: calibration + replay machinery + HarnessConfig + attribution (merged former Phases 0+1 per panel; two workstreams, one gate)

**Workstream A (analysis-side, no solver changes):**
- [x] Pin tier-0 bank: sha256 of `manifest_r2rbrief.json` + 12 cell files (`lab/runs/round3_bank_pin.json`); haiku_ours briefing5 sub-population = 60 rollouts
- [x] `tier0_replay` in `loop_harness.py` (reuses `lift_analysis.load_run`; artifact schema per §Tier 0)
- [x] **Machinery validation**: replay of the grade-time grounding predicate reproduces in-record `grounded` exactly — **240/240, zero mismatches**
- [x] Tier-0 artifact for mechanism #1 (`lab/runs/round3_tier0_grounding_proxy.json`): detection **32/32** on evaluable wrong rows (5 of 37 wrong rows carry grounded=None → coverage 0.917), false-fire **0/23**, failure_mass 0.617, **net upper bound +0.617** — GO; predicate explicitly labeled grade-time PROXY, Phase 2 re-issues with the runtime function
- [x] min_delta + computed-n: paired-power Monte Carlo from the bank's empirical per-instance (p, h) profiles (`lab/runs/round3_power_calibration.json`; table in §Phase 1 Results)
- [x] Envelope feasibility from real latency percentiles (haiku_ours mean ≈ 261s/rollout; the scoping-time "4–6 screens/session" estimate revises DOWN to ~3)
- [x] Objective constants pinned: λ_cost = 0.05, price table `lift_analysis._PRICES@2026-07-03`; worked no-gaming example is a test (`test_loop_harness.py::test_objective_worked_example_destroying_an_answer_never_helps`)

**Workstream B (solver-side):**
- [x] `lab/harness_frame.py` (WALLED): `MechanismSpec` (JSON-scalar params, validated, `make()`), `HarnessConfig`, `BASELINE`, `canonical_dict`/`config_hash` (config_id excluded, order-insensitive), `intercept_submit` state machine, fail-open wrapper, runtime feedback guard. *Implementation refinement: mechanism signature is `(template_id, args, observations)` — the frame owns the rejection budget, so `max_rejections` never reaches mechanism code (tighter than planned).*
- [x] `lab/harness_mechanisms.py`: `MECHANISM_REGISTRY` (empty; registry-entries-only contract in docstring)
- [x] `AgentSolver` config threading; three-key policy attribution (strict superset, tested); `_sdk_submit` interceptor with BASELINE short-circuit; messages-api raises on non-BASELINE
- [x] Exhaustion fix uniform on all non-infra exits (timeout + raised max_turns/max_budget) with drift guard, snapshot reads, append-before-await; all three exhaustion tests + the mid-handler-failure ordering test
- [x] `graded_correct` shared predicate in `lift_analysis`, threaded through `_rep_correct`/`instance_outcome`, the loop objective (`loop_harness._eligible`), and `ablation.classify` (grade-on-answer)
- [x] `manifest._MODULE_HASH_FILES` += `harness_frame.py`, `harness_mechanisms.py`
- [x] `ablation.py`: `_cell_tag` (`{config_id}-{hash8}`), config-aware resume prefix, `harness_configs` axis, manifest params provenance
- [x] `lift_analysis.py`: 4-tuple `_cell_key`; arity ripple handled (`analyze`/`_comparisons`/`_pair_report`; config held FIXED within a comparison pair; None-config arm serialization keeps old-run reanalysis byte-identical)
- [x] Baseline-equivalence suite (a) + (b); **(c) live dev smoke rollout DEFERRED into the Phase-2 supervised screen** — Postgres was down during Phase 1; the supervised screen subsumes it (first item at Phase 2 start)
- [x] Golden tests — **amended per the autocrlf finding below**: pins are the NORMALIZED (line-ending-invariant) hash values, not raw-byte `d5f081af…`/`aa61268f…`

**Gate**: ✅ PASSED 2026-07-03 — full suite (390 passed) + ruff green on all touched files; contract/content SEMANTICS unmoved (git-provable: last contract-file commit remains the declared v2 bump `33a2dd8`); machinery validation 240/240; tables below. Live-smoke sub-item carried into Phase 2.

#### Phase 1 Results (2026-07-03)

**Discovered apparatus defect — line-ending-fragile hashes (fixed).** `core.autocrlf=true` re-smudged the contract files at the post-PR#55 checkout, silently moving the raw-byte contract hash from the stamped `d5f081af…` to `e1a6d290…` with ZERO content change. The as-run v2 stamps were computed over a *mixed* line-ending state ({scoring,graders,grounding} LF-fresh from the round-2R session, {templates,generate,precompute} CRLF), so no normalization reproduces both stamps. Fix: every lab hash (`grading_contract_hash`, `content_hash`, `module_hashes`, `mechanisms_module_hash`) now reads CRLF-normalized bytes — checkout-invariant forever — and `test_hashes.py::TestGoldenValues` one-time re-pins the normalized values with full provenance: contract `094ee8c4…`, content `d731706a…`. Old traces/manifests keep their stamped values (never resumed, never recompared); REV 4.8 cites the normalized pins.

**Tier-0 proxy (mechanism #1, haiku_ours briefing5, 60 rollouts):** detection 32/32 evaluable wrong rows; false-fire 0/23 correct rows; coverage 0.917; failure mass 0.617; net upper bound **+0.617 all-pass** (a ceiling — correction rate is unknowable from replay).

**Power table** (one-sided exact McNemar α=0.05; 2000 sims; instances drawn with replacement from the 20 empirical (p_correct, h_convertible) profiles; c = correction rate; null_p95 = the min_delta noise floor):

| n | k | null_p95 | power c=0.25 | c=0.5 | c=0.75 | c=1.0 | mean disc (c=0.5) | min/screen | screens/10h |
|---|---|---|---|---|---|---|---|---|---|
| 10 | 1 | +0.300 | 0.04 | 0.14 | 0.34 | 0.66 | 4.3 | 87 | 6.9 |
| 15 | 1 | +0.267 | 0.09 | 0.29 | 0.64 | 0.92 | 6.4 | 131 | 4.6 |
| **20** | **1** | **+0.200** | 0.13 | 0.43 | **0.78** | **0.98** | 8.5 | **174** | **3.4** |
| 20 | 3 | +0.200 | 0.15 | 0.65 | 0.94 | 0.99 | 8.4 | 523 | 1.1 |
| 30 | 1 | +0.167 | 0.24 | 0.66 | 0.96 | 1.00 | 12.8 | 261 | 2.3 |

**Tier-1 defaults (pinned):** **n=20, k=1, min_delta=0.20, discordant floor ≥8**, fresh dev sample per iteration. Rationale: k=3 buys modest power for 3× wall-clock; n=20/k=1 is powered (≥0.78) exactly where mechanism #1 plausibly lives (100% detection on mechanical code-bug failures → correction rate should be high). **Envelope expectation revised: ~3 tier-1 screens per 10h session** (tier-0-killed candidates are ~free); a candidate whose replay net ceiling < 0.20 never reaches tier 1. Worst-case screen bound 2×20×450s = 5h → per-iteration abort budget 5h.

### Phase 2 — Mechanism #1 + loop guard/journal + supervised screen

- [x] `pre_submit_grounding_check` registry entry: window-coherent partitioning; state table; feedback = mismatched field NAMES + retry license, zero numerics; the recomputers reused verbatim via records-derived synthetic params (zero reimplementation drift)
- [x] Integrity tests: signature+effect (mechanism inputs = `(template_id, args, observations)` — frame owns the budget); runtime guards; two-window false-reject regression; replay/runtime SAME-CORE test (`hm.recompute_mismatch` shared); state-table cells (frame + mechanism level); 406 tests green
- [x] `loop_guard.py`: pre-flight (byte pins, commit-scope allowlist, contract pin, bank pin, journal-derived counters, wall/monotonic divergence, lockfile); JSONL journal (header, INTENT+commit-before-tier-0, RESULT, ABANDONED, bidirectional reconcile, torn-tail). *Note: dataset-fingerprint cross-screen comparison lands with the Phase-3 `run_screen` orchestrator (single-screen supervised session had one manifest).*
- [x] `loop_harness.py`: ITT objective + tier-0 replay (Phase 1); paired McNemar screen + guard metrics executed against the live run (analysis in `lab/runs/round3_screen1_analysis.json`). *Deviation, carried to Phase 3: the packaged `run_screen()` orchestrator (automating the validated manual sequence: pre-flight → run_matrix → analysis → RESULT) is a Phase-3 build item — writing it AFTER validating the sequence by hand was the right order.*
- [x] `docs/loops/round3-loop-journal.jsonl` initialized (header + INTENT @ `29744d5`, RESULT @ `c6da13e`)
- [x] **Supervised end-to-end screen for mechanism #1** — run r3screen1 (n=20, k=1, seed 4301, dev, one run_id, config-tagged arms), preceded by live smoke r3smoke0 (closed the deferred Phase-1 item) and the REAL-function tier-0 (== proxy exactly: 32/32, 0/23, GO)
- [x] **Gate: ✅ PASSED 2026-07-03.** Screen completed with valid pairing (20 common instances, both arms); journal INTENT/RESULT complete; forensic walk VERIFIED (row → (c6ad2b65, 7652b54b) → intent 1 → commit e9493a4 → bytes sha256 matches across row/journal/manifest/git); result recorded.

#### Phase 2 Results (2026-07-03) — screen r3screen1

**Primary: PASS, decisively.** Paired ITT 2×2 (candidate vs baseline) = [3, 11, 1, 5]; discordant 12 (floor 8); Δall-pass **+0.50** (0.20 → 0.70) vs min_delta 0.20; one-sided McNemar **p = 0.0032**; objective 0.736 → 1.151. Over-refusal delta 0.0; zero mechanism crashes; rejections fired on 10/20 candidate rollouts.

**Guard BREACH (pre-registered tolerance): completion delta −0.20 vs −0.10 floor — mechanistic, understood.** 6 candidate rollouts had a rejection fire late in the episode and the retry recompute rode the 450s cap; salvage kept the original (wrong) answer on all 6 — no answer was destroyed, but clean-finish dropped and cost coverage fell 0.85 → 0.65. This is the retry-consumes-the-shared-budget interaction the plan §Budget flagged, now measured.

**Honest effect decomposition** (k=1 at flip_rate 0.65 inflates the point estimate): of the 11 candidate-only-correct instances, ~4 are direct rejection→correction within budget, ~1–2 salvage timing, remainder flip noise — true mechanism effect likely **+0.2–0.3**, still at-or-above min_delta; tier 2 at k=3 will shrink the estimate toward truth.

**Disposition: STOP-AND-SURFACE (per promotion rule (b)).** Primary+objective pass; the completion guard fails as written. Surfaced options: (1) accept the breach with rationale at tier 2 (salvage makes clean-finish a weak proxy for harm; the real costs are wall-clock + cost-coverage, both visible); (2) iterate a budget-aware rejection variant first (frame passes remaining wall-clock; don't reject when below a threshold — a FRAME change = human work between sessions, and the natural iteration-2 candidate).

### Phase 3 — Autonomy envelope + overnight session(s)

- [x] `docs/plans/2026-07-03-round3-autonomy-envelope.md` written + committed (blob `43d78324…` @ `8f6c806`); includes the iteration-1/2 lessons (600s session cap default, 7h abort budget, ~3 screens/session) and the 2026-07-03 strategy pins (haiku = substrate for measurability; sonnet measured at tier-2 only; method-scaffolding slot = expected stop-and-surface; detection value stands for round 4)
- [x] **Resource-economics section in the envelope doc** (§7 — build-lane tags, model-tiering, sleep-between-screens) (user directive 2026-07-03, pre-registered as process not ad hoc): (a) **build-lane tags** on all future plans — `codex-ok` (product-track code, isolated scripts, docs → delegable to Codex via the existing adapter/CLI path) vs `claude-core` (lab contract surface, guards, statistical machinery — single-head work; generation is cheap there but VERIFICATION is the expensive part and the risk is concentrated); (b) **session model-tiering** — planning/scoping/review panels at the top tier, mechanical `/ce:work` execution sessions on Sonnet, research/fan-out subagents pinned to Haiku via the Agent model override; (c) **sleep-between-screens loop sessions** — the proposer wakes on long scheduled intervals between tier-1 screens instead of holding a live context for the 10h grant (the deterministic loop harness owns the orchestration; main-loop tokens ≈ per-iteration decisions only)
- [ ] ≥1 overnight autonomous session: propose (copy-and-adapt from the two best journaled objectives + the per-field failure catalog — `losing_side` 0.56 is the headroom) → INTENT+commit → tier 0 → tier 1 → RESULT; fresh dev sample per iteration
- [ ] E2 contingency evaluation (pre-registered symptoms: objective plateau across ≥4 consecutive candidates, or promoted deltas concentrated in briefing5-specific logic) — if triggered, stop-and-surface; E2 is supervised content-hash work
- [ ] **Gate**: session terminates inside the envelope; journal complete + bidirectionally reconciled (no orphans either direction); ≥1 promotion candidate reached stop-and-surface OR candidate space documented exhausted for the session

### Phase 4 — REV 4.8 + confirmatory powered run + report

- [ ] REV 4.8 pre-registration: promoted config id + hash + `mechanisms_module_hash` + commit; **three-way decomposition pinned** (r2rbrief reference / re-measured baseline / promoted; mechanism claim = promoted − re-measured only); `graded_correct` named as the gate predicate; cells = **sonnet_ours × {baseline, promoted} FIRST with early-abort rule**, then haiku_ours × {baseline, promoted}; n/k at powered scale from the power table; gates (McNemar threshold, guard tolerances incl. cost coverage, sonnet non-regression bound); caps; ingestion quiescence; dev split (holdout untouched)
- [ ] Powered run (fresh run_id; config-tagged cells; sequential; salvage-effect quantification = baseline-arm rows with non-success subtype + graded answer)
- [ ] Analysis: paired 2×2 + McNemar over `graded_correct`; pooled_ITT + per-field deltas; cost ratio + coverage; results addendum appended to REV 4.8
- [ ] Re-baselining per the pinned rule; round report; plan status → completed; memory updated
- [ ] **Gate (round gate)**: ≥1 promoted mechanism with min_delta over re-measured dev haiku_ours baseline at powered n; sonnet non-regression; three-key attribution on every row; holdout untouched; contract + content hashes byte-identical to round start. (If no candidate promotes in Phase 3, the round closes early with a documented negative + the loop asset — surfaced to the user as a disposition decision, not forced through Phase 4.)

## Alternative Approaches Considered

- **Free-form solver-code evolution**: rejected at scoping — unauditable autonomously; slots preserve the search space that wins (Niklaus: 5 of top-6 mechanisms were deterministic code of this class).
- **Grounding as hard scorer**: stays diagnostic in v2; folding it into the score is the round-4 contract bump.
- **Agent-native verify tool**: rejected in round 2 — muddies lift attribution across arms; interception keeps the mechanism a pure harness property.
- **Unpaired dev screens**: rejected — flip_rate 0.65 makes them infeasible at envelope scale.
- **Per-arm run_ids**: rejected (panel-endorsed) — one run_id makes `stamp_hashes` enforce dataset-fingerprint equality across arms; per-arm runs could silently diverge on a mutating DB, fatal for a paired design.
- **Trace-schema bump for harness attribution**: rejected — three policy keys carry it; the record-level channel stays deferred to the pre-RLVR bump.

## System-Wide Impact

### Interaction graph
`submit_answer` → frame's `intercept_submit` (pure, sync) → accept: append + ack (today's path) | reject: record + feedback → agent continues → accept/exhaustion → `_map_answer` last-accepted (fallback: last-rejected; salvage on non-infra exits) → `grade()` (unchanged) → post-verdict grounding (unchanged) → `build_record` with three-key attributed policy → JSONL. Loop machinery sits outside: launches cells, reads artifacts, writes journal.

### Error & failure propagation
Validator exception → fail-open + sanitized `{"tool": "__mechanism_error__"}` event → row graded normally, excluded from loop metrics as apparatus failure, screen invalidated on any occurrence. Non-infra exception exits salvage closure-state snapshots + run the drift guard. `stamp_hashes` RuntimeError on any hash/fingerprint drift mid-run → fresh run_id. Journal orphans → bidirectional reconcile (ABANDONED entries; iteration numbers never reused).

### State lifecycle risks
INTENT+commit before any evaluation (tier-0-killed candidates stay attributable); two-phase journal + lockfile prevent silent loss and concurrent-session races; `_MODULE_HASH_FILES` growth is a one-way door for old-manifest resume (accepted, documented, structurally enforced). No DB writes anywhere in the loop.

### API surface parity
messages-api backend refuses non-BASELINE configs (hard error, mirroring the existing web-surface backend check) — coherent API without an unexercised parallel interceptor path. MCP/product tools untouched.

### Integration test scenarios
1. Live dev rollout: rejection fires → retry → final answer graded; three policy keys present; trajectory holds rejected submit + feedback.
2. Baseline + candidate in one run_id: arms separate by config hash in pairing; no pooling (C5 regression test).
3. Exhaustion mid-retry (each of the three paths): salvaged answer graded per `graded_correct`; drift guard ran; subtype preserved.
4. Cross-consumer predicate: the same salvaged-correct row is counted identically by loop objective, `instance_outcome`, and `ablation.classify`.
5. Cancellation between append and observation write: salvage still correct.

## Acceptance Criteria

### Functional
- [ ] `HarnessConfig`/`MechanismSpec` with construction-time validation; order-insensitive hash; BASELINE short-circuit; baseline-equivalence suite (scoped) passes
- [ ] Three-key attribution (`harness_config`, `harness_config_hash`, `mechanisms_module_hash`) in every trace row's policy, both arms; config ids+hashes in `manifest.params`
- [ ] Mechanism #1 implements the pinned state table (test per cell); window-coherent partitioning; inputs provably exclude gold/params
- [ ] `graded_correct` unified across all three consumers (cross-consumer test); exhaustion semantics pinned + tested on all three paths
- [ ] Loop runs tier 0 → tier 1 → journal end-to-end; objective is the pinned ITT formula with the no-gaming worked example as a test

### Integrity (non-negotiable)
- [ ] Contract hash == `d5f081af…`, content hash unmoved, at every gate and round end
- [ ] Interceptor frame + fail-open wrapper + feedback guard live in WALLED `harness_frame.py`; `harness_mechanisms.py` contains registry entries only
- [ ] Runtime FORBIDDEN + no-digits on all feedback AND crash-event payloads; numeric feedback hard-fails
- [ ] Pre-flight enforces: session-start byte pins on all walled files; cumulative commit scope ⊆ {`lab/harness_mechanisms.py`, `docs/loops/**`}; contract-hash constant; dataset-fingerprint pin; bank-hash pin; journal-derived counters; lockfile
- [ ] Mechanism-crash rows excluded as apparatus failure in both arms
- [ ] Holdout untouched; no ingestion during sessions (coded via fingerprint pin); INTENT+commit precedes tier 0 for every candidate

### Quality gates
- [ ] Full pytest + ruff green at each phase gate
- [ ] Power/feasibility tables committed before any tier-1 screen; envelope doc committed before any unsupervised session
- [ ] REV 4.8 committed (sha pinned) before the powered run, naming the three-way decomposition and the `graded_correct` predicate; zero-deviation execution or deviations logged

## Success Metrics
Primary: promoted-vs-re-measured-baseline dev haiku_ours all-pass delta ≥ min_delta at powered n, McNemar-significant (the ONLY headline claim). Secondary: pooled_ITT delta (expect `losing_side`-driven); hallucination-bucket shrinkage; sonnet non-regression; salvage effect quantified; cost delta within tolerance (with coverage); loop throughput vs feasibility table.

## Dependencies & Risks

| Risk | Mitigation |
|---|---|
| Correction rate ≪ detection rate | Replay only gates entry; tier 1 measures the real effect cheaply; a journaled negative is a valid Phase-2/3 outcome; Phase-4 early-close disposition surfaced to the user |
| haiku flip noise swamps screens | paired McNemar over `graded_correct` + computed-n + discordant-pair floor from real flip data |
| Loop games the objective | ITT denominators; answer-preserving exhaustion on all exits; guard metrics; walls on the guard code itself (frame is walled) |
| Autonomous session crosses a wall | whitelist enforcement (byte pins + commit scope) — survives the loop's own commits; named likely-crossings in the envelope doc |
| Definitional seams between tiers | one `graded_correct` predicate, cross-consumer tested, named in REV 4.8 |
| Windows sleep corrupts a session | checklist line + dual-clock journal accounting (detection is what protects the science) |
| E2 contingency triggers | pre-registered symptoms; stop-and-surface; supervised content work |

## Future Considerations
Round 4 (RLVR) consumes: matched harness–policy trajectory provenance (per-row `(config_hash, mechanisms_module_hash)` makes round-3 trajectories attributable even without manifests), the promoted config as training harness, and the pre-RLVR contract bump (record-level `criteria_*`, `harness_hash`, possibly scored `grounded`). **Note for the round-4 consumer (panel)**: a promoted pre-submit grounding mechanism post-selects the `grounded` distribution in candidate-arm trajectories — the harness partially enforces the reward channel, compressing its variance; training reads must account for this. Cross-family transfer arrives with E2/holdout at the public-benchmark report. Multi-day standing loop is the envelope's v2.

## Sources & References

### Origin
- **Scope doc**: [docs/scopes/2026-07-03-round3-harness-evolution-loop-scope.md](../scopes/2026-07-03-round3-harness-evolution-loop-scope.md) — four locked decisions carried; all scope open questions resolved herein (C1 scope-from-own-retrieval window-corrected; ITT objective; min_delta procedure; re-baselining; whitelist enforcement; journal = tracked JSONL).

### Internal
- Interception: `lab/solvers.py:1254-1259`; last-submit mapping `:569-585,1354-1356`; policy `:1098-1107`; timeout `:1326`; raised-error path `:1340-1348`; observations→sandbox `:1210,1224`; caps `lab/ablation.py:85-90`; resume prefix `:270`
- Attribution: `lab/trace.py:116`; `lab/manifest.py:25,50-75`
- Replay precedent: `lab/experiments/grounding_sidecar.py`; analysis machinery `lab/experiments/lift_analysis.py:254-345,441,504-541`
- Baselines: `lab/runs/lift_analysis_r2rbrief.json` + `manifest_r2rbrief.json` (haiku_ours 38.3% all-pass, flip 0.65; per-field losing_side 0.56/0.93)
- Guards: `tests/test_lab/test_answer_spec.py:237-247`; `tests/test_lab/test_grounding.py:246-251`; `tests/test_lab/test_sandbox_exec.py:111-117`
- Loop precedent: `autoresearch/program.md`; Round-2R record: `docs/plans/2026-07-02-feat-lab-round2r-compound-eval-grounding-plan.md`, `docs/plans/2026-07-02-rev4.7-round2r-prereg.md`

### External (consumed at scoping)
- Niklaus "Don't Train the Model, Evolve the Harness"; HarnessForge (arXiv 2606.01779); Harvey LAB / applied-compute; Thinking Machines (RLVR recipe, round 4)

## Review Revisions (2026-07-03 three-reviewer panel — all material findings accepted)

**Python review** — BLOCKER: enforcement code (fail-open wrapper, feedback guard) originally lived in the loop-editable module; **fixed** by the walled `harness_frame.py` / registry-only `harness_mechanisms.py` split + whitelist pre-flight. MAJORs folded: subtype-agnostic loop predicate (→ `graded_correct`); `MechanismSpec` JSON-scalar params + canonical-form pin + config_id excluded from hash; window-coherent partition key; `{"tool": ...}` crash-event key + sandbox-leak sanitization (observations.json reaches `run_python`); sync-pure interceptor + append-before-await + snapshot reads; cell-tag charset/hash8/prefix/manifest-params pinning. MINORs: homogeneity claim corrected to no-op; `_comparisons` non-config-aware noted; drift-guard + cost-coverage in salvage paths; baseline-equivalence scoped; `harness_frame` naming.

**Simplicity review** — accepted: reserved `prompt_policy`/`tool_config` slots cut (dead schema in a hashed identity; duplicated `system_prompt_id`); messages-api parity scaffold → hard error on non-BASELINE; standalone `replay.py` folded into `loop_harness.py` (one client; extraction awaits a second); k=2 survivor state → proposer convention over journal; tautological haiku/dev pre-flight asserts cut (whitelist walls the enforcement code itself); Phase-3 sonnet smoke cut → tier-2 sequenced sonnet-first with early-abort (saves one user-synchronous session); powercfg automation → checklist line; `RetryRules` struct → plain int; journal → JSONL; attribution pytest → unit tests + one-time Phase-2 forensic walk; former Phases 0+1 merged under one gate.

**Architecture review** — accepted: per-row `mechanisms_module_hash` in policy (disambiguates re-runs; round-4 insurance); INTENT+commit moved before tier 0 (replay-killed candidates were the unattributable majority); wall enforcement rebuilt as session-start byte pins + cumulative commit-scope allowlist (diff-clean is defeated by the loop's own commits); salvage extended to ALL non-infra exception exits; one shared outcome predicate across loop/lift_analysis/ablation named in REV 4.8; three-way decomposition (r2rbrief reference / re-measured baseline / promoted) with 38% demoted to context; one-run-id paired design endorsed (fingerprint guard spans arms) with charset/arity/instance-reuse caveats folded; bidirectional journal reconcile + ABANDONED entries + pinned crash-resume rule + session lockfile; ingestion wall promoted to code (fingerprint pin); no-resume-old-manifests reclassified as structurally enforced; round-4 `grounded` post-selection note added.
