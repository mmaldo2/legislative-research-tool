# U8B checkpoint-selection algorithm preregistration

Date: 2026-07-17
Status: **PREREGISTERED / NO POOL / NO MODEL OUTCOME**
Parent authority commit: `9e667fe0409c741a7702d27dd02e9cdcc00c38f8`

This append-only record freezes the U8B checkpoint-selection algorithm before
any selection pool is materialized. It authorizes no provider, training, or
inference call and incurs no external cost.

## Candidate pool and source windows

The builder may materialize at most 64 gold-frozen candidates in each of the
11 strata fixed by the U8B finalization authority. This is a cap, not a minimum:
a source-limited stratum such as party switcher may contain fewer candidates.
Briefing, member-summary, covoting, and pairwise candidates use the 117th
Congress House window.

Because the authenticated census found no party switcher fact in that window,
the party-at-vote family uses all completed pre-118 House windows, defined as
bill-linked House sessions whose Congress number is below 118. Candidate facts
must preserve the trained `generate_lift_party_at_vote` construct: exactly one
party span covers the vote date; switcher means that this as-of party differs
from normalized current party and the member has more than one as-of party in
that calendar year. The deterministic hash rule is applied only after those
conditions. No repeated window or seed search is permitted.

Candidate construction must freeze the prompt, structured parameters, gold,
grader, target entities, task-specific event identities, fictional components,
and a hash of the determining evidence before selection. The source and gold
snapshot is a prerequisite for selection; model outcomes are not an input.

## Exposure roles and predicates

Exposure accounting is complete for the explicitly declared, materialized
sources. It does not claim to rule out unrecorded historical exposure. The
declared inputs are authenticated exported training conversations,
manifest-declared local historical JSONL used conservatively for exclusion,
the complete U3 candidate ledger, and the prospectively committed Round-6
intake used for exposure only. Every U3 ledger candidate must be indexed;
Round-6 cases may never enter this selection pool.

An authenticated training target-member overlap is a veto. A member merely
mentioned in a historical evaluation or probe is audit-only and is not a veto.
Exact candidate identity, normalized prompt, same-task semantic entity tuple,
pair-bound gold, ambiguity candidate set, fictional component, applicable
task-specific target event, and refusal target identity overlaps are vetoes.
Family, stratum, split, template/construction class, raw source identity,
model-visible evidence members or events, and canonical target value alone are
audit-only.

## Deterministic selection

Algorithm version: `u8b-selection-hash-min/v1`
Seed: `u8b-selection-v2-2026-07-17`

For each required stratum, reject candidates that hit a veto predicate and
select the SHA-256 minimum eligible candidate using only the algorithm version,
fixed seed, stratum, and candidate ID. The output order is the frozen stratum
order. Candidate IDs must be unique, all offered strata must be expected, and
an empty eligible stratum is a loud failure. Input ordering cannot affect the
result.

This document and the implementation module are hash-bound by
`lab/qualification/specs/u8b_selection_algorithm_prereg.json`. The
preregistration record itself states that the pool has not been generated,
model outcomes have not been observed, provider calls are zero, and cost is
`$0.00`.
