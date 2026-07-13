# U6 successor qualification status — 2026-07-13

## Verdict

**U6r1 replay and exact-population health qualification: PASS.** One production-path,
zero-provider-call canary was reconstructed from the authenticated U5r1 portable authority;
replay and run health passed, and the exact set of 20 hard-breach mutations was killed.

**Overall qualification state: DRAFT / not claim-eligible.** U6r1 preserves exactly two
unresolved blockers:

- `external_adapter_lineage_completeness_unverified`
- `independent_reviewer_approvals_missing`

No Round-6 model evaluation was run and no certification claim is authorized by this evidence.

## Frozen authority and ordering

- Adopted U5 evidence commit: `3bb6a318dffdf243f753fcd9d35eb6f74dc5e399`
- U6 implementation commit: `5d5ece2f17584a18514c385478e90a8cde0c940e`
- Governing U6 profile commit: `f6f0d74238ae813365f90f08e54c606523a5eef9`
- Profile SHA-256: `0472d11e82257f99eefb7b677fe264fb47b1bda45e8c3813761f548d4340d421`
- Dependency inventory SHA-256: `846ef740679bda271cc92a90c31880b66f061b69dfc5adee5a4f9772632231ca`

The enforced order is `U5 evidence -> U6 implementation -> U6 profile -> U6 evidence`.
The verifier authenticates the committed profile, current runtime dependencies, embedded CAS
objects, the exact U5 root and bundle, and the recursively verified U5/U4/U3 authority.

## Adopted evidence

- Root: `lab/qualification/registry/phase1_pairwise2_u6r1_draft.json`
- Portable bundle: `lab/qualification/portable/phase1_pairwise2_u6r1_draft.zip`
- Root file SHA-256: `4c6a6926c00a06d9c210f401f3e2b102d2ee3b3d47a2f86963c9d78f8bc38949`
- Evidence manifest SHA-256: `85a36a1b7f1af4837035d4bb3f591f3cdd5578f4fd00df981fefdddfe4a91650`
- Portable bundle SHA-256: `968e688709688ee39c5bfb8903843d1d1631e47bb345c08bbc5cb16e9dc0cf0c`
- Bundle size: 58,775,114 bytes
- Canary report SHA-256: `e8f2d1d2202f5c6d544739ce369a6cb531c4dcdf63c2cc40c974800c5eef65f5`
- Mutation report SHA-256: `48eff070701e5e88ea8f83ac4807f5a08c8fa5018ce0c436b144578abe4cbb19`

Two independent clean-store builds produced byte-identical roots, manifests, and bundles. A
separate verification restored the adopted bundle into an empty CAS and deterministically
regenerated the same evidence from its pinned U5 predecessor. All construction and verification
made zero provider calls and incurred exactly $0 in model spend.

## Gates exercised

| Gate | Evidence | Result |
|---|---|---|
| Production replay | Raw U5r1 tool/model stream rerun through submission mapping, grading, grounding, scoring, and typed outcome classification | PASS |
| Exact population health | One declared canary row; exact expected population, first-row event, run manifest, sidecar, exposure inventory, and dependency boundary | PASS |
| Mutation sensitivity | Exact 20-name hard-breach population; 20/20 killed | PASS |
| Portable closure | Exact bundle membership, empty-store restore, recursive U5/U4/U3 authentication, deterministic rebuild | PASS |
| Spend isolation | Profile requires zero calls and `$0.00`; canary uses authenticated local authority only | PASS |

## Pre-adoption adversarial corrections

Review before profile freeze identified two fail-open seams. Historical U6 verification accepted
a caller-supplied root without proving that those bytes were the root at the claimed authority
commit, and the successor canary accepted a preverified registry without checking its adopted
root and manifest identities. Both were corrected before the governing profile and evidence
existed. Must-fire tests now reject a forged historical root and a genuine verifier-receipted
registry object with substituted identities. The historical checked-in U6 test now verifies its
closure against the exact commit that adopted it instead of silently comparing it to today's
runtime tree.

## Remaining route

The sequence is frozen as:

1. complete U7;
2. complete U8, including authenticated external adapter lineage;
3. complete U9, including genuine independent technical and task/data approvals;
4. only then admit a claim-eligible Round-6 evaluation.

## Reproduction

```powershell
.venv\Scripts\python.exe -m lab.qualification.verify_u6_successor `
  --root lab/qualification/registry/phase1_pairwise2_u6r1_draft.json `
  --bundle lab/qualification/portable/phase1_pairwise2_u6r1_draft.zip `
  --store <empty-store> --repo .
```

Expected summary:

```text
verified U6 successor draft: replay=True, health=True, mutations=20; blockers=('external_adapter_lineage_completeness_unverified', 'independent_reviewer_approvals_missing')
```
