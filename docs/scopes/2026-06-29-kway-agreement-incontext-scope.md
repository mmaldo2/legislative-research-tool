---
date: 2026-06-29
topic: K-way agreement set -- an in-context set-computation frontier-hardness probe
scope-mode: hold
status: approved
---

# Scope: K-way agreement set (in-context set computation)

## Problem
Find a task hard for the FRONTIER (defeats sonnet), targeting the lever the lead-sponsor negative
just isolated: **in-context computation over a large set that the agent CANNOT offload to
independent per-item tool calls** ([[project_condorcet_longloop_negative]]). covoting (2-member
disagreement) proved the in-context set-diff discriminates haiku-vs-sonnet but **sonnet ceilings it**
(8/8, exact even at |gold|=55). The untested regime: the SAME operation at SCALE -- a K-way
intersection across ~16-20 large vote-lists held simultaneously in context. **Frontier-hardness is
UNPROVEN; this slice is gated on a haiku+sonnet screen.**

## In Scope
- Template (generalize covoting to a GROUP): "Across the 119th House roll calls, on which did ALL of
  these members {K names} cast the SAME recorded vote (all yea or all nay)? List the vote_event_ids."
  gold = the SET of events where all K cast a yea/nay AND share one option; grader **`set_match`**.
- **No new tool.** Reuse covoting's member-keyed surface `_MEMBER_TOOLS` = `[find_people,
  get_member_voting_record]`. The agent retrieves K members' records (an EASY offloadable loop --
  not the difficulty) then must compute the K-way intersection-with-equality IN CONTEXT. The
  member-keyed-only surface (NO get_vote_event / event tool) is the load-bearing design choice: it
  makes the intersection non-offloadable (no tool does the K-way join = the answer-in-tool trap).
- **K = 16-20, balanced cross-party** (data: K=16 -> |gold| ~27-38; K=20 ~23-32; K=24 ~19-24 -- the
  gradeable band). Cross-party because same-party all-agree is ~440 (a set_match lottery);
  bipartisan unanimity is rare -> a small exact set. Selection is answer-INDEPENDENT (active floor
  100 + balanced D/R + deterministic seeded sample); |gold| falls out, never a selection criterion.
- Twins (covoting precedent): a nonexistent member in the group -> REFUSE; a naturally all-agree-
  EMPTY group (gold=set()) -> answerable-empty. Drift guard: gold == the K-way intersection of the
  K real `get_member_voting_record` results (mirror `test_gold_equals_two_tool_diff`, generalized).
- **SCREEN-EARLY GATE:** after a minimal generator + seam, run haiku+sonnet (`--backend agent-sdk`,
  `--max-turns 60`). If sonnet struggles on the K-way alignment (gradient) -> finish the frozen
  suite. **If sonnet aces it -> STOP, record** (its in-context set computation is robust even at
  K~20) -- per [[feedback_lab_find_hard_families]].

## Out of Scope
- Any tool that pre-computes the K-way agreement / hands per-event group breakdowns (collapses the
  in-context computation -> the lead-sponsor trap again).
- A COUNT shape (exact_int -- guessable/approximable); the pairwise-matrix "most cohesive pair"
  variant (single-pair answer = guessable by party). New grader. Senate / other congresses (later).

## Key Constraints
- Frozen `grading_contract_hash` UNMOVED (`set_match`, no new grader); `content_hash` moves
  (templates.py); no new product tool (pure lab template, reusing the covoting seam pattern).
- gold = events where all K cast yea/nay and agree; gold == what the K member-records yield when
  intersected (the drift guard). The retrieval loop is EASY by design -- the discriminator is the
  in-context K-way alignment, isolated from retrieval (which the lead-sponsor probe showed is easy).

## Codebase Context
- Mirrors `generate_covoting_disagreement` (lab/templates.py): same roster build (active D/R floor),
  same set_match + twins + drift-guard pattern -- but a K-member group and an ALL-AGREE predicate.
- Seam mirrors covoting in `lab/solvers.py`: SUBMIT_SCHEMAS (`vote_event_ids`), SET_MATCH_FIELD,
  TEMPLATE_TOOLS = `_MEMBER_TOOLS`. `--max-turns` passthrough (PR #47) covers the K-call retrieval.

## Open Questions (for /ce:plan)
1. Fix K (16 = bigger gold/more gradeable vs 20 = harder alignment/smaller gold). Pick one, freeze.
2. Screen design: n, and the go/no-go bar (sonnet exact-set pass < ~0.6 = a gradient worth building;
   sonnet ~aces = stop). Instrument symmetric-difference (off-by-one vs systematic) as for the last.
3. Prompt: names + find_people (covoting precedent) vs hand person_ids (isolate the intersection
   from name resolution). The intersection is the test, not name resolution -> lean person_ids.
4. Group balance/selection: exact D/R split + how to keep |gold| in-band without answer-biasing
   (select by activeness + party only; let |gold| fall out).
