---
title: "feat(lab): K-way agreement-set template (in-context set computation, SCREEN-GATED)"
type: feat
status: not-built (5-lens panel recommended against; RLVR pivot 2026-06-29)
date: 2026-06-29
origin: docs/scopes/2026-06-29-kway-agreement-incontext-scope.md
---

# feat(lab): K-way agreement set (in-context set computation, screen-gated)

## Overview
A new auto-graded benchmark template that generalizes `family6.covoting_disagreement` from **2 members
to a GROUP of K~20**, targeting the lever the lead-sponsor negative isolated: **in-context set
computation the agent cannot offload to per-item tool calls** ([[project_condorcet_longloop_negative]]).
Task: *"Across the 119th House roll calls, on which did ALL of these K members cast the SAME recorded
vote (all yea or all nay)? List the vote_event_ids."* gold = the SET of events where all K cast a
yea/nay and share one option; grader **`set_match`** (no new grader). The agent retrieves K members'
records (an EASY offloadable loop) then must compute the **K-way intersection-with-equality across
~20 large vote-lists held in context** — the part no tool does and the model can't decompose.

**No new tool, no new grader.** Reuses `get_member_voting_record` + the covoting seam. **Frontier-
hardness is UNPROVEN; gated on a haiku+sonnet screen.** Honest prior: ~50/50 (covoting K=2 -> sonnet
8/8 exact even at |gold|=55; the open question is whether K~20 alignment breaks that precision) —
genuinely better odds than the lead-sponsor probe, and a negative ("sonnet's in-context set
computation is robust even at K~20") is itself informative.

## Why this is the right shape (vs the lead-sponsor negative)
- Lead-sponsor: the loop (`get_bill_votes` per bill) was offloadable AND the final aggregation was
  trivial (collect non-empty) -> haiku 12/12, no discrimination.
- K-way: retrieval is offloadable too, BUT the final step is a **K-way intersection over large
  in-context lists** — not trivial, not offloadable (no tool joins K members; building one would be
  the answer-in-tool trap). The difficulty is isolated to the in-context computation.

## Key design decisions (resolving the scope's Open Questions)
1. **K = 20, balanced cross-party (10 D + 10 R)** of active 119-House members. Data: K=20 ->
   |gold| ~23-32 (a gradeable set_match band); same-party all-agree ~440 (a lottery) -> cross-party.
   (Alternatives K=16 -> ~27-38, K=24 -> ~19-24.) Freeze K=20.
2. **Hand `Name (person_id X)` for each of the K members; tool surface = `[get_member_voting_record]`
   only** (NO `find_people`). The ids are given -> name resolution is removed (isolates the
   intersection; avoids 119-House name-collision noise the harness would otherwise flag). The agent
   calls `get_member_voting_record(person_id, congress=119, chamber=house)` per member.
3. **Screen** (hardened from the lead-sponsor lessons): haiku + sonnet, `--backend agent-sdk`,
   `--n 12 --seed 42 --max-turns 60`. Exclude any `result_subtype != success` rollout from the
   denominator; instrument per-rollout symmetric-difference (off-by-one vs systematic).
4. **Selection answer-independent**: active D/R house floor (covoting's `_COVOTING_ACTIVE_FLOOR=100`)
   + balanced 10/10 + deterministic seeded sample of groups; |gold| falls out, never a criterion.

## Technical approach

### Gold SQL (psycopg2, in the generator — mirrors covoting's roster + gold pattern)
Roster (reuse covoting's active-D/R-house query). Per sampled group (`ids` = K person_ids):
```sql
SELECT vr.vote_event_id
FROM vote_records vr
JOIN vote_events ve ON ve.id = vr.vote_event_id
JOIN bills b ON b.id = ve.bill_id
JOIN sessions s ON s.id = b.session_id
WHERE vr.person_id = ANY(%s) AND s.identifier = '119' AND ve.chamber = 'house'
  AND vr."option" IN ('yea', 'nay')
GROUP BY vr.vote_event_id
HAVING COUNT(*) = %s AND COUNT(DISTINCT vr."option") = 1   -- all K present (yea/nay) AND one option
```
gold = `{r[0] for r in rows}`. Rests on the `(vote_event_id, person_id)` uniqueness linchpin
(asserted in the covoting test) so `COUNT(*) = K` means all K present.

### Refusal vs answerable-empty (the ∅-vs-refuse discipline, applied)
`get_member_voting_record` returns `{"error": "Member '...' not found..."}` on 0 rows
(`src/api/chat.py:516`). All K answerable members are drawn from the *active* roster -> each returns a
non-empty record. So:
- **refusal twin** = K-1 real active members + 1 SYNTHETIC nonexistent person_id -> that member errors
  -> the group is ill-posed ("all K" undefined) -> REFUSE. `gold=REFUSAL`, `is_refusal=True`.
- **answerable** = K real active members -> all return records -> the agent intersects. A computed-
  empty intersection (no event where all 20 agree) -> `[]` (`gold=set()`), NOT a refusal.
- The prompt states this explicitly (a computed-empty all-agree set means "they never all agreed ->
  return an empty list"; refuse ONLY if a listed member cannot be found), so the shared system
  prompt's "empty tool result -> refuse" maps only to the synthetic-member error.

### Seam (`lab/solvers.py` — in NEITHER hash)
```python
# SUBMIT_SCHEMAS:
"family6.kway_agreement": {            # (final template_id TBD in Phase 1; Family 6 group co-voting)
    "vote_event_ids": {"type": "array", "items": {"type": "string"},
        "description": "The vote_event_ids on which every listed member cast an identical recorded "
        "vote (all yea or all nay), as a list of strings (an empty list if none)."},
    **_REFUSED_FIELD,
},
# SET_MATCH_FIELD: "family6.kway_agreement": "vote_event_ids"
# TEMPLATE_TOOLS:  "family6.kway_agreement": ["get_member_voting_record"]
```
(Submit description avoids the `test_answer_spec` FORBIDDEN tokens — no "same way"/"majority"/
"closest"; "identical" is clean.)

## Implementation phases

### Phase 1: Minimal generator + seam + THE SCREEN (HARD GATE)
- [ ] `TEMPLATE_KWAY_AGREEMENT` + `_kway_prompt` + `generate_kway_agreement(conn, n, seed, precomputed)`
      (screen config: K=20, balanced cross-party, answerable groups only; precomputed unused),
      registry entry, in `lab/templates.py`.
- [ ] Seam in `lab/solvers.py` (SUBMIT_SCHEMAS, SET_MATCH_FIELD, TEMPLATE_TOOLS) — land the registry
      entry + TEMPLATE_TOOLS entry in the SAME commit (`test_agent_seam` enumeration asserts).
- [ ] ruff (ASCII-only, line-length 100) + deterministic self-check
      (`python -m lab.run --template kway_agreement --n 8 --seed 42` -> oracle 8/8, wrong 0/8,
      over-refuse 0/8; confirms generator + seam + set_match + a non-vacuous |gold|).
- [ ] Run the screen (haiku + sonnet, `--backend agent-sdk --n 12 --seed 42 --max-turns 60`).
- [ ] **GATE.** Exclude non-success rollouts; compute exact-set pass rate + symmetric-diff distribution.
- Hash impact: `content_hash` MOVES (templates.py); `grading_contract_hash` UNMOVED; `solvers.py`
  in neither hash. No new tool -> no `test_mcp`/conftest/`_MODELS` edits.

### GATE bar (set_match all-or-nothing; the decision is on SONNET)
| sonnet exact-set pass (success rollouts) | verdict |
|---|---|
| **<= ~0.6** with *systematic* misses (large symmetric-diff, not off-by-one) | **GRADIENT -> Phase 2** (+ opus). |
| **>= ~0.8** (near-exact) | **STOP, record** — sonnet's in-context set computation is robust at K~20. |
| in between / off-by-one-dominated | read traces; consider K=24 (harder alignment) before deciding. |

### Phase 2: CONDITIONAL (gate-positive) — frozen suite + PR
- [ ] Twins: the synthetic-member refusal; an answerable-EMPTY group (construct one — natural empty is
      rare at K=20; e.g. a larger/more-polarized group with gold=set()) with the emit-assert
      `is_refusal == (gold == REFUSAL)`.
- [ ] Frozen tests `tests/test_lab/test_kway_agreement.py` (mirror `test_covoting_disagreement.py`):
      gold predicate (each gold eid: all K present, all yea/nay, one option); the
      `(vote_event_id, person_id)` uniqueness assert; **drift guard** (gold == the K-way intersection
      of K real `get_member_voting_record` results — generalize `test_gold_equals_two_tool_diff`);
      twins; deterministic invariants (oracle/wrong/over-refuse).
- [ ] Full suite + ruff; `test_hashes` split holds; PR (no CHANGELOG/VERSION in repo -> skip).

## Risks
- **Primary risk:** sonnet aces the K-way intersection too (it's strong at exact set ops). Mitigated
  by the cheap gate (no new tool; generator+seam+screen only). A negative is informative + cheap.
- **Retrieval-capacity confound:** 20 `get_member_voting_record` calls + ~20×(records) in context. If
  failures are context/turn truncation, that's an artifact -> the non-success exclusion + trace-read
  (did it retrieve all 20? did it truncate?) guard it, exactly as in the lead-sponsor screen.
- **|gold| stability:** verified ~23-32 at K=20 cross-party; the deterministic self-check is the
  preflight (a vacuous all-empty sample would fail the oracle invariant or RuntimeError on no
  instances).
- **ASCII-only ruff E501 on docstrings** (recurring) — reflow manually.

## Panel synthesis (rev 2 — 5-lens, 2026-06-29) — RECOMMEND DO NOT BUILD
- **Build mechanics SOUND (lens 1 gold, 3 frozen-core, 4 mirror):** gold SQL core correct
  (`COUNT(*)=K AND COUNT(DISTINCT option)=1`, rests on the uniqueness linchpin); `grading_contract_hash`
  unmoved, `content_hash` moves via templates.py only, gate complete. Foldable fixes IF built: lens-1
  P1-a synthetic-refusal-id collision guard (must-fix — covoting had it, plan dropped it); lens-4
  P1.1 the balanced 10D/10R group sampler is NEW logic (the "reuse sample/hash_order" claim is wrong —
  C(197,10)~1e17 can't be enumerated; ~6-line `hash_order`-slice helper instead); P1.2 pseudocode
  omits the `Instance(...)` construction; bind `HAVING COUNT(*)=len(ids)` not a literal; K hardcoded
  (correctly avoids the lead-sponsor dead-kwarg).
- **Discrimination UNDERMINED (lens 2 — decisive):** all-agree is a running fold `S = S ∩ list_i`;
  S collapses to ~25-50 after 2-3 members, so every later step is EASIER than the 2-way covoting
  sonnet already aced exactly -> predicted near-ace (~0.55-0.6). A POSITIVE is uninterpretable: a
  `success` rollout misreading under ~9000-row attention load looks like a reasoning miss but is a
  capacity artifact; gold is shaped by ATTENDANCE (all-K-present), so near-misses may be bookkeeping.
  Underpowered (n=12 minus exclusions ~6-8; a 2%/item slip over 25 items -> 0.6 = the BUILD threshold).
- **Screen UNTRUSTWORTHY as written (lens 5):** the symmetric-diff split the gate needs does NOT exist
  in run.py; the $6 budget cap likely truncates 20-call rollouts -> false "hard"; non-success not
  per-instance-attributable; the "vacuous all-empty" guard does NOT fire (oracle passes ∅-vs-∅).
- **VERDICT:** the decomposition argument is a theory-level negative strong enough to act on before
  building. Third instance of one pattern (covoting ceilinged @ sonnet; lead-sponsor aced; K-way
  predicted ace) -> **in-context set-computation over public roll-call vote records appears to be a
  dead end for FRONTIER discrimination** (every such computation decomposes into sub-ops sonnet
  handles). Consistent with moat-dead. RECOMMEND: do not build; pivot strategy. Decision pending.

## Sources & References
- Origin scope: `docs/scopes/2026-06-29-kway-agreement-incontext-scope.md`.
- Sibling (verbatim this session): `lab/templates.py` `generate_covoting_disagreement` (roster +
  set gold + twins + `_same_party_pair_keys`), `_covoting_refusal`; the covoting seam in
  `lab/solvers.py` (SUBMIT_SCHEMAS ~212, SET_MATCH_FIELD ~225, TEMPLATE_TOOLS ~278 `_MEMBER_TOOLS`);
  `tests/test_lab/test_covoting_disagreement.py` (the drift guard + uniqueness linchpin to generalize).
- Tool: `src/api/chat.py:491` `_tool_get_member_voting_record` (errors on 0 rows = the refusal basis).
- Grader/hash: `lab/graders.py` `set_match`/`REFUSAL`; `lab/trace.py` hash split (templates.py ->
  content_hash; graders.py -> grading_contract_hash). `lab/run.py` `--max-turns` (PR #47).
- Strategy/precedent: [[project_condorcet_longloop_negative]] (the refined lever),
  [[project_condorcet_covoting_discrimination_pending]] (covoting K=2 -> sonnet 8/8 exact),
  [[feedback_lab_find_hard_families]], [[project_condorcet_build_backlog]].
