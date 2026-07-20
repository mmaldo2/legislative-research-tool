# U8B Gate 2 successor incident closure

Status: **FAILED / TERMINAL / NO RESUME / NO CERTIFICATION**.

This is an append-only failure record. It does not amend, replace, or rescue the authority at
commit `cdc7ada49bf6a2537e45af72ad7197ba2a125750`, and it does not alter the six-record journal
whose SHA-256 is `815be3e196b4a19498add9f211ce4696084120b4d196e21dc993f68e4d70c05e`.
The sole dispatched identity is not retried or replaced. No row from this stopped execution is
published into a training corpus, run result, or certification statistic.

## Incident disposition

The Claude Agent SDK returned tool-result content in its documented list-of-text-blocks form.
The solver persisted that provider-native shape directly into the canonical message stream,
while the replay evaluator accepted only a string. Replay therefore stopped with
`ReplayError: tool message stream entry is malformed` after the raw episode and cost receipt
were durably journaled.

The evaluator boundary now converts only the SDK-documented union—string, null, or exact text
blocks—into the canonical string form. Unknown, mixed-media, malformed, or lossy shapes raise
a loud apparatus error. The provider-native payload is retained separately for audit. The
same strict normalizer is used by replay-adjacent SFT export code, and live-shape regression
tests cover the boundary.

A local diagnostic normalization of the preserved episode reconstructs its four tool calls
exactly and matches the persisted trajectory. Regrading that normalized copy yields
`error_max_budget`, a failed verdict, and `corpus_admissible=false`. This diagnostic is evidence
about the seam; it is not a published regrade and does not revive position 0.

## Budget-feasibility disposition

The stopped call debited the frozen conservative `$0.40000000` experiment allowance and the
parent retains `$0.40000000`, for a cumulative worst-case liability of `$0.80000000`. The
provider receipt's model-usage fields imply `$0.75453000` of diagnostic compute-equivalent
usage; that number is not substituted for the frozen cash-accounting rule.

More importantly, the `$0.40000000` per-teacher ceiling was not feasible for a schedule whose
closure required every teacher episode to be corpus-admissible. Source-hashed historical
successful teacher rows show 141 of 448 comparable covoting episodes and 242 of 326 comparable
pairwise episodes exceeded that ceiling: 383 of 774 in total. Both original and successor
authority writers now run this evidence-bound feasibility check before building or writing a
new authority. Historical authority loading remains unchanged so the failed authority stays
verifiable.

## Re-entry requirements

No further provider call is authorized. A later paid attempt requires a new append-only design,
a newly committed implementation and authority, a budget/cost policy that passes prospective
feasibility, a schedule whose closure rules tolerate declared model failures without silently
changing the scientific denominator, and fresh user authorization naming its exact scope and
hard cap. U8C and certification remain blocked until that separately authorized run closes.
