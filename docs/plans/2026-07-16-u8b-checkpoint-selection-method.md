# U8B checkpoint-selection method

Status: **frozen readiness method; selection set not constructed while exposure authority and a
fresh eligible pool are unavailable**

Authority commit: `213a272385b4225b1042e9a1c0976d65a040d356`

## Smallest balanced design

The smallest family-and-stratum-balanced design has 11 cases: one answerable from each of
briefing, member-summary, covoting, pairwise2, party-control, and party-switcher, plus one fresh
substantive refusal twin in each of the five trained families. Seven cases would cover answer
shapes but would not balance refusal/fabrication behavior by family.

Preserve the parent split salt `round2r-condorcet-2026-07-02` and train split salt
`round4-trainsplit-2026-07-05`. A new selection seed may order an already frozen eligible pool;
it is not a split salt and must never be searched repeatedly for acceptable cases.

## Eligibility and disjointness

Before selecting, freeze a complete exposure registry covering retained and rejected training
rows, all historical gates/probes/evaluations, and the full U3/U7 Round-6 population including
held-out and ambiguity candidates. Derive and compare every applicable instance/candidate ID,
family/stratum, member/entity ID, model-visible and supervised-target member ID, vote/event ID,
ordered tuple, canonical unordered pair, template parameter set, real-member tuple, entity tuple,
normalized prompt, canonical target, pair-bound gold, ambiguity candidate set, fictional
component, construction pattern, split assignment, and raw-source identity.

Exclude every exposed match. Partition the remaining pool into the 11 frozen strata and choose
the SHA-256-prefix minimum in each stratum. Freeze the exact cases, prompts, parameters, golds,
grader/refusal rules, all axis hashes, pool hash, rejection ledger, and selection-set hash before
any inference. Historical R4/R5 probe cases and any U3/U7/Round-6 case are ineligible.

## Comparison rule

Evaluate exactly the epoch-1 and epoch-2 checkpoints on the identical frozen cases. Reject a
checkpoint for any refusal/fabrication or format-collapse hard breach; otherwise maximize exact
all-pass count, with an exact tie going to epoch 1. Round-6 outputs never enter selection.

## Current fail-closed boundary

No committed unexposed all-family candidate pool exists. More importantly, the corrected corpus
and rejected-row ledger cannot be reconstructed because the raw Round-5 trace/sidecar bindings
lack pre-existing authentication. Therefore exposure disjointness cannot be proven and no exact
selection cases or hash may be emitted in this preflight. This method authorizes no inference.
