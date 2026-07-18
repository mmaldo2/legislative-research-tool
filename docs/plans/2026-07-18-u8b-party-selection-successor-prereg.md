# U8B party-selection failure correction and successor preregistration

Date: 2026-07-18
Status: **PROSPECTIVE / OUTCOME-BLIND / LOCAL-ONLY**

This is an append-only successor to the selection finalizer frozen at commit
`412f274b9f56fe10a66829cfe39530d5a4a6a3b0`. It does not alter the earlier
preregistration, construction addendum, or their meaning.

## Observed failure and reproducible census

The first post-commit finalizer invocation stopped before atomic output with
`RuntimeError: no eligible candidate for party_at_vote_switcher_answerable`. The
exception was observed but not durably emitted by the program. A separate read-only,
repeatable-read diagnostic census makes the failure reproducible: the superseded
pre-118 constructor offered 538 switcher facts from three members. A000367's 520 facts
and S001177's eight facts were vetoed because those members are authenticated training
targets. M001201's remaining ten facts all had exact normalized-prompt collisions.
Thus zero facts were eligible under the frozen predicates.

The untracked `u8b_checkpoint_selection_v1.zip` and
`u8b_checkpoint_selection_finalized.json` presently in the checkout predate commit
`412f274`; they were produced under superseded prompt/event/evidence logic. They are
stale, excluded from authority, and must not be mistaken for a successful post-commit
run merely because their embedded builder hash matches the later committed bytes.

No model outcome was observed. No provider, model, inference, training, or paid call
was made.

## Frozen successor construction

Only the party-at-vote answerable construction changes. Its source is the bill-linked
Congress 119 House data snapshot through the inclusive cutoff 2026-06-24. Both control
and switcher support come from the 2026 multi-party transition year. The read-only
census contains one transition member, 92 switcher facts, and 72 control facts.

For each member, `snapshot_party` is the unique `person_party_spans.party` whose
half-open span covers the frozen cutoff. It is never `people.party`. For each vote,
`asof_party` is the unique span party covering the vote date. A switcher fact has
`asof_party != snapshot_party`; a control fact has `asof_party == snapshot_party`.
Both kinds require the member to have more than one uniquely resolved as-of party in
2026. Candidate gold and verification bind the raw start/end/party rows for both the
vote-date span and the cutoff span.

All non-party strata retain the prior Congress 117 construction, seed, hash-minimum
selection, prompt wording, and overlap predicates. Party prompt wording also remains
fixed. There is no rewording, reseeding, repeated window search, or predicate tuning
after this successor is committed.

## Corrected event-overlap identity

The task-specific event veto is the canonical composite of template/task, ordered
target member tuple, and event ID. A bare event ID is not a target identity: the same
roll call can legitimately determine different tasks or different members. Exact
prompt, same-task semantic tuple, pair-bound gold, fictional/refusal identity, and
authenticated training-target-member vetoes remain unchanged.

The successor code, this document, the reproducible census results, and the stale-v1
exclusion are committed before candidate generation. Exactly one post-commit local
build is permitted.
