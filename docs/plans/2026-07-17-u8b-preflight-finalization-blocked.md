# U8B preflight finalization — fail-closed stop

Status: **DRAFT / BLOCKED / ANTI-LOOP STOP**. This additive record does not alter any earlier blocked preflight.

## Completed locally

- The source-authority correction was committed first as `9024a238a0db4da37e91fcb940d74267a1b92cd3`.
- All four intended exported corpora independently reproduce their committed datum hashes offline:
  - `r5teach0-covoting`: 221 rows, 4,517,450 tokens, `0ab82eabbc8c3551e535c66538a86d6ad166643e48d1f0023fbc6c964efe7c8b`.
  - `r5teach2-covoting`: 184 rows, 4,490,586 tokens, `d81cd861c388aad04f9af63fa87df7ceecd91a76266a6f302c2a632f31a3109c`.
  - `r5teach3-pairwise2`: 326 rows, 7,113,111 tokens, `2244351fa888ac44217a87fe6cc212392f9531e8dc8debd055caf4c1f2656803`.
  - `r5dist0-party-at-vote`: 493 rows, 9,516,575 tokens, `f5343f175621265f2a36100c60d4e0d6463f6785fb9b0ad78ff691624bb6c0e1`.
- The authentication record is `lab/qualification/specs/u8b_corpus_authentication.json`, record SHA-256 `a36fcc9e641f98345002ab6e9d3494b7a0172855dd544a7a80e8d92443cbf1a0`.
- No raw trace or stream was used to authenticate or rescue a datum.

## Round-6 candidate population found

Commit `90a97b952bff539facd5664f4227b2f20dc4a841` freezes the 193-case Round-6 intake population: 157 answerable cases and 36 refusal cases. It is therefore included conservatively in exposure.

Its declared snapshot SHA-256 (`05fad0ccb41ca3a9afbf2ce626768a4bc4b352ebceb1b5520046fc176da49078`) does not match the exact Git blob (`444b9dbe8323aea23158a8207a4a2f0eb4f350e7201235e31e7630c80331232b`). It exactly matches the result of replacing every Git-blob LF with CRLF; the Git blob contains no carriage returns. The canonical JSONL sequence identity is `de44de8d552b2a620775b4dfa0a4af8423a51e459e30dd82ffb3f1af049997f4`. This population can increase exclusions, but eligibility would require a corrected manifest binding to the Git blob or an explicit prospective canonical semantic identity.

No trained Round-6 model candidate, checkpoint path, sampler path, or candidate-specific lineage record was found.

## Exact selection blocker

The canonical U3 pairwise ledger contains 53 answerable pairs over 106 distinct members plus 10 ambiguity twins, with 112 semantic member IDs in total. Its validated construction-universe closure declares the `dev` and `eval` inputs. All ledger-enumerated cases are exposed under U8B, but the local evidence does not independently prove that the ledger exhausts every possible same-domain pair. The stop therefore does not rely on a fabricated zero-support count.

Moving to another Congress/window is scientifically defensible only after prospectively freezing an all-family source and gold authority. The current frozen snapshot is pairwise-specific and lacks party-span authority needed for the party-control and party-switcher strata. There is also no prospectively committed exhaustive registry of every historical probe, gate, calibration, evaluation, and rejected generator population.

The exact missing authority is therefore:

1. a prospectively committed exhaustive exposure manifest covering training rejections, historical evaluations, and complete U3–U7/Round-6 populations;
2. a prospectively frozen all-family, out-of-domain candidate/gold snapshot, including party spans; and
3. a corrected Round-6 manifest binding to the Git blob or an explicit prospective canonical semantic identity.

Per the goal's anti-loop rule, work stops here because the exact 11-case selection set cannot be proven disjoint. Corrected regrading, shortfalls, portable corrected corpus, runtime/checkpoint lock, and the paid authorization packet were not fabricated or partially certified.

## Safety state

Provider calls, Tinker calls, model calls, inference calls, and training calls are all 0. Actual external cost is exactly `$0.00`. `candidate_created`, `u8_complete`, `u8b_complete`, `u8c_authorized`, `u9_started`, `claim_eligible`, and `round6_execution_authorized` all remain false.

Canonical stop record: `lab/qualification/specs/u8b_preflight_finalization_blocked.json`.
