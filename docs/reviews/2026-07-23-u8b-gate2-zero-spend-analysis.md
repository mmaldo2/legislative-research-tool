# U8B Gate 2 zero-spend analysis

Status: **PRIMARY RESULT QUALIFIED / TRAINING GATE FAILED / RESERVE BLOCKED**.

This report is derived locally from all 162 effective raw trajectories. It made zero provider, network, training, reserve, Round-6, or other paid calls.

## Result

| Metric | Passed | Denominator |
|---|---:|---:|
| Answer verdict | 160 | 162 |
| Evidence gate | 49 | 162 |
| Corpus admission | 49 | 162 |

The historical `correct` field equals corpus admission, not answer correctness. Its value is 49; reporting that as model accuracy would be wrong.

## Route and stratum results

| Route | Stratum | Answer verdict | Evidence gate | Corpus admission |
|---|---|---:|---:|---:|
| claude | covoting_answerable | 5/6 | 5/6 | 5/6 |
| claude | covoting_crossbody_empty | 74/74 | 0/74 | 0/74 |
| claude | pairwise2_answerable | 37/38 | 0/38 | 0/38 |
| claude | pairwise2_refusal | 10/10 | 10/10 | 10/10 |
| tinker | party_at_vote_control | 20/20 | 20/20 | 20/20 |
| tinker | party_at_vote_refusal | 3/3 | 3/3 | 3/3 |
| tinker | party_at_vote_switcher | 11/11 | 11/11 | 11/11 |

These are descriptive route-specific results, not a Claude-versus-Tinker comparison: the routes received disjoint task strata.

## Structural gate audit

- All 74 cross-body empty answers passed the task grader, but none entered the corpus. The frozen grounder requires both scoped member record sets to be nonempty. The complete frozen source proves that this is impossible for 74/74 selected cross-body cases.
- 37/38 pairwise answers passed the task grader. All 37 successful pairwise trajectories were rejected as `wrong_query`. Replacing only the semantically equivalent find-people name spelling with the certificate's exact spelling makes 37/37 pass the unchanged completeness and grounding checks. This counterfactual diagnoses an exact-string gate; it does not authorize retroactive admission.

## Reserve audit

The frozen reserve contains 136 identities. 17 cross-body identities are source-proven impossible under the current gate. Excluding only those rows leaves a theoretical maximum of 119 admissions for a 113-row shortfall—only 6 failures of slack. This is an upper bound, not a performance forecast.

## Certification gates

| Gate | Verdict |
|---|---|
| preregistration_ordering | **PASS** |
| effective_fixed_schedule | **PASS** |
| raw_regrade_reproducibility | **PASS** |
| frozen_recovery_evaluator_identity | **FAIL** |
| primary_result_reporting | **QUALIFIED** |
| training_corpus_eligibility | **FAIL** |
| route_comparison | **NOT_ELIGIBLE** |
| reserve_execution_readiness | **BLOCKED** |
| u8_completion | **BLOCKED** |

The answer-count result remains reportable as 160/162 because the preregistered estimand counted missing positions as incorrect. The stronger claim that the replacement closed under the identical frozen evaluator does not pass: an included replay source changed after primary data existed, while the replacement protocol copied the old grader identity.

The training-corpus gate fails at 49/162, a shortfall of 113. U8 completion remains blocked.

## Decision

**Repair the admission contract prospectively before reserve execution.** The current gate is known to reject valid answers, and the reserve has only six rows of theoretical slack after excluding its source-proven impossible cases. Do not retroactively relabel the current 111 correct-but-rejected rows.

Required successor changes:

- add a prospective negative-evidence completeness rule for cross-body empty answers
- bind pairwise coverage to resolved person identities and complete position payloads rather than exact name spelling
- rename prospective runtime metrics so answer correctness, evidence qualification, and corpus admission cannot collapse
- materialize a new grader identity for any successor; never retroactively admit these rows under changed predicates
- prove the repaired predicates over the full frozen candidate universe locally before authorizing reserve calls
