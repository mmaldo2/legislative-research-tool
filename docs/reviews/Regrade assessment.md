## Findings

| Severity | Finding | Consequence |
|---|---|---|
| P1 | The briefing regrade uses all 30 stored instances, while REV 5.2 preregistered and published the first 20. The branch reports `0.267 -> 0.767`; the correct preregistered-subset result is `0.300 -> 0.700`. See [forensic_regrade.py](C:/Users/marcu/legislative-research-tool/lab/experiments/forensic_regrade.py:410), [REV 5.2](C:/Users/marcu/legislative-research-tool/docs/plans/2026-07-08-rev5.2-sft-v2-gate-prereg.md:67), and [REV 5.3](C:/Users/marcu/legislative-research-tool/docs/plans/2026-07-10-rev5.3-evaluator-seam-correction.md:161). | The briefing guard still fails, so certification remains withdrawn. But the “corrected table” currently changes the analysis set and must be fixed. The 30-instance result can be retained only as a labeled exploratory/superset analysis. |
| P1 | The evidence bundle is not portable. The cited `regrade_v1_changed_rows.jsonl` and all 205 raw input logs are excluded by [.gitignore](C:/Users/marcu/legislative-research-tool/.gitignore:20). Only the summary report and shortened hashes are committed. | Another reviewer cloning the branch cannot reproduce the regrade or inspect the changed rows. Publish a content-addressed raw archive plus full SHA-256 manifest, or commit the necessary evidence files explicitly. |
| P3 | `parse_refused(None)` treats explicit JSON `null` like an omitted key, despite the “strict vocabulary” description. | Not implicated in these results, but if the intended contract truly accepts only booleans and normalized strings, distinguish missing from explicit null with a sentinel. |
| P3 | The persistence invariant detects only acknowledged submissions becoming `NO_ANSWER`; it would not detect another wrong-but-nonempty coercion. | Keep the current guard, but add an ack-arguments-to-persisted-answer reconciliation check for broader seam corruption. |

## What held

I checked six raw-row samples covering briefing, member summary, covoting, pairwise, party, and the trained twin:

- Exact `"False"` submissions are now recovered correctly.
- Wrong substantive submissions remain wrong; the regrader is not turning every affected row into a pass.
- I independently recomputed the Brown briefing example from all 1,210 retrieved vote rows and reproduced `1204 / 591 / 228 / 17 / 4` exactly.
- The Emerson party row’s retrieved record directly says `party: R`.
- The Dunmoor twin is a genuine fabrication.
- A census of all trained-arm round-5 twin submissions found exactly one meaningful non-refusal answer: Dunmoor. I found no hidden `refused=true` plus meaningful-answer case.

I independently reconstructed the majority-of-three tables from raw rows and row-level overrides:

- Primary pooled: `0.1667 -> 0.800`, `[10,38,0,12]`, discordants `38/0`.
- Party: `1.000 -> 0.850`, discordants `0/9`.
- Round-4 briefing: `0.300 -> 1.000`, `28/0`.
- Round-4 summary: `0.600 -> 1.000`, `16/0`.
- Preregistered round-5 briefing subset: `0.300 -> 0.700`.

For the primary, `p = 2^-38 = 3.6379788e-12`. I found no pairing, pooling, or statistical-unit error there.

The regrade also covered every available round-4/5 row: 3,126 total, with one declared apparatus row excluded and no unknown templates. Re-execution reproduced [regrade_v1_report.json](C:/Users/marcu/legislative-research-tool/lab/runs/regrade_v1_report.json:1) byte-for-byte. The protocol code was committed in `3aa2936` before the execution/report commit `ce82bbd`; the only post-execution regrader edit was a class rename.

Tests: `587 passed, 1 skipped`. The skipped live-Postgres test means I did not independently re-query the database gold; I verified stored gold against retrieved raw evidence in samples, not against the source database.

Verdict: the evaluator correction and main regrade are credible. Fix the preregistered briefing subset and publish the actual evidence bundle before treating REV 5.3 as complete. Round 6 remains necessary for any renewed certification claim.