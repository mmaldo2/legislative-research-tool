# U8 qualification status

Status: **U8 BLOCKED; DRAFT; non-certifying.** Round-6 execution and claim generation remain unauthorized.

## Verdicts

- **Every required canary classified exactly:** NO. The exact inventory contains 34 scenarios; 0/34 have governed, scenario-specific production-path outcomes. Component controls and development tests are not promoted into qualification evidence.
- **Every targeted mutation killed:** NO. The exact inventory contains 29 mutations; 0/29 have a governed passing control plus production-path kill result.
- **Every corrected blinded challenge rejected for its concealed expected reason:** YES, 8/8 exact package identity, label, and reason code.
- **Challenge-label leakage excluded:** YES for the corrected v2 packages under the frozen checker controls. This is procedural ownership separation, not U9 external approval.
- **External adapter lineage complete:** NO. Ten required candidate/checkpoint/corpus/configuration/provider/binding/no-fallback/canary artifacts are absent.
- **U8 complete:** NO; BLOCKED.
- **U9 remains required:** YES.
- **Any provider or paid call occurred:** NO call was made during this U8 goal. The deterministic reconstruction mechanically records `0` calls and `$0.00`; the machine record explicitly does not overclaim a global billing-ledger proof that the repository does not possess.
- **Round-6 execution authorized:** NO.
- **Claim eligible:** NO.

## Deterministic blocked evidence

- implementation authority: `72bdf86cfa6e62c2a6fb3ef392cea9533cc698ef`
- record: `lab/qualification/specs/u8_blocked_status.json`
- record file SHA-256: `524fe312f01cc0e060de5b9608e598ef76fb4130c9cdd9e52fedc2c5099cbe95`
- internal status SHA-256: `20a513284e94c3cce6f3bc9efc09168bea34a414e9f0d774c70dc0775b66e7fc`
- canary inventory SHA-256: `b48def680a10a7a80c2a72a2b7c1164b42efeeeb3673cf06331d61c262bca5ef`
- mutation inventory SHA-256: `01c5e48e7d91bcaf755bfbb24e9c02028ab266d869832dc3891ffc57521da0ed`
- corrected challenge recheck SHA-256: `2c1dd929c97d4da9d64aab559564a03836889d54b09aa7484793818e9bf018e0`
- external-lineage assessment SHA-256: `a208504491ae0880cae041352d4168112778adf020bd1656523b3276a8855ccc`

The builder restores and strictly verifies the adopted U7 delta before adopting the exact U7 authority:

- U7 authority commit: `053b7c18d70b7b915b0299fa4bb6e4c1752678fd`
- U7 evidence commit: `2c5474fc45118b283a0118c0c7bc06cebfbabcc1`
- root SHA-256: `28d5f01e607bf964ad7659e3b613db7a305260b6fecd58e67572a905993ece81`
- manifest SHA-256: `2a065426f343d29e27bdd782ab76931fc81e6b7b902064c51d219d2703e27605`
- portable delta SHA-256: `33c370e1cdf06b74d8cfbc1b0e28702956aba2e57a0db57da2278dee7e0e19ad`

The corrected challenge order is verified as U8 preregistration `5bb6ad2b` → correction `7cbbdb5d` → fresh authority `b80ec99c` → checker `f212b73f` → reveal `44011f7f`. Scoring reads authority bytes from those governing commits rather than trusting later worktree copies.

## Verification

Final bounded U8 regression:

```powershell
uv run pytest -q --basetemp .tmp/pytest-u8-final-relevant-green `
  tests/test_lab/test_qualification_adapter_lineage.py `
  tests/test_lab/test_qualification_canaries.py `
  tests/test_lab/test_qualification_canary_oracles.py `
  tests/test_lab/test_qualification_canary_support.py `
  tests/test_lab/test_qualification_challenge_scoring.py `
  tests/test_lab/test_qualification_challenges.py `
  tests/test_lab/test_qualification_corrected_challenge_scoring.py `
  tests/test_lab/test_qualification_corrected_challenges.py `
  tests/test_lab/test_qualification_external_lineage_availability.py `
  tests/test_lab/test_qualification_matrix_boundary.py `
  tests/test_lab/test_qualification_u8_blocked_status.py `
  tests/test_lab/test_round6_row_verification.py
```

Result: `143 passed, 2 skipped, 1 warning in 138.53s`. Both skips are Windows privilege limitations for symlink creation; the warning is the pre-existing malformed `.pytest_cache` path.

Ruff across the changed and directly relevant U8 modules/tests: `All checks passed!`

The complete repository-wide `tests/test_lab` suite was not rerun after the blocked verdict because no U8 profile was frozen and no governed authority build was permitted. The final regression covers the U8 challenge, lineage, canary, row-verification, and blocked-status surfaces. This record does not claim repository-wide green status.

## Blockers

1. `scenario_specific_production_evidence_missing`
2. `production_mutation_evidence_missing`
3. `authenticated_real_381_row_verifier_missing`
4. `external_adapter_lineage_completeness_unverified`
5. `independent_reviewer_approvals_missing`

The row-verification blocker is structural: production provider turns, calls, billing, and receipts cannot truthfully encode a zero-provider deterministic simulation. A distinct authenticated simulation-provenance schema and persistence path must exist before a 381-row qualification canary can be frozen or run.

No U8 profile was frozen, no governed canary/mutation battery was executed, no U8 successor CAS closure was built, and no Round-6 row was launched.
