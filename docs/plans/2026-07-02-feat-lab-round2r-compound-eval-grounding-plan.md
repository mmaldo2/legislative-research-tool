---
title: "feat: Round 2R — compound conjunctive eval families (E1) + grounding gate (H1)"
type: feat
status: completed
date: 2026-07-02
origin: docs/scopes/2026-07-02-round2r-compound-eval-grounding-scope.md
supersedes: docs/plans/2026-07-02-feat-lab-grounding-gate-verifiable-reward-plan.md (H1 content carried forward; resequenced)
revised: 2026-07-02 (post three-reviewer panel — Python / simplicity / architecture; see §Review Revisions)
---

# ✨ Round 2R — Compound Conjunctive Eval Families + Grounding Gate

## Overview

Two-track round. **E1**: a compound task family that creates the difficulty headroom both tracks are blocked on — the ours surface is saturated (haiku 120/120, sonnet 118–119/120 in pre45ms/pw), so the harness has nothing to lift and the grounding 2×2 is degenerate by construction. **H1**: the grounding gate (carried from the reviewed 2026-07-02 plan) validated on E1, where its 2×2 is non-degenerate by construction. Plus the **dense per-criterion metric** (analysis-side this round; optimize dense / headline sparse, per Niklaus) and the **dev/holdout seed-space split** (operative before the first dial screen).

Design inputs: Harvey LAB (conjunctive all-pass grading manufactures hardness honestly), Niklaus *Evolve the Harness* (dense-vs-sparse objective; deterministic code mechanisms win; cheap-verifier ⇒ bigger dev set), HarnessForge (provenance for trajectory reuse), Thinking Machines (stratification/interleaving).

## Problem Statement

1. **No headroom**: every existing lift task is solved by the cheapest model on our surface; harness engineering has nothing to push against, the benchmark nothing to discriminate.
2. **No verification signal**: `submit_answer` is terminal; reward is pass/fail vs gold. The dangerous failure (sonnet_web ~85% hallucination buckets) is caught only post-hoc, only because we hold gold. The reserved `grounded` subscore (`scoring.py:20-22`) is inactive.
3. **No split**: dial-tuning E1 is hill-climbing on the task definition; without an operative split it contaminates the eventual holdout.
4. **Coarse reward**: `grade_fields` collapses per-field results to one bool (`graders.py:60-67`). (Both `answer` and `gold` are persisted per-trace, so the dense signal is recoverable — this round computes it analysis-side; record-level channels await their round-3 consumer.)

## Proposed Solution

### T0 — the bulk-evidence tool (prerequisite, product surface)

**Verified gap:** no existing tool exposes (option × tallies × result × motion_text) in bulk — `get_member_voting_record` returns only `(vote_event_id, option)` (`src/api/chat.py:503-528`); per-event `get_vote_event` × ~1,200 events is infeasible under `_MAX_TURNS=20`. E1 is unsolvable on the ours arm without a tool change.

Build a **distinct new tool** `get_member_voting_record_detailed` returning per-record event context `(vote_event_id, option, result, yes_count, no_count, motion_text, vote_date)` in a **compact array encoding** (columnar arrays, not per-record objects — sized in Phase 0 for context *and* trace-at-rest *and* the `observations.json` re-serialization per `run_python` call, `solvers.py:960-978`). A distinct tool name (not an opt-in param) because: (a) `TEMPLATE_TOOLS` provisions names only — no per-template argument pinning exists, and an opt-in flag turns the dev screen into a flag-discovery test (panel finding, both reviewers); (b) the grounding parser's allowlist is keyed by tool name — one name ⇒ one payload shape. Provisioned only to E1 templates; registered in `RESEARCH_TOOLS` (MCP exposure is automatic via the generic router, `src/mcp/server.py:50-89` — add one assert that the MCP-listed schema matches). Standalone product value ([[project_research_tools_beyond_eval]]).

### E1 — Family A: `lift.member_briefing5_118house` (grader `fields`, all-pass)

A per-member briefing of **5 int fields**, each a different predicate over the member's joined `vote_records × vote_events` set (~1,167 records/member, 1,210 bill-linked 118-House events):

| field | predicate | hardness source |
|---|---|---|
| `votes_cast` | count of yea/nay records | easy anchor |
| `losing_side` | (yea ∧ failed-class) ∨ (nay ∧ passed-class) | option×result join |
| `suspension_yea` | yea on suspension-of-rules events | motion_text classification × option |
| `narrow_wins` | winning side with margin ≤ 5 | tally arithmetic × option |
| `pivotal` | flip predicate (below) | full counterfactual (hardest) |

Conjunction does the work: fields individually 70–95% for sonnet put all-pass in the 30–70% band. No tool returns any field directly; the agent must retrieve the joined set (via T0) and synthesize in-context (the validated hardness lever — [[project_condorcet_longloop_negative]]).

**Gold construction (panel: one base row-set, not five SQL aggregates):** a single query returns the member's joined `(option, result, yes_count, no_count, motion_text)` rows — the *same universe the T0 tool serves, identical by construction* — then five small pure-Python predicates compute the fields, each unit-testable against the existing DuckDB window fixtures. Tallies authoritative from `vote_events.yes_count/no_count` (never re-counted from records — `lab/precompute.py:51-91`).

**Pinned operational semantics** (verbatim into prompt + REV 4.7; public terms only):
- Passed-class = result ∈ {`Passed`, `Agreed to`}; failed-class = {`Failed`} — the complete in-window vocabulary (live census 541/159/510; re-run + pinned in Phase 0).
- Suspension detection + supermajority exclusion: `motion_text` pattern list finalized from the Phase-0 census; universe predicate written explicitly as `motion_text IS NOT NULL AND NOT (motion_text ILIKE ANY (...))` (NULL `motion_text` ⇒ excluded, by explicit predicate — not by ILIKE three-valued-logic accident); NULL-`motion_text` row included in DuckDB fixtures. `suspension_yea` uses the same NULL rule.
- **Result↔tally consistency assert** (defense-in-depth for the pattern list): over the post-exclusion universe, assert `(result ∈ passed-class) == (yes_count > no_count)`; violations excluded + logged. NULL-tally events: censused in Phase 0, excluded by pinned rule.
- **Flip predicate** (House tie-fails rule — a real asymmetry, model-carried reasoning): member cast yea/nay (present/not_voting excluded); flip ⟺ `(passed-class ∧ option=yea ∧ yes_count−no_count ≤ 2) ∨ (failed-class ∧ option=nay ∧ no_count−yes_count ≤ 1)`. All four option×result cases verified.

**Shared properties:** public-resolvable prompts (member NAME + congress/chamber + pinned definitions; internal ids only in `inst.params`); party-free. **Refusal twins use fabricated names** with an **absence guard mirroring `_synthetic_refusal_ids`** but using `find_people`'s own token-LIKE predicate (`src/api/chat.py:456-465`) — assert zero matches per fabricated name (substring collisions with real members would break gold; string-equality checks are insufficient). Twins remain generated-not-run (`ablation.py:204`). Registration per the lift pattern + a new test asserting `NUMERIC_FIELDS[tid] == GOLD_KEYS[tid]` for every all-int E1 rung (the P8 str-coercion trap, `solvers.py:106-109`).

**Dial:** rung-per-template (`grade_fields` exact key-set + template-keyed `GOLD_KEYS`/`SUBMIT_SCHEMAS` make per-instance field counts impossible; distinct template_ids are also the provenance mechanism, since `lift_instances.py` is unhashed). **Lazy, serial registration**: build rung 1 (5 fields), screen, register another rung only if the gate fails.

### E1 — Family B: `lift.pivotal_votes_118house` (CONTINGENT — panel inversion)

*"On how many House bill roll-call votes in the 118th Congress would the outcome have flipped if Rep [NAME] had voted the opposite way?"* `{count:int, refused}`, grader `exact_int` (rides the existing coerce path unchanged). Same pinned flip semantics + exclusions as the `pivotal` field.

**Built only if** Family A misses its band after two dial iterations **or** the `pivotal` field must be dropped. Rationale (simplicity reviewer, accepted): B measures the same quantity as A's `pivotal` field with the same gold; once per-field rates are observable, B's marginal information is small — and B is *more* shortcut-vulnerable (tally-shortlist via `list_vote_events` is viable only when pivotal is the sole question; A's other fields force full-set retrieval). Cutting B's default halves the powered run (the plan's largest cost item). Senate and cross-modal bill-text variants remain rejected on data grounds (VP tiebreak unrepresented; Introduced-only text, no vote linkage).

### H1 — grounding gate (carried forward, amendments)

All mechanics from the reviewed plan stand: recompute-from-retrieved-records reconciliation (never gold, no DB at grade time), ours-tool **name-keyed allowlist** parser (web ⇒ `grounded=None`; pinned by a real web fixture), None ≠ 0.0 decision table, post-verdict step in `solve_grade_write` (graders.py byte-identical), `_SCORED_SUBSCORES` allowlist, full test battery (no-gold-leak, results-only, determinism, real fixtures, malformed→None, empty-scope+zero→None, field-granular contradiction, golden-hash, template-coverage, coverage-floor) + failure-shaped-result fixtures (`{"error":...}` strings, SDK `None`/block-lists → non-evidence).

- **Computed-answer semantics (pre-registered):** groundedness = recomputation over retrieved records, never literal-match. `run_python` output is **never evidence** (allowlist = ours domain tools only) — a buggy sandbox script grades `grounded=0.0` (records contradict answer), the wanted miscalculation-catch. `ground_answer` computes per-field internally and exports the **aggregate** (fraction re-derived) — per-field grounded vectors are deferred to round 3 (recomputable from persisted trajectories; no current consumer).
- **Grounded's home:** the aggregate activates the reserved `subscores.grounded` at the freeze (as scope-approved), kept out of the score mean by `_SCORED_SUBSCORES`. No top-level mirror, ever (dual-home hazard). Injection via `dataclasses.replace` at record-build (frozen `Verdict` re-runs its invariants).
- **Gate predicate:** `solver_kind == "agent" and answer_correct is not None and result_subtype not in {"sandbox_infra","agent_infra"}`. (Deterministic solvers are already exempt via `extras=None` — the kind-gate makes the exemption explicit rather than an artifact; empty trajectories yield `None` under the decision table, never 0.0. The subtype check makes "infra rows never reach grounding" an enforced invariant rather than an analysis-side accident, `solvers.py:1309-1314`.)

### Dense per-criterion metric — analysis-side this round (panel revision)

`lab/experiments/lift_analysis.py` (non-frozen) gains per-field decomposition importing `graders._match_field`, with **`None`-before-dispatch**: an omitted field (`coerce` fills `None`, `solvers.py:487-490`) encodes `None` (unanswered), checked *before* `_match_field` (which would return a false `0.0`). REFUSAL/NO_ANSWER/format-fail ⇒ whole-vector `None`. **Pooled criterion pass rate**: numerator strict, denominator = all fields — `None` counts against, so omission is never cheaper than a wrong attempt (pinned in REV 4.7). **Dense↔sparse consistency property test**: `answer_correct == 1.0 ⟺ all fields == 1.0` (ties the decomposition to `grade_fields` exactly). Same code path serves round-1 retro-analysis. `answer_correct` stays the sparse all-pass bit — all keying (`lift_analysis.py:226-227`), buckets, and round-1 comparability untouched. Record-level `criteria_*` fields: **deferred to the round-3 bump**, when the RLVR consumer dictates their shape (everything is deterministically recomputable from persisted `answer`/`gold`/`trajectory` — the architecture's own guarantee).

### Contract-bump strategy — ONE bump, at the freeze; no interim trace fields

Phases 1–3 add **zero fields to traces** and move **zero hashes**. `grounding.py` is built and tested in Phase 1; during dev screens its output is computed by a **non-frozen sidecar script over persisted trajectories** (grounding is a pure function of template/params/answer/trajectory — no harness wiring needed to harden the parser), and the sidecar stamps `sha256(grounding.py)` into its own output (interim provenance). At the **Phase-4 freeze**, one commit: `trace_schema_version → "v2"`, `_CONTRACT_FILES += ("grounding.py",)`, `scoring.py` `_SCORED_SUBSCORES` + subscore activation, `solve_grade_write` wiring, golden-hash update. Guards: a Phase-1 assertion/test that **any record with `trace_schema_version=="v1"` has `subscores.grounded is None`** (converts the one-commit discipline into a checked invariant); `load_run` homogeneity gains `trace_schema_version` (one line, non-frozen), and the grounding-2×2 analysis path requires v2 rows explicitly. Round-1 invariance test compares the **v1 field subset** (readers must not assume whole-line byte equality across the bump). The `stamp_hashes` equality guard lands in Phase 1 (currently silently overwrites, `manifest.py:33-39`) with an idempotent-restamp test.

**Provenance (manifest, not TraceRecord):** manifest params gain `module_hashes = {sha256 of lift_instances.py, grounding.py, solvers.py}` — covers E1 gold SQL (in neither hash today), parser drafts, and rough harness attribution in one dict. TraceRecord-level `harness_hash` deferred to round 3 with the rest of the attribution design (the real harness surface is solvers.py + caps + prompts; define it when the trajectory-reuse consumer exists).

### Dev/holdout split

- Deterministic, seed-independent: local `_split_bucket(salt: str, person_id: str)` in the split-owning non-frozen module (**never touch `generate.py`** — it's in `_CONTENT_FILES`; widening it moves `content_hash` for zero content reason; `_hkey`'s signature doesn't fit anyway). 80/20 dev/holdout, member-keyed ⇒ consistent assignment everywhere.
- **Salt pre-committed at the Phase-1/2 boundary** in a one-paragraph pre-registration addendum (committed doc SHA, referenced by REV 4.7) — **before the first dev screen**, since dial-tuning is hill-climbing on the task definition (panel BLOCKER: a Phase-4 commitment would leave Phases 2–3 under a re-choosable salt). Pathology rule is one pre-registered sentence: *"re-salt iff either side of any family < 25 members; any re-salt is a documented deviation."* Balance inspected only after commitment.
- **Plumbing:** split bound at template-resolve time — `functools.partial(gen, split=...)` on the duck-typed registry object in `ablation._resolve_template` (`ablation.py:37-47`); `prepare_run`'s call signature untouched. Generator kwarg is keyword-only `*, split: Literal["all","dev","holdout"] = ...`; `--split` on non-split-aware templates hard-errors. **E1 templates default to `"dev"`** — `"holdout"`/`"all"` are explicit post-freeze acts, so a forgotten flag cannot leak holdout into a screen.
- **Audit:** primary = tag assertion (dev-tagged manifest ⇒ zero holdout instances among `params["person_id"]`, membership re-derived from the committed salt in the same function); plus a hard-fail on any pre-freeze E1 manifest whose params lack `split=="dev"`. Split recorded in `inst.params["split"]` + manifest params. Refusal twins exempt (generated-not-run).

## Implementation Phases

### Phase 0 — Spikes & censuses (read-only; gate everything) — ✅ COMPLETE (see [findings](2026-07-02-round2r-phase0-findings.md))
- [x] **(a) Tool-result shape capture**: VERIFIED — `get_member_voting_record` returns structured JSON on real round-1 trajectories; failure-shaped + web fixtures captured (`lab/runs/phase0_captures/`).
- [x] **(b) Gold censuses + prototype**: pivotal distribution healthy (median 12, 0.7% zeros — floor passed); result vocab exactly the 3 pinned values; NULLs = 0 in-window (rules kept defensive); **consistency scan caught 7 veto-override events the pattern guesses missed** → finalized exclusion list = `'On Motion to Suspend the Rules%'` (240) + `'Passage, Objections of the President...'` (7); post-exclusion universe 963; Clerk cast-level spot-check 15/15 at margin-critical events (tie-fails verified in data).
- [x] **(c) T0 payload spec + sizing**: compact columnar encoding measured at **35KB / ~8.8k tokens — smaller than the current thin payload (76KB)** with full event context; all three budgets pass; spec pinned in findings.
- [x] **(d) Web-arm exclusion-resolvability probe**: CONFIRMED — `motion_text` is verbatim the Clerk's public `vote-question` field (proven by fetch); exclusion phrased in prompt using the same public strings.
- **Gate: ALL PASS** — distribution ≥ floor; exclusion list finalized; payload fits budgets; parser assumption verified.

### Phase 1 — T0 tool + grounding core + split plumbing (no contract movement, no new trace fields) — ✅ COMPLETE
- [x] `get_member_voting_record_detailed` shipped (handler + pure `_encode_detailed_records` + schema + `RESEARCH_TOOLS` + MCP assert + `TEMPLATE_TOOLS` E1 entry). Real payload: 31.7KB for a full-attendance member — smaller than the thin tool's 76KB.
- [x] `lab/grounding.py`: name-keyed allowlist (thin + detailed shapes), recompute dispatch, full decision table, `grounding_eligible` gate (agent-kind + infra-subtype), `grounded_for_row`; dev-screen sidecar (`lab/experiments/grounding_sidecar.py`) stamping `grounding_code_hash`.
- [x] 19-test battery on GENUINE fixtures (`tests/test_lab/fixtures/grounding/` — captured round-1 steps + direct live-DB handler calls): happy-path 1.0, field-granular contradiction, real-web→None, failure-shaped→non-evidence, empty-scope+zero→None, no-gold-leak (inspect-pinned signature), determinism, v1⇒grounded-None, `_CONTRACT_FILES` golden pin, recomputer/exempt coverage.
- [x] `manifest.stamp_hashes` equality guard (idempotent restamp OK; movement → fresh run_id) + `module_hashes` {lift_instances, grounding, solvers} provenance stamp.
- [x] Split shipped + **salt addendum committed @ `382ad05`** (before any dev screen or balance inspection): member-keyed 80/20, resolve-time `functools.partial` binding, `--split` CLI, resolved-split recorded per template in the manifest, `audit_split` re-derives membership and hard-fails leakage.
- [x] Analysis-side dense channel: `criteria_correct` (None-before-dispatch), `pooled_criterion_rate` (None-counts-against), dense↔sparse property test, `trace_schema_version` in `load_run` homogeneity.
- **Gate: PASSED** — 329 tests green, ruff clean on all touched files, happy-path grounds to float on genuine fixtures, `grading_contract_hash` + `content_hash` byte-identical to the pre-Phase-1 baseline (asserted).

### Phase 2 — Family A build + dev screen — ✅ COMPLETE (rung ACCEPTED with documented deviation)
- [x] Family A built (`7f49833`): five predicates single-sourced in `grounding.py` (gold imports them — zero drift possible); base-rowset gold with STOP-and-surface asserts (vocab drift / NULL tallies / result↔tally consistency); fabricated-NAME twins + token-LIKE guard; all-map registration + `NUMERIC_FIELDS==GOLD_KEYS`; gold==recompute correspondence test on the captured fixture member. 340 tests green; hashes unmoved.
- [x] Dev screen `briefdev0` (n=10, k=1, dev split, agent-sdk): **haiku 10% / sonnet 80% ITT all-pass**; haiku hallucination 50%; both tiers use the intended strategy (find_people → detailed tool → run_python → submit). Pooled criterion rate: haiku 0.73, sonnet 1.00.
- [x] **Definition trace-read CLEAN**: sonnet 8/8 perfect on completions with the same prompt; haiku misses are code bugs, not misreads (captured script hardcoded `result_idx==2`, silently dropping all 159 'Agreed to' events → the systematic ~110-vote losing_side undercount).
- [x] **Grounding live on first contact** (sidecar 2×2 on dev trajectories): all 5 haiku hallucinations UNGROUNDED (own-records recompute contradicts the answer — the miscalculation-catch), all 9 correct answers grounded; coverage 100%.
- **Gate outcome (user-ratified 2026-07-02): rung ACCEPTED with a documented deviation.** haiku ≪ sonnet ✓; per-field spread ✓ (losing_side 5, suspension_yea/narrow_wins/pivotal 1 each); definitions clean ✓; sonnet band [30,70] **failed high** — 80% ITT / **100% conditional** (only losses are 300s timeouts; mean sonnet latency 277s rides the cap). The conditional ceiling is STRUCTURAL: with run_python + the bulk tool, any deterministic predicate set is one correct script away for a strong coder-agent (the covoting lesson resurfacing). Consistent with the RLVR pivot (tier separation is the goal — and it is dramatic). Deviation + rationale carried into REV 4.7; dial iteration declined as low-expected-value; the ours timeout cap (277s mean vs 300s limit) flagged as an as-run-caps decision for REV 4.7.

### Phase 3 — CONTINGENT Family B — NOT TRIGGERED
- Family A's rung was accepted (Phase-2 gate, user-ratified deviation) with `pivotal` intact → the contingency condition never fired. Family B remains fully spec'd as a future option.

### Phase 4 — REV 4.7 freeze → the bump → powered validation run → report — ✅ COMPLETE, ALL GATES PASS
- [x] **REV 4.7 committed @ `ae445115`** (docs/plans/2026-07-02-rev4.7-round2r-prereg.md): definitions verbatim, revised validation gates (honest-error reported-not-required, structural suppression disclosed pre-run), n=20/k=3, 450s cap parity, dev-only, ingestion quiescence.
- [x] **The bump @ `33a2dd8`** (one commit, as pre-declared): v2, `_CONTRACT_FILES += grounding.py`, `_SCORED_SUBSCORES`, `solve_grade_write` wiring, golden updates. New contract `d5f081af…`; `graders.py` byte-identical; **round-1 invariance verified pre-launch**.
- [x] **Powered run `r2rbrief`** (2026-07-03, ~14h, 240 rollouts, no deviations, no resume): homogeneity + split-leakage audits green.
- [x] **Report**: REV 4.7 §8 results addendum. Headline: haiku_ours 38% / sonnet_ours 92% / sonnet_web **5% with 95% confident hallucination** / haiku_web 0% (92% turn-capped). Lift ours−web: haiku +38pp, sonnet **+87pp** at equal-or-lower cost. Dense: haiku 0.811 / sonnet 0.969 / sonnet_web 0.47.
- **Validation gates (per REV 4.7 §6): ALL REQUIRED PASS** — separation P(wrong|g<1)=1.000 [0.904,1.000] vs P(wrong|g=1)=0.000 [0.000,0.047]; 36 hallucinations captured; coverage 100%; tier CIs non-overlapping (0.418 vs 0.932); honest-error 0 (reported, structural); web rows all None (allowlist live). **The gold-free `grounded` reward signal is VALIDATED under pre-registration.**

## Alternative Approaches Considered
- **Measure grounded on existing tasks first** (prior plan's Phase 2): rejected — pre45 data already shows the degenerate outcome.
- **Record-level per-criterion fields now** (`criteria.py`, `criteria_correct`/`criteria_grounded`, TraceRecord `harness_hash`): deferred to round 3 (panel) — every value is deterministically recomputable from persisted `answer`/`gold`/`trajectory`; stamping before the RLVR consumer exists freezes an unvetted encoding. Analysis-side delivery preserves the dense-metric outcome this round.
- **Opt-in `include_event_context` param on the existing tool**: rejected — no per-template argument pinning exists; flag-discovery confounds the ours arm; two payload shapes under one allowlisted name.
- **Family B as a default second family**: inverted to contingency (measures A's `pivotal` field again, more shortcut-vulnerable, doubles the powered run).
- **Per-criterion values as subscores**: impossible-by-design (`score_verdict` means present subscores; fixed TypedDict; `scoring.py:9-12`).
- **Provisional informational trace fields in Phases 1–3**: rejected (panel convergence) — sidecar-over-persisted-trajectories achieves parser hardening with zero interim-provenance/mirror/early-activation hazards.
- **Hash grounding.py in Phase 1**: rejected — parser fixes against real Phase-2 trajectories would force a second contract generation.
- **`run_python` output as grounding evidence**: rejected — self-grounding is vacuous; recomputation catches script bugs instead.
- **Cross-modal bill-text family / Senate pivotal / party-defection**: rejected on data grounds.

## System-Wide Impact
- **Interaction graph**: `solver.solve` → trajectory (new bulk tool results) → `solve_grade_write` → `grade()` (pure, byte-identical) → [post-freeze] gated post-verdict grounding → `dataclasses.replace` → `TraceRecord` → analysis (keying unchanged; dense metrics additive, v2-gated for grounding). Single producer preserved: all three drivers route through `solve_grade_write` (`harness.py:150`, `ablation.py:131`, `batch.py:315`).
- **Product surface**: one new read-only tool; existing tools byte-identical; MCP exposure automatic (`RESEARCH_TOOLS` generic router).
- **Error propagation**: parser except-wrapped → None never 0.0; error-shaped results non-evidence; infra-subtype gate; unknown template → None.
- **State lifecycle**: grade time reads only the in-memory trajectory; JSONL append-only; manifest crash-safe; resume refuses on hash/fingerprint movement.
- **Buckets/keys invariant**: `classify`/`_classify_row` read only the three existing subscores (verified); `_PRICES` covers all three models; dial rungs never mix (template_id keying).

## Acceptance Criteria
### Functional
- [ ] T0 tool live with compact encoding + MCP-schema assert; Family A registered with all guards (twin absence via token-LIKE, `NUMERIC_FIELDS==GOLD_KEYS`, sync test); split operative with committed salt, dev-default, and hard-fail audit.
- [ ] Contract hash moves **exactly once** (Phase-4 commit); `graders.py` byte-identical throughout; v1 rows never carry non-None `grounded` (asserted).
### Difficulty (hard gates)
- [ ] Promoted rung: sonnet+ours all-pass ∈ [30%,70%], haiku < sonnet, per-field spread, definition trace-read clean.
### Signal validation
- [ ] Non-degenerate within-arm 2×2; `P(wrong|ungrounded) ≫ P(wrong|grounded)` non-overlapping Wilson CIs; coverage ≥ floor; tier separation independent of correctness.
### Quality
- [ ] Full battery green (`pytest tests/test_lab/`, `ruff`); golden-hash, template-coverage, resume-guard, idempotent-restamp, dense↔sparse property test all asserted; REV 4.7 + salt addendum committed with doc SHAs before their respective phases.

## Dependencies, Risks & Open Decisions
- **T0 payload size** (top risk): compact encoding is the primary mitigation; Phase 0(c) gates on all three budgets (context / trace-at-rest / observations duplication). The round gates on this tool.
- **Single-family concentration**: with Family B contingent, the round rides on Family A hitting its band; mitigations = 5-field design gives multiple dial axes, B remains fully spec'd as the fallback.
- **Zero/degenerate pivotal distribution**: Phase 0(b) floor; the margin-≤3 event count in the window is the binding scalar; worst case the field is swapped (cheap pre-freeze).
- **Definitional ambiguity**: every pinned definition is a divergence point; the M5 trace-read is the detector; wording iterations stay on dev.
- **Ingestion quiescence**: mid-run ingestion is fatal-by-design; REV 4.7 states the operational rule.
- **Runtime envelope**: 1 rung × 4 cells × n × ≤300s sequential; REV 4.7 pins the budget; opus×ours stays excluded.

## Review Revisions (2026-07-02 panel — Python / simplicity / architecture)
- **BLOCKER fixed:** split salt commitment moved from REV 4.7 (Phase 4) to a committed addendum at the Phase-1/2 boundary — the split must be immutable before the first dial screen.
- **Cut/deferred to round 3:** `criteria.py` + record-level `criteria_correct`/`criteria_grounded` + TraceRecord `harness_hash` (all deterministically recomputable from persisted data; consumers don't exist yet). Dense metric delivered analysis-side. Family B inverted to contingency. Provisional informational trace fields removed entirely (sidecar design).
- **T0 redesigned:** opt-in param → distinct tool name (allowlist alignment, no flag-discovery confound); compact array encoding preferred outright (three-budget sizing).
- **Guards added:** result↔tally consistency assert + NULL-tally census; fabricated-name twin absence via token-LIKE; `NUMERIC_FIELDS==GOLD_KEYS` test; v1⇒grounded-None assertion; `trace_schema_version` in analysis homogeneity; infra-subtype in the grounding gate; E1 `--split` dev-default + hard-fail audit; `_split_bucket` local (never `generate.py` — content-hash).
- **Corrections:** 3VL rationale (NOT ILIKE *drops* NULLs — exclusion now by explicit `IS NOT NULL` predicate); flip-predicate notation (`no_count − yes_count ≤ 1`); kind-gate rationale (belt-and-braces, `extras=None` already exempts); invariance = v1 field *subset*, not whole-line bytes; MCP parity is automatic (verify, don't build); Phase-1 fixture source pinned (direct handler call, synthetic-wrapped).

## Sources & References
### Origin
- **Scope:** [docs/scopes/2026-07-02-round2r-compound-eval-grounding-scope.md](../scopes/2026-07-02-round2r-compound-eval-grounding-scope.md) (per-criterion channel realized analysis-side this round — deliberate panel revision; record-level channels are the round-3 bump).
- **H1 carrier:** [docs/plans/2026-07-02-feat-lab-grounding-gate-verifiable-reward-plan.md](2026-07-02-feat-lab-grounding-gate-verifiable-reward-plan.md) — grounding mechanics + battery carried; its Phase-2 gate resolved by inspection; its contingent task folded into Family A's fields.
### Internal (research-verified this session)
- Verdict/score: `scoring.py:20-22,30-34,37-47,50-60`; graders/dispatch/`_match_field`/`grade_fields`: `graders.py:41-67,79-85,112-148`; trace/hashes: `trace.py:35-36,39-61,101-131,197`; chokepoint: `harness.py:104-106,123,150`.
- Registration: `lift_instances.py:30-31,54-66,69-109,134-143,146-246,250-261`; `solvers.py:98-286,292-299,310-324,469-537,563-581,960-978,1309-1314`; sync test `tests/test_lab/test_lift_instances.py:115-131`.
- Tool gap + find_people predicate: `src/api/chat.py:246-258,406-434,456-465,503-528`; MCP router: `src/mcp/server.py:50-89`; caps: `ablation.py:59-62`; resolve seam: `ablation.py:37-47`; answerable filter: `ablation.py:204`.
- Analysis: `lift_analysis.py:38-42,191-203,210-215,222-227,242-297,324-334,365-378`; manifest: `manifest.py:22,33-39,50-53`; precompute tally lesson: `precompute.py:51-91`.
- DB (live census): result vocab in-window Passed 541 / Agreed to 159 / Failed 510; 451 members; 1,210 events; suspension ≈ 240/1,210; `motion_text` nullable (`src/models/vote.py:18`); bill_texts Introduced-only, no vote linkage.
### External (methods)
- Harvey LAB + initial results; Niklaus *Don't Train the Model, Evolve the Harness*; Meta-Harness; Thinking Machines financial-tasks; HarnessForge arXiv:2606.01779; LangChain verifier-economics.
### Memories
- [[project_condorcet_round2_grounding_scope]], [[project_condorcet_experimental_design]], [[project_condorcet_rlvr_pivot]], [[project_condorcet_longloop_negative]], [[feedback_lab_find_hard_families]], [[project_person_party_spans_gold_integrity]], [[project_research_tools_beyond_eval]].

---

[![Compound Engineered](https://img.shields.io/badge/Compound-Engineered-6366f1)](https://github.com/EveryInc/compound-engineering-plugin) 🤖 Generated with [Claude Code](https://claude.com/claude-code)
