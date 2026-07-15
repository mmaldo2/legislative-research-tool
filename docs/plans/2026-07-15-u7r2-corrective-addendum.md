# U7r2 corrective addendum

This append-only addendum records the final compatibility correction and the residual suite debt found during U7 closeout. It does not alter the frozen experiment design.

## Final authority chain

- implementation: `36ca7b0c5f9a6deb2e440a9ff0dec5440564a9b8`
- REV 6.8/spec commit: `e9ce98bf800c1be056273b0044e62a3439750dbe`
- profile commit: `9217bc966729d6e2d9f4c84cf2b2892b3495e8fc`
- evidence commit: `2c5474fc45118b283a0118c0c7bc06cebfbabcc1`
- spec SHA-256: `63c94437a10d11c4198e0b1a474276a168f612811ea4707e6d184352ab049a78`
- profile SHA-256: `ae31e8c6958d4960c936e5d5a56a5498fa4795d8c11ebe01c6cfaeb5b4f31fd9`
- evidence root SHA-256: `28d5f01e607bf964ad7659e3b613db7a305260b6fecd58e67572a905993ece81`
- evidence manifest SHA-256: `2a065426f343d29e27bdd782ab76931fc81e6b7b902064c51d219d2703e27605`
- portable delta SHA-256: `33c370e1cdf06b74d8cfbc1b0e28702956aba2e57a0db57da2278dee7e0e19ad`

Two clean freeze builds, two clean profile builds, and two clean evidence builds were byte-identical. A fresh clean clone restored the committed delta into an empty store and strictly verified the committed evidence as `draft`, with provider calls `0`, paid cost `$0`, and Round-6 execution unauthorized.

## Full-suite diagnosis

The complete file-isolated run collected 1,403 outcomes: `1,343 passed, 43 skipped, 17 failed` in 1,286.40 seconds. The failures reduce to four non-scientific maintenance causes:

1. Thirteen failures share one stale test fixture: the production validator correctly requires the A-B-C+D interaction to be `descriptive`, while `test_qualification_round6_analysis.py` still labels its local fixture `secondary`.
2. Two legacy U6 closure tests deserialize historical canary evidence through four replay fields introduced after those immutable artifacts were created. U7 authenticates the adopted U6 commit/root/bundle by exact identity and supplies current replay authority; no historical bytes were rewritten and no missing historical measurement is imputed.
3. The side-effect inventory still labels the permanently fail-closed `publish_claim` entry point as `direct` instead of `retired`.
4. The offline deterministic freeze builder uses atomic writes but is not yet listed among internal side-effect modules.

These items are follow-up compatibility/hygiene debt. They do not change any row, endpoint, predicate, statistical unit, pairing key, factorial contrast, exclusion, blocker, or authorization decision. They must not be represented as a fully green repository suite.

Active U7 checks passed, including the 51-test contract/claim subset, the 38-test reporting subset, Ruff across active code and tests, exact 381-row compilation, deterministic rebuilds, byte-preserving ZIP staging, empty-store restore, tamper rejection, and strict post-commit verification.

## Scope verdict

No provider, Tinker, training, calibration, pilot, evaluation, or paid call occurred. No Round-6 row was launched. The two blockers remain exactly:

- `external_adapter_lineage_completeness_unverified` → U8
- `independent_reviewer_approvals_missing` → U9

