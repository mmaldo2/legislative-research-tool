---
title: "feat: Grounding gate — verifiable groundedness reward for the lift harness"
type: feat
status: active
date: 2026-07-02
origin: docs/scopes/2026-07-02-round2-verification-grounding-scope.md
revised: 2026-07-02 (post technical-review — Python / simplicity / architecture panel)
---

# ✨ Grounding Gate — Verifiable Groundedness Reward (Round 2)

## Overview

Round 2 of the harness-lift program. Add a **harness-enforced grounding gate**: after grading, reconcile the agent's submitted answer against the agent's **own retrieved records** (parsed from its trajectory), never against gold, with no DB call at grade time. This activates the reserved-but-inactive `grounded` subscore (`scoring.py:20`, hardwired `None` today) as a **verifiable, decomposed reward signal**, and proves it separates the target failure mode — *confident hallucination* — from honest error.

Round 2 **generates and validates** the signal (proves it carries information beyond `answer_correct`). RL that consumes it is **round 3, out of scope**. Mirrors Harvey's shipped *"stop hooks that validate deliverables before a run ends"* + grounding-to-source reward (see scope doc for the 7-source synthesis).

> **Review note (2026-07-02):** this plan was revised after a three-reviewer panel (Python-quality, simplicity/YAGNI, architecture-integrity). The material corrections — the `web=None` mechanism, the unverified-JSON risk, the `--resume` contract-bump footgun, the grade-path seam, and the scope cuts (contingent new task; deferred split + opus×ours) — are folded in below and summarized in **§Review Revisions**.

## Problem Statement

The lift harness has **no verification step**. `submit_answer` is terminal (`solvers.py:241,1306`); no re-grounding, no confidence beyond binary `refused`, reward is pass/fail only (`trace.py:101`). Round 1 proved the dangerous web-surface failure is **confident hallucination** (sonnet_web: 98% completion, ~10–16% correct). We detect it only *post-hoc* via `answer_correct`, and only because we hold gold. We have **no in-harness, gold-free signal** that catches "the answer is not supported by what the agent actually retrieved" — the signal RLVR needs. The `grounded` subscore was pre-wired for exactly this (`scoring.py:20-22`, `graders.py:136`).

## Proposed Solution

**The four-quadrant grounding signal.** For an *eligible* rollout (answerable ∧ attempted ∧ format-valid — precisely the rows where `answer_correct is not None`), recompute the answer's aggregate from the agent's retrieved records (scope-filtered to `inst.params`, parsed from captured tool-result payloads), and set `grounded` = fraction of answer fields that re-derive:

| | `answer_correct = 1` | `answer_correct = 0` |
|---|---|---|
| **`grounded = 1`** | ideal — computed correctly over what it pulled | **honest error** — faithful compute over incomplete/wrong retrieval |
| **`grounded = 0`** | lucky/parametric — right answer, not derivable from evidence | **confident hallucination** — the target failure mode |
| **`grounded = None`** | can't verify — no recognized `ours`-tool records in the trajectory (web surface; compute-only-in-`run_python`; ineligible row) |

**Critical: `None` ("cannot reconcile") and `0.0` ("records retrieved and they *contradict* the answer") are first-class-different.** Conflating them manufactures false 0s (penalizing faithful agents) or false Nones (letting hallucinators escape).

**Why `grounded=None` on the web surface (corrected mechanism).** *Not* because web results are `None` — `fetch_url` records the **full fetched body** as `result` (`solvers.py:690`) and `WebSearch` results are backfilled with `b.content` (`solvers.py:1261,1269`). `grounded=None` on web falls out because `records_from_trajectory` is an **explicit allowlist of `ours`-surface domain-tool names** (`get_member_voting_record`, `get_vote_event`, `get_bill_votes`) that are **never provisioned on the web surface**. The allowlist — not a `result:None` shape — is the invariant, and the test must pin it against a **real web trajectory fixture** (non-`None` body → still `None`).

**Side-channel, not folded.** `grounded` is exported first-class in `subscores`, but **excluded from the `score_verdict` mean** for round 2, so round-1 accuracy stays identical-basis. Verified safe *and required*: `lift_analysis` keys correctness only on `answer_correct` + `result_subtype=="success"` (`lift_analysis.py:226-227`) and never reads `score`/`passed`; and `Verdict.__post_init__` asserts `passed == (score == 1.0)` (`scoring.py:47`), so folding a float `grounded` into the mean would silently flip `passed` on every honest-error row.

## Technical Approach

### Architecture — the grade path (grounding computed OUTSIDE the pure grader)

```mermaid
flowchart LR
    A["solver.solve(inst)"] -->|"answer + trace_extras{trajectory}"| B["solve_grade_write<br/>(harness.py:100)"]
    B --> C["grade(grader, gold, answer, is_refusal)<br/>(graders.py — BYTE-IDENTICAL, still pure)"]
    C --> V["Verdict{grounded=None}"]
    B -->|"if extras and answer_correct is not None"| G["ground_answer(template_id, params, answer,<br/>records_from_trajectory(trajectory))<br/>(grounding.py — NEW, hashed)"]
    G -->|"dataclasses.replace(verdict, subscores{...grounded})"| V2["Verdict{grounded: float|None}"]
    V2 --> W["write_trace → TraceRecord (v2)"]
```

`ground_answer` takes `(template_id, params, answer, records)` — **never `gold`, never `grader`** — so it does not belong inside the pure grader. Compute it as a **post-verdict step in `solve_grade_write`** (`harness.py:105`), gated on `answer_correct is not None` (the exact "eligible to ground" predicate — non-None iff answerable ∧ attempted ∧ format-valid ∧ decision==1, per `graders.py:128,131` — which auto-excludes refusal / over-refusal / format-fail / NO_ANSWER with no new branching):

```python
# lab/harness.py  (unhashed plumbing — hash-invisible)
verdict = grade(inst.grader, inst.gold, answer, is_refusal=inst.is_refusal)
if extras and verdict.subscores["answer_correct"] is not None:
    g = ground_answer(inst.template_id, inst.params, answer,
                      records_from_trajectory(extras.get("trajectory") or []))
    verdict = dataclasses.replace(verdict, subscores={**verdict.subscores, "grounded": g})
```

Consequences (all positive): `graders.py` stays **byte-identical** (grader stays a pure predicate, still dispatched purely by grader-name), the single-producer chokepoint is preserved (`solve_grade_write` remains the only `TraceRecord` producer), and the contract-hash move is attributable purely to `scoring.py` + the new `grounding.py` — a clean audit story.

### `lab/grounding.py` (NEW — added to `_CONTRACT_FILES`)

Reconciliation *is* a grading rule → its bytes belong under `grading_contract_hash`. Add `"grounding.py"` to `_CONTRACT_FILES` (`trace.py:35`).

```python
# lab/grounding.py  (hashed)
_OURS_TOOL_PARSERS = {          # EXPLICIT ALLOWLIST — ours-surface tools only.
    "get_member_voting_record": _parse_member_record,   # -> [{rollcall_id, person_id, option}]
    "get_vote_event": _parse_vote_event,                # -> [{rollcall_id, person_id, option}, result]
    "get_bill_votes": _parse_bill_votes,
}

def records_from_trajectory(trajectory) -> list[dict]:
    """Union of recognized OURS-tool RESULTS only (never `arguments` — agent-asserted).
    Payload parse wrapped `except (json.JSONDecodeError, TypeError, ValueError)` (web bodies are
    str, builtin results are list/None — TypeError, not JSONDecodeError). Unparseable/unknown-tool
    -> dropped. Dedupe into a dict keyed (rollcall_id, person_id): last-write-wins (deterministic);
    records missing a key component are dropped (.get, never KeyError), never counted as contradictions."""

def ground_answer(template_id, params, answer, records) -> float | None:
    """PURE dispatch table on template_id with a hard default `return None` (unknown task never
    raises, never 0.0). Scope-filter records to params (person_id + congress + chamber), recompute
    the answer aggregate, return the fraction of answer fields that re-derive — using
    graders._match_field(recomputed, answer[k]) (the SAME equality the grader uses vs gold; no
    second `==`). NONE if: no recognized scoped records (incl. empty-set + numeric-zero answer —
    never 1.0); wrong-member retrieval (empty scoped set). 0.0 if: records present but contradict."""
```

**None / 0.0 / float decision table:**

| Trajectory situation | `grounded` | Why |
|---|---|---|
| Web surface (only `fetch_url`/`WebSearch` in trajectory) | `None` | no allowlisted `ours` tool → parser recognizes nothing |
| Ours, computed only in `run_python`, no per-record tool results | `None` | nothing to reconcile |
| Ours, scoped records retrieved, recompute == answer | `1.0` | grounded |
| Ours, scoped records retrieved, recompute ≠ answer | `0.0` | contradicted → hallucination/miscalc |
| Ours, **empty** scoped records + numeric-zero answer | `None` | never `1.0` — the spurious-credit trap |
| Wrong-member retrieval (name→wrong `person_id`) | `None` | empty scoped set; unverifiable against intended scope (see §P6 semantic) |
| Ineligible row (refusal / NO_ANSWER / format-fail / infra) | `None` | `answer_correct is None` → grounding never invoked |
| Malformed / unparseable results only | `None` | parser drops per-record; wrap yields None, never a false 0.0 |

### Frozen-contract bump (deliberate, surgical)

- **`graders.py`: no edit** (byte-identical — grounding is computed in the harness, not the grader).
- **`scoring.py`**: replace the `score_verdict` comprehension's implicit inclusion with an explicit allowlist — `_SCORED_SUBSCORES = ("decision_correct", "answer_correct")` and `present = [s[k] for k in _SCORED_SUBSCORES if s[k] is not None]`. Self-documents *why* `grounded` is out (diagnostic in v2, not scored); round-3 "fold it in" is a one-line tuple edit. Update docstring.
- **`trace.py`**: `trace_schema_version` `"v1" → "v2"`; `_CONTRACT_FILES += ("grounding.py",)`; document the bump in a comment.
- **`harness.py`**: the post-verdict grounding step above (hash-invisible).
- **`grading_contract_hash` MOVES** via `scoring.py` + `grounding.py` bytes — the point. `lift_analysis` asserts row-level hash-homogeneity (`lift_analysis.py:191-203`), so v1/v2 can't be mixed *at analysis time*.
- **`--resume` guard (round-2 footgun — architecture P4):** `manifest.stamp_hashes` (`manifest.py:33-39`) currently overwrites the stored hash with **no equality check**, so resuming a v1 manifest after the bump silently mixes v1 cells with v2 cells and fails only at analysis, after burning budget. Fix: make `stamp_hashes` **assert** the incoming ctx hash equals any already-stored hash (turn the "idempotent" docstring into an enforced precondition), and/or have `run_matrix`'s resume branch refuse when `grading_contract_hash()` has moved since the manifest was created ("contract moved — start a fresh run-id"). Fail-fast at launch, not late at analysis.

### The new hallucination-provoking task — `lift.member_losing_votes_118house` *(CONTINGENT — see Phase 3)*

*"In the 118th House, on how many bill roll-call votes did Rep [NAME] vote on the **losing side** — yea on a motion that failed, or nay on one that passed?"* Answer: an integer.

- **Party-free by design** — sidesteps the known `person_party_spans` as-of gold bug ([[project_person_party_spans_gold_integrity]]) that a defection task would inherit. (Defection is a documented *future* variant gated on that fix.)
- **Hallucination lever** ([[project_condorcet_longloop_negative]]): in-context synthesis over a large retrieved set, not call count (a 30–45-call loop is NOT hard — haiku 12/12). No tool returns the losing-side count directly; the agent must retrieve the member's full record **and** each event's result, then join hundreds of positions. A plausible wrong shortcut exists (count the member's nays; count failed motions attended).
- **Public-resolvable:** prompt carries the member **name** + congress/chamber (agent never sees `person_id`); `inst.params={person_id, congress, chamber}` are internal scope keys for gold + reconciliation only. Operational definition (present/not-voting excluded; ties handled) pinned in the prompt so the web arm isn't scored wrong for a defensible alternate.
- **Gold:** trusted SQL — `count((option=yea ∧ result=failed) ∨ (option=nay ∧ result=passed))` over bill-linked 118-House records; grader `exact_int`; refusal twins via `_synthetic_refusal_ids`; register in the four solver maps (`solvers.py:292-299`); submit schema `{count:int, refused}`.
- **Grounded-reconcilable** from `get_member_voting_record` ∪ `get_vote_event`/`get_bill_votes` (result field).

### Analysis extension — `lab/experiments/lift_analysis.py` (non-frozen)

- `_rep_grounded(row)` mirroring `_rep_correct` (`lift_analysis.py:226`); per-instance `grounded` aggregate.
- `build_2x2_within(outcomes, "grounded", "cond_correct")` — the within-arm 2×2 (the validation gate); reuses `build_2x2`.
- `P(wrong | ungrounded)` vs `P(wrong | grounded)` with Wilson CIs (reuse `wilson`, `:57`) — cheap; the 2×2 restated as rates.
- **grounded coverage rate** (non-None fraction) reported *and asserted* against a floor, so a mostly-`None` column can't pass as validated (and inflated-`None` from wrong-member retrieval is visible — §P6).
- **Cut:** the `_classify_row` hallucination-bucket split (the 2×2 already separates those quadrants — YAGNI).

### Implementation Phases

#### Phase 0 — Prerequisite spike (verify the parser's core assumption)
- [ ] Capture a **real** `get_member_voting_record` + `get_vote_event` result string from a live/replayed ours trajectory; confirm it is structured, `json.loads`-able JSON (not prose / not pre-truncated). If it is prose, STOP and redesign the parser (or add a structured-result channel) before Phase 1. This is the single assumption that, if wrong, collapses the signal silently to all-`None`.

#### Phase 1 — Grounding core (frozen-contract v2)
- [ ] `lab/grounding.py`: explicit-allowlist `records_from_trajectory` (results-only, broadened `except`, dict-keyed dedupe, drop-keyless) + pure-dispatch `ground_answer` (`None` default, `_match_field` reuse, decision table).
- [ ] `scoring.py` `_SCORED_SUBSCORES` tuple + docstring; `trace.py` `v2` + `_CONTRACT_FILES += grounding.py`; `harness.py` post-verdict step; `manifest.stamp_hashes` resume-guard.
- [ ] **Required tests** (`tests/test_lab/test_grounding.py`):
  - **positive:** happy-path grounds to a **float** over a realistic ours trajectory (catches all-`None` collapse); a **real captured-result fixture** (pins field-names to reality); a **composite `fields`** (member_summary) case exercising `_match_field` reuse.
  - **negative/invariance:** no-gold-leak (corrupt `inst.gold` → identical grounded); results-only (corrupt `arguments` → identical); determinism (grade twice byte-identical); **real web fixture** (non-`None` `fetch_url` body + `WebSearch` block → `None`); malformed → `None`-not-0.0; empty-scoped + zero-answer → `None`-not-1.0; field-granular contradiction (present-but-unsupported field = 0, distinct from absent field).
  - **contract:** golden test pinning `_CONTRACT_FILES`/`_CONTENT_FILES` literals **and** `grading_contract_hash()` digest (any file-set or byte change forces a deliberate golden update — closes the unhashed-`_CONTRACT_FILES` meta-gap); `v2 ⇒ build path can emit a non-None grounded`; every registered lift template has a parser or is on an explicit `GROUNDING_EXEMPT` list; coverage-floor assertion.
- [ ] Confirm `grading_contract_hash` moves; `graders.py` byte-identical; deterministic-solver records unchanged (`grounded` stays None).
- **Gate:** all tests green; happy-path yields float; round-1 traces still analyzable.

#### Phase 2 — Measure `grounded` on the EXISTING tasks (cheap; decides Phase 3)
- [ ] Pre-register **REV 4.7** (freeze parser + reconciliation definition + validation gate BEFORE inspecting traces — this *is* the round-2 anti-overfitting device, replacing a dev/holdout split).
- [ ] Small screen: haiku+sonnet × `ours` on existing `member_summary`/`pairwise` (trajectories already exist from round 1). Compute the within-arm 2×2 + coverage. **Look at it.**
- **Decision gate:** if the 2×2 is **non-degenerate** (both off-diagonal cells materially non-zero) → signal validates on existing tasks; Phase 3 not needed. If **degenerate** (ours too easy on-surface — grounded≡1, expected from round-1's ~98–100% ours accuracy) → build the new task.

#### Phase 3 — Contingent hallucination-provoking task (only if Phase 2 degenerate)
- [ ] `lift.member_losing_votes_118house` (gold SQL, public prompt, refusal twins, 4-map registration, `GROUNDING_EXEMPT`-checked parser).
- [ ] Gold-integrity: Clerk **cast-level** spot-check (reuse `lift_roster_spotcheck`) — options-per-member, not just counts; confirm party-free.
- [ ] Screen haiku+sonnet × ours → confirm it provokes ours-surface hallucination (non-degenerate 2×2). If haiku aces it → iterate (larger set / harder join) — **hard gate** ([[feedback_lab_find_hard_families]]).

#### Phase 4 — Signal-validation report
- [ ] Report the within-arm 2×2, coverage rate, and `P(wrong|ungrounded)` vs `P(wrong|grounded)` against the acceptance gate. Confirm round-1 headline invariance (answer_correct axis). Scale to a larger screen only if warranted.

## Alternative Approaches Considered
- **Compute grounding inside `grade()`** (thread `params`/`trajectory` into the grader) — rejected: pollutes the pure-predicate contract and moves `graders.py`'s hash; the harness-level post-verdict step is cleaner (graders stays byte-identical).
- **Fold reconciliation into `graders.py`** (simplicity reviewer, avoid a new file) — rejected: it would make `graders.py` impure *and* move its hash; a separate hashed `grounding.py` keeps the audit clean. Anti-cheat is satisfied either way (both are in `_CONTRACT_FILES`).
- **Fold `grounded` into the `score` mean** — deferred to round-3 RL (would re-baseline `passed`; unnecessary since `lift_analysis` never reads `score`).
- **Party-defection as the new task** — rejected as primary (buggy as-of party gold); future variant.
- **Held-out dev/holdout split in round 2** — deferred: pre-registration (freeze-before-look) is the correct round-2 device; a split first pays off under round-3 tuning.
- **`opus×ours` cell in round 2** — deferred: credit cost, and it would *auto-pair* in `_comparisons` (`lift_analysis.py:365`) with no "unpaired" knob in code; frontier-lift is a round-3 question.
- **Agent-native `verify_answer` tool / Fireworks advisor / LLM-as-judge** — rejected/deferred per scope doc.

## System-Wide Impact
- **Interaction graph:** `solver.solve` → `trace_extras{trajectory}` → `solve_grade_write` → `grade()` (pure) → post-verdict `ground_answer` (allowlist parse, scope-filter, `_match_field` recompute) → `dataclasses.replace` → `TraceRecord(v2)` → `lift_analysis` (hash-homogeneity). Deterministic solvers: `extras=None` → grounding skipped → `grounded=None`, records unchanged.
- **Error propagation:** parser wrapped `except (JSONDecodeError, TypeError, ValueError)` → `None`, never 0.0. Ineligible/infra rows never reach grounding (`answer_correct is None`). Unknown `template_id` → `None` default (never raises).
- **State lifecycle:** grade time is read-only over the in-memory trajectory; no DB (connection closed in `prepare_run`, `harness.py:115-125`), no gold (no-gold-leak test), no writes but the append-only JSONL.
- **API parity:** both backends build the same `observations` list (`solvers.py:1139,1327`); `run()`/`run_matrix`/`batch.py` share the one chokepoint.
- **New contract axis:** `ground_answer` introduces **template-id dispatch** into the hashed layer (a *second* frozen axis beside grader-name). Kept safe by the pure-table + `None` default + the `GROUNDING_EXEMPT` coverage test, so the frozen surface grows per-task only deliberately.

## Acceptance Criteria
### Functional
- [ ] `grounded` a float on eligible ours rows; `None` everywhere the decision table says; round-1 parity/lift numbers unchanged on `answer_correct` (invariance regression).
### Signal-validation gate (defeats by-construction circularity)
- [ ] **Non-degenerate 2×2:** both `grounded0/correct0` (hallucination) **and** `grounded1/correct0` (honest error) cells materially non-zero. If both ≈ 0, grounded is a redundant proxy → **NOT validated** (report raw counts as the gate).
- [ ] `P(wrong|ungrounded) ≫ P(wrong|grounded)`, Wilson CIs non-overlapping — predictive but not perfect.
- [ ] grounded-rate separates haiku vs sonnet independent of `answer_correct`.
- [ ] **Coverage rate reported + asserted ≥ floor** (guards mostly-`None`; makes wrong-member-`None` inflation visible — §P6).
### Quality gates
- [ ] Happy-path-float, real-fixture, real-web-fixture, no-gold-leak, results-only, determinism, golden-hash, template-coverage — all asserted. `pytest tests/test_lab/` + `ruff` green. Resume-guard enforced.

## Dependencies, Risks & Semantics
- **Parser assumption (highest risk):** domain-tool `result` must be structured JSON — **Phase 0 verifies before build**; broadened `except` + real-fixture + happy-path-float tests pin it. Product `execute_tool` is typed only `-> str` (`solvers.py:310`).
- **§P6 name-resolution semantic:** scope-filtering by the gold `person_id` routes a **wrong-member retrieval** to `grounded=None` (empty scoped set), *not* `0.0` — so `grounded=0` catches "computed wrong over the right member," while name-resolution errors inflate the `None` column. Named here so the coverage-rate reading accounts for it.
- **Round-1 baseline:** trajectory capture carries tool **results** (confirmed, `solvers.py:572-579`) — no capture work needed. Party-free task avoids the open `person_party_spans` bug. Clerk reconciliation harness reused. Branches from main @ a1ea585 (PR #54).

## Review Revisions (2026-07-02 panel)
- **Corrected** the `web=None` mechanism (allowlist, not `result:None`; `fetch_url` body at `solvers.py:690`, `WebSearch` backfill at `:1269`) + its test.
- **Moved** grounding out of `grade()` into a post-verdict `solve_grade_write` step (graders.py byte-identical); `_SCORED_SUBSCORES` tuple; `_match_field` reuse; dedupe/except specifics.
- **Added** Phase 0 JSON-shape spike, happy-path-float + real-fixture tests, golden-hash + template-coverage + resume-guard.
- **Cut/deferred to round 3:** held-out split (pre-reg covers it), `opus×ours` cell (auto-pairs + credit), `_classify_row` bucket split.
- **Made the new task contingent** on the existing-task 2×2 being degenerate (measure cheap first).

## Sources & References
### Origin
- **Scope:** [docs/scopes/2026-07-02-round2-verification-grounding-scope.md](../scopes/2026-07-02-round2-verification-grounding-scope.md) — grounding-gate spine; signal-generation boundary; 7-source synthesis.
### Internal references
- Grade path / chokepoint: `harness.py:94-107`; grader purity: `graders.py:1-12,47-57,112-148`; score formula: `scoring.py:50-60`; reserved socket: `scoring.py:20-22`, `graders.py:136`.
- Trajectory capture + web result shapes: `solvers.py:572-579,690,960-978,1109-1114,1261,1269,1327`.
- Analysis keying / auto-pairing / homogeneity: `lift_analysis.py:191-203,226-227,265-284,365-378`.
- Hash discipline: `trace.py:34-61`; resume/stamp: `manifest.py:33-39`, `ablation.py:273`.
- New-task mirrors: `lift_instances.py:54-123,146-237`; `templates.py:563-717`.
### Related work
- Round 1: PR #54 (merged, main @ a1ea585). Memory: [[project_condorcet_round2_grounding_scope]], [[project_condorcet_experimental_design]], [[project_condorcet_rlvr_pivot]], [[project_condorcet_longloop_negative]], [[project_person_party_spans_gold_integrity]], [[feedback_lab_find_hard_families]].

---

[![Compound Engineered](https://img.shields.io/badge/Compound-Engineered-6366f1)](https://github.com/EveryInc/compound-engineering-plugin) 🤖 Generated with [Claude Code](https://claude.com/claude-code)
