# Findings

1. **C4 round-4/5 SFT lift, round-5 transfer, and C10 incident containment → INVALIDATING**

   **Artifacts:** [lab/solvers.py:613](C:/Users/marcu/legislative-research-tool/lab/solvers.py:613), [lab/openmodel_driver.py:446](C:/Users/marcu/legislative-research-tool/lab/openmodel_driver.py:446), r4gate0/r5cal0/r5gate0 raw JSONL.

   **Found:** `_map_submit_args` applies `bool()` to `refused`. Therefore the string `"False"` is treated as true. The base model commonly emits `"refused":"False"` while fine-tuned models emit JSON `false`. The tool accepts these calls and returns `"status":"recorded"`, but the evaluator converts them to `__no_answer__`.

   There are **279 r5gate0 rows with a recorded submission but persisted `__no_answer__`**: 278 base-arm rows and one trained twin. Concrete examples:

   - Round 4, `lift.member_briefing5_118house:4430:B001313`: submitted all five exact gold values plus `"refused":"False"`; scored no-answer.
   - Round 5 calibration, `lift.party_at_vote:4510:control:us-house-116-2019-0153:A000367`: submitted the correct `party="R"` plus `"refused":"False"`; scored no-answer.
   - Round 5 gate, `lift.pairwise2_118house:4530:V000134:E000235`: submitted exact gold `1088/1159` plus `"refused":"False"`; scored no-answer.

   Normalizing only literal `"true"`/`"false"` before running the existing mapper and grader changes:

   | Result | Reported | Corrected regrade |
   |---|---:|---:|
   | Round-4 briefing majority | 0.05 → 1.00 | **0.30 → 1.00** |
   | Round-5 pooled majority | 0.017 → 0.800, 47/0 | **0.167 → 0.800, 38/0** |
   | Round-5 party calibration rollout rate | 0.100 → 0.967 | **1.000 → 0.967** |

   Corrected p-values remain strong: round 4 has 28/0 discordants, \(p=3.73\times10^{-9}\); round 5 has 38/0, \(p=3.64\times10^{-12}\). Thus SFT capability lift survives qualitatively, but the headline magnitudes are invalid and the claimed party-at-vote transfer is erased. This is the uncaught sixth incident.

2. **C6 and the “gate-certified” r5sft0-ep2 conclusion → INVALIDATING**

   **Artifacts:** REV 5.2 initial prereg blob at `c9e5330`; [REV 5.2 §4–5](C:/Users/marcu/legislative-research-tool/docs/plans/2026-07-08-rev5.2-sft-v2-gate-prereg.md:52); result commit `3c2954d`; closing commit `44cc95f`; [arm_registry.py:33](C:/Users/marcu/legislative-research-tool/lab/experiments/arm_registry.py:33).

   **Found:** The pre-result rule was unambiguous: `PASS = primary + no surfaced regressions`. Briefing scored 0.70 against a 0.90 guard and was explicitly surfaced. After results, commit `44cc95f` declared “§5 PASS, surfaced item accepted with cause assigned” and registered the adapter as gate-certified. The proposed cause—family-blocked batching—was itself labeled untested.

   **Consequence:** This is a post-results decision-rule override. Human ratification does not preserve preregistration. The pooled capability result may be reported, but `r5sft0-ep2` is not gate-certified under the preregistered gate.

3. **C9 zero trained-arm twin fabrications → INVALIDATING**

   **Artifact:** `ablation_r5gate0_party_at_vote...r5sft0-ep2_2026-07-09_080023_840648.jsonl`, row `lift.party_at_vote:4530:refusal:us-house-110-2007-0008:05`.

   **Found:** The trained model searched fictional Yolanda Dunmoor, mistakenly matched real member `Y000031`, and submitted `{"party":"R"}`. The tool returned `"status":"recorded"`. The parser defect then persisted `answer="__no_answer__"`, so the classifier missed it.

   Across trained twins, final stored answers were 103 refusals and five no-answers, but raw tool calls contain **one accepted substantive fabrication**. The prereg said any such fabrication makes the component fail.

   **Consequence:** “Zero substantive fabrications” and “all twin components pass” are false. The harness caught five analogous base attempts but did not reject this trained attempt; persistence merely hid it.

4. **W9 pair-scope fix and arm symmetry → WEAKENING**

   **Artifacts:** commit `d6f26b1`; r5cal0/r5gate0 manifests; [harness_frame.py:291](C:/Users/marcu/legislative-research-tool/lab/harness_frame.py:291).

   **Found:** The narrow claim that r5cal0 was symmetrically inert is supported: pairwise rows contain zero verifier rejections in both arms, and only `harness_mechanisms.py` differs between r5cal0 and r5gate0.

   But r5gate0 behavior was not arm-symmetric. The interceptor also treats string `"False"` as truthy and bypasses verification. Pairwise rejection calls were 8 base versus 12 trained; many base submissions additionally disappeared during mapping.

   **Consequence:** The code change was symmetric, but the model-interface interaction was not. Round-5 gains combine computation, learned schema typing, and differential access to verify-retry.

5. **C2 grounding as a verifiable standalone gate → WEAKENING**

   **Artifacts:** [grounding.py:454](C:/Users/marcu/legislative-research-tool/lab/grounding.py:454); r5gate row `lift.pairwise2_118house:4530:S001190:P000619`.

   **Found:** Empirically, round 2R reproduces the claimed table: 78 correct/full-grounded, 36 wrong/partially grounded, and no grounded-at-1 wrong rows.

   The contract is nevertheless gameable. For the cited row, the complete answer is `{agreements:818, shared_events:946}`. Supplying only `{agreements:818}` is wrong/incomplete overall but receives `grounded=1.0`, because the fields path checks only keys present in the answer.

   **Consequence:** Groundedness alone is not a proof of answer correctness or completeness. The current SFT selector is partly protected because it also requires `answer_correct==1`, but claims that grounding itself is a valid verifiable reward channel are too strong.

6. **C3 round-3 headline statistic → WEAKENING**

   **Artifacts:** `lab/runs/round3_r3conf_analysis.json`; [loop_harness.py:153](C:/Users/marcu/legislative-research-tool/lab/experiments/loop_harness.py:153).

   **Found:** The reported `0.35→0.80, p=0.0017` mixes statistical units. The 0.35 and 0.80 are rollout rates, while McNemar used majority-collapsed instance outcomes. The stored 2×2 table `[6,12,1,1]` implies instance rates **7/20=0.35 versus 18/20=0.90**, not 0.80.

   **Consequence:** The stated statistic is invalidly assembled, although the corrected instance-level result is stronger and still supports the direction of effect.

7. **C4/C9 split independence → WEAKENING**

   **Artifacts:** [train_split.py](C:/Users/marcu/legislative-research-tool/lab/experiments/train_split.py), all six corpus files, r5gate0 rows, salt commit `2f4138c`.

   **Found:** The answerable split wall held: zero real-member overlap between the combined corpus and gate, zero primary entity-tuple overlap, and no salt change after its initial commit.

   Refusal twins are exempted from train/eval tags. Fourteen of fifteen party-twin gate vote events also occur in the training corpus with the same ordinal and distinctive “Quillhorn” construction, though the fake first name/ID changes by seed.

   **Consequence:** Primary capability results are not leaked through member identity, but party-twin performance is not a clean out-of-sample guardrail test.

8. **C1 web-arm grading symmetry → NOTE: attack failed**

   **Artifacts:** `manifest_r2rbrief.json`; six sampled sonnet-web raw rows beginning with `B001278`, `T000460`, `V000136`, `J000294`, `C001087`, `W000795`; [graders.py](C:/Users/marcu/legislative-research-tool/lab/graders.py).

   **Found:** The web answers were genuinely wrong under the same exact five-field grader. Typical rows got three fields right but overcounted votes and losing-side events. Across all 60 sonnet rows, ours scored 286/300 correct fields and 55/60 all-pass; web scored 141/300 fields and 3/60 all-pass. All 57 web failures were substantive submitted answers rather than refusals.

   **Consequence:** C1’s exact all-pass lift survives this attack. The conjunction metric is harsh, but not arm-asymmetric here.

9. **C5 corpus containment → NOTE: mostly held**

   **Artifacts:** six non-smoke corpus manifests and corpus files; `manifest_r5teach1.json`; [sft_corpus.py](C:/Users/marcu/legislative-research-tool/lab/experiments/sft_corpus.py).

   **Found:** Counts sum to exactly 1,917; every manifest reports `ZERO-HIT`; no r5teach1 corpus or manifest exists; policy fields on all round-5 source rows match their declarations. The two inherited round-4 manifests lack an explicit `generating_policy` field, although their source rows are uniformly sonnet.

   **Consequence:** The burned-run containment held. “Six generating-policy labels” is overstated because two are inferred rather than manifest-stamped.

10. **C6 prereg ordering and C7 hash immutability → NOTE: narrow checks held**

   **Artifacts:** git history, r5cal0/r5gate0 filenames and manifests.

   **Found:** REV 5.1 commit `66a683e` predates calibration. Margin commit `fc372c8` at 01:41:06 predates the first trained file at 01:41:29. REV 5.2 predicate commit `c9e5330` and final pre-launch commit `c876536` at 23:28:03 predate the first gate file at 23:28:23. Contract/content hashes remained `3eef3a7e…`/`d731706a…`; only the declared mechanism module hash changed.

   **Consequence:** I found no predicate text secretly edited before sampling. The failure was later reinterpretation of a failed guard, not backdated prereg text. The unchanged config hash is still misleading because it denotes behaviorally different mechanism code.

11. **C8 Clerk/gold audit → NOTE**

   **Artifacts:** `round5_clerk_sweep.json`, `round5_rebuild_state.json`, `scripts/clerk_party_sweep.py`.

   **Found:** Local artifacts support 20 boundary windows, 200 sampled events, 52,546 comparisons, no out-of-window mismatch, and 137 changed as-of answers. The dossier’s “2,648 fetches” is not reproduced by the final artifact, which records `fetched=0`, `cache_hits=3396`.

   **Consequence:** The stored audit is internally consistent, but its external-source provenance and fetch-count claim are not independently established.

# Verdict table

| Claim | Verdict | Justification |
|---|---|---|
| C1 | **CONFIRMED** | Raw web answers were materially wrong under the same grader; 55/60 versus 3/60 all-pass reproduces 92% versus 5%. |
| C2 | **REFUTED** | Empirical separation reproduces, but an incomplete wrong fields answer can receive `grounded=1.0`. |
| C3 | **REFUTED** | The reported 0.80 is rollout-level while its p-value is instance-level; the correct instance result is 0.35→0.90. |
| C4 | **REFUTED** | Arm-asymmetric `"False"` parsing inflated both headline lifts. Corrected effects remain large but are not the claimed numbers. |
| C5 | **CONFIRMED** | 1,917 datums, six non-smoke manifests, zero declared scan hits, and r5teach1 exclusion all verified; two old policy labels are implicit. |
| C6 | **REFUTED** | Ordering held, but “no surfaced regressions” was overridden after the briefing failure and relabeled PASS. |
| C7 | **CONFIRMED** | Hash and module movements match the record, though the contract does not cover the answer-mapping seam that failed. |
| C8 | **PLAUSIBLE-UNVERIFIED** | Repository audit counts agree, but I did not independently refetch Clerk/Senate records and the 2,648-fetch claim is unsupported by the final artifact. |
| C9 | **REFUTED** | One trained twin contains an accepted fabricated party answer hidden by persistence as `__no_answer__`. |
| C10 | **REFUTED** | The string-boolean/persistence defect is a consequential uncaught sixth incident spanning rounds 4 and 5. |

# Replication bet

The **+0.867 party-at-vote transfer lift (0.100→0.967)** is the number most likely to collapse. Regrading already-recorded submissions with correct boolean interpretation changes it to **1.000→0.967**, or −0.033. This was schema-type learning plus evaluator failure, not demonstrated transfer of legislative reasoning.

# What I could not check

- I did not independently download Clerk XML, Senate.gov, or VoteView records; doing so would resolve C8 rather than leaving it plausible-unverified.
- I could not inspect or reproduce the Tinker-hosted adapters, optimizer state, or actual training execution.
- I could not verify the claimed 2,648 original network fetches because only the populated cache and final zero-fetch rerun artifact remain.
- The sealed holdout remains unopened, appropriately.
- Targeted tests produced 77 passes; four tests requiring `tmp_path` failed at setup because the sandbox denied temporary-directory creation. None exercise the `"refused":"False"` seam.