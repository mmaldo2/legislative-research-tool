# U8 corrective addendum

This append-only addendum records invalid development approaches rejected during U8 and the final fail-closed correction. It does not rewrite REV 6.9, REV 6.9.1, or U3–U7 evidence.

## Rejected approaches

1. **Projected component controls.** An initial coordinator mapped independent oracle expectations into observed scenario outcomes and called oracle differences mutation kills. It did not traverse writer → persistence → manifest → loader → replay → health → analyzer → reporting/admission. That output was rejected as qualification evidence and replaced by an exact development inventory whose 34 scenario outcomes and 29 mutations are all explicitly incomplete.
2. **Production-shaped synthetic 381 rows.** A development attempt encoded simulated rows using ordinary production provider-call, turn, billing, and receipt schemas. It also used identical lifecycle timestamps and could expose a production `CanonicalGradedMatrix` despite claiming zero-provider qualification. The run was terminated, its untracked builder and test were deleted, and no external call occurred. No result from that attempt is evidence.
3. **Qualification wrapper masquerade.** Earlier commits `d69c6c7` and `2accce2` introduced a qualification row closure around the production verifier. Commit `9008ab6d66a3ecd1a59918025cb8e25b51ec0fc4` removed the production-shaped qualification matrix, restored the production verifier to production-only authority, and made `verify_round6_qualification_rows` unconditionally unavailable until a structurally distinct provenance path exists.
4. **Under-authenticated blocked record.** The first blocked-status draft checked ancestry and selected hashes but trusted later challenge bytes, did not run the strict U7 closure verifier, and stated a broader zero-call claim than local evidence could prove. Commits `39ddf6f`, `8db07b4`, and successors changed the builder to restore/strictly verify U7, bind challenge authority/checker/reveal bytes to their governing commits, reject a dirty tracked worktree, and scope mechanical spend evidence to reconstruction.
5. **Frozen-authority directory collision.** The corrected v2 challenge directory caused the legacy v1 checker to reject its parent directory before examining v1 packages. Commit `72bdf86cfa6e62c2a6fb3ef392cea9533cc698ef` permits exactly that governed sibling directory while arbitrary extra v1 files/directories and indirect paths remain rejected. The focused v1 regression passed `8/8`.

## Review findings and disposition

- **P1: later challenge bytes could substitute for governing bytes — FIXED.** Freeze, ontology, and package bytes are bound to `b80ec99c`; checker source is bound to `f212b73f`; reveal bytes are bound to `44011f7f`; exact scoring is independently recomputed.
- **P1: U7 hashes were not equivalent to closure authentication — FIXED.** The builder restores the exact delta into an empty store and runs `verify_u7_evidence_root` with evidence commit `2c5474fc`.
- **P1: hand-maintained dependency list could miss dirty imported code — FIXED.** Reconstruction requires the entire tracked worktree to equal HEAD before and after execution, and final verification is intended for a clean clone.
- **P2: global provider-call absence was overbroad — FIXED.** Machine evidence proves only reconstruction calls/cost are zero and labels global absence as not authenticated by a local billing record. Operationally, no provider/Tinker/model call was made under this goal.
- **P2: ancestry did not prove a global correction count — FIXED.** The unsupported count was removed; the record names the single declared corrective commit it actually authenticates.
- **P3 efficiency/dead-code findings — FIXED where material.** The unreachable production-shaped qualification conversion and its duplicated 381-row validation were removed rather than optimized.

## Why no U8 successor closure exists

A closure labeled as successful U8 evidence would be false: the governed canary and mutation batteries never ran, the real 381-row qualification provenance path does not exist, and the external candidate lineage is absent. The 3,130-byte blocked-status JSON is therefore a deterministic status record, not a qualification root, manifest, bundle, profile, or claim license.

No new file exceeds GitHub's 50 MB advisory threshold. No new CAS, LFS, network storage, provider call, training run, calibration, pilot, evaluation, or Round-6 execution was used.

## Required successor work

U8 can resume only after both substantive gaps are supplied:

1. implement and review a structurally distinct, authenticated simulation provenance and persistence/loader path; then freeze a new canary/mutation profile before outcomes, execute all 34 scenarios and 29 mutations twice, and require byte-identical results; and
2. supply the exact fresh Round-6 candidate's base model, adapter, checkpoint selection, corrected training-corpus manifest, training configuration/runtime, provider endpoint binding, service-visible identity, no-fallback evidence, and applicable canary receipts. Any live provider contact requires a new authorization naming transmitted data, expected receipts, and maximum cost.

After U8 genuinely passes, U9 independent approvals still remain required. Until then:

- `claim_eligible = false`
- `round6_execution_authorized = false`
- qualification state = `DRAFT / BLOCKED`
