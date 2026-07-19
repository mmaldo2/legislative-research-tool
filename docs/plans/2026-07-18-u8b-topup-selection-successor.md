# U8B top-up identity selection successor authority

## Status and scope

This is an append-only successor to the failed U8B top-up selection authority at
`lab/qualification/specs/u8b_topup_selection_authority.json`. The parent authority,
its implementation, and its failed one-shot attempt remain unchanged. The retrospective
aggregate failure record is stored at
`lab/qualification/specs/u8b_topup_selection_failure_v1.json` and is explicitly bound by
the successor authority.

The successor is outcome-blind: the failed attempt produced no published identity artifact,
made no provider or model calls, performed no training, and incurred no external cost. The
successor preserves the parent seed, targets, policies, exact overlap vetoes, and hash-minimum
selection rule. It changes only the candidate-universe construction for the two strata that
proved infeasible.

## Complete deterministic universes

For `covoting_crossbody_empty`, the universe is the complete Cartesian product of:

1. every active Democratic or Republican 118th-House member on the pre-existing `dev/train`
   member split, and
2. every active Democratic or Republican 118th-Senate member on that same split whose absence
   from all bill-linked 118th-House vote records is re-proved during materialization.

No support-size cap, alternate seed, or retry is permitted.

For `party_at_vote_refusal`, the universe contains exactly one construction for every real
bill-linked 118th-House member on the pre-existing `dev/train` member split. Members are sorted
by identifier and assigned, in order, the valid-shaped absent event IDs
`us-house-118-2024-7000`, `...-7001`, and so on. The namespace is capped below 8000 and is
therefore disjoint from Round 6's construction, whose numeric suffix always begins at or above
8000. Every generated event ID must be absent from the complete database `vote_events` universe.
These are training-only missing-event refusals and do not reuse the Round 6 twin design.

## Preserved strata and selection

The parent support construction is retained without alteration for:

- `covoting_answerable`
- `pairwise2_answerable`
- `pairwise2_refusal`
- `party_at_vote_control`
- `party_at_vote_switcher`

The parent-generated rows for the two failed strata are discarded and replaced by the complete
universes above. All prior-exposure and selected-evaluation overlap predicates remain hard
vetoes exactly as in the parent authority. Historical member mention alone remains audit-only;
selection-target member overlap remains a hard veto. The original seed and
`u8b-topup-hash-min/v1` key select the requested number from each eligible stratum.

## Ordering and one-shot rule

The successor implementation, this document, and the retrospective failure record are committed
first. The successor authority is generated only afterward and pins that exact implementation
commit and its conservative runtime dependency closure. After the authority is committed, the
identity freeze may be materialized exactly once. Existing freeze outputs cause a hard stop.

The identity freeze authorizes no generation. Provider calls, model calls, training calls, and
external spend remain zero. Gate 2 requires separate explicit authorization.
