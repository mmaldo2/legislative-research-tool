# U8B checkpoint-selection feasibility authority correction

Status: **FROZEN AUTHORITY / NO OUTCOME**. Append-only successor to the committed U8B
finalization authority at `2fc098c0a25d9a28ee31cd133afed2af01da00d3`.

## Feasibility finding

A read-only local census performed after the first authority commit and before any candidate-pool
generation, checkpoint inference, training, or model outcome found 412,513 uniquely party-bound
117th-House member/event facts. All 412,513 are party-control facts under the existing
as-of-party-versus-current-party classification; zero are party-switcher facts. The first
authority's assumption that one 117th-House source could populate every stratum is therefore
infeasible, not merely underpowered.

## Corrected source-window rule

The briefing, member-summary, covoting, and pairwise2 selection families remain fixed to the
117th House. Party-at-vote is inherently cross-congress and uses the complete set of completed
pre-118 House windows. The candidate generator must enumerate that declared population and apply
the already frozen `u8b-selection-v2-2026-07-17` hash-minimum rule after exposure exclusions. It
may not search windows or seeds, and it may not choose a window based on model behavior.

This correction changes no overlap predicate, training target, checkpoint comparison rule, or
selection seed. It authorizes only local deterministic pool construction after this record is
committed. Provider calls, training, inference, Round-6 execution, and spend remain unauthorized.
