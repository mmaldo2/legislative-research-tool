# U5 successor qualification status — 2026-07-13

## Verdict

**U5r1 grounding-completeness qualification: PASS.** The corrected U4r1 population remains
fully accounted for: 30 selected and 23 held-out answerable traces have COMPLETE grounding
coverage, while all 7 genuine ambiguity refusals have explicit raw-trace-verified typed
not-applicable records. No refusal disappeared from the predecessor population.

**Overall qualification state: DRAFT / not claim-eligible.** U5 resolves no inherited blocker
and preserves exactly:

- `external_adapter_lineage_completeness_unverified`
- `independent_reviewer_approvals_missing`

## Frozen authority and ordering

- Adopted U4 evidence commit: `268bb2b9599ff1f61d62bfa280193e927aa6e42c`
- Corrected U5 implementation commit: `1063125b5e97879948363a311815377d18fc78a6`
- Governing U5 rev2 profile commit: `f659f2cccaa7bf3d87ef3a8576e1f4eae95c1267`
- Profile SHA-256: `79f238b61eb063c04feccbe51088a7e531cf770623d25599b1f884daebd7aa65`
- Dependency inventory SHA-256: `932817b81f03bdbafb230f432dc1cb2538ffb3b2111cad89c1dece7458d68f05`

The verifier enforces `U4 evidence -> U5 implementation -> U5 profile -> evidence checkout`,
authenticates both committed U4 root and bundle, fully verifies the nested U4/U3 closure, and
requires current runtime, harness, SFT, verifier, and must-fire test bytes to equal the pinned
implementation commit and embedded CAS objects.

## Adopted evidence

- Root: `lab/qualification/registry/phase1_pairwise2_u5r1_draft.json`
- Portable bundle: `lab/qualification/portable/phase1_pairwise2_u5r1_draft.zip`
- Root file SHA-256: `95d7cf7e455826cb134aebf538b390d0794247d3621423f3446c520478dcfa22`
- Evidence manifest SHA-256: `e41128d012333d09cfe6049f9978ed5185bb7b4f917400d90cfdba2558dcedd9`
- Portable bundle SHA-256: `94f2f0891cd08ed90e3826ff33534090cb356e619d57c473a2b39830dc10cd8d`
- Bundle size: 58,890,809 bytes
- Coverage assessments SHA-256: `adcffd250cc935778d86e7cc0a9bfefe28beace12461d62db1c10d3308d4a1ea`
- Typed not-applicable set SHA-256: `a26104b2cf8a56d82a0988f50f08216ee5128fe01bb27190cc5dc8fdf7cdd4da`
- Mutation report SHA-256: `8b70c7b41b07325fb5dc13a08657225e12c0f7c4dbeaa8dd1ff3c4317eacc0db`

Two independent rev2 clean-store builds produced byte-identical roots and bundles. Each build
also performed a complete deterministic regeneration. The final must-fire suite passed 9/9,
including a separate empty-store rebuild and production-facing successor-registry load.

## Substantive gates

| Gate | Evidence | Result |
|---|---|---|
| Answerable coverage | 30 selected + 23 held-out traces; exact prompt, ordered people, source snapshot, record universe, cardinality, and recomputation | PASS |
| Refusal accounting | 7/7 U4 ambiguity traces fully reverified, exact `person_ambiguous` outcome, explicitly typed coverage-not-applicable | PASS |
| Deletion sensitivity | 122,364/122,364 tagged-record deletion implications rejected; 53/53 full-assessor deletion canaries rejected | PASS |
| Runtime consumption | Admitted authority kind dispatches U5r1 through its verifier; historical U5 remains the default; SFT and harness paths are pinned | PASS |
| Portable closure | Exact member set, nested U4/U3 verification, deterministic rebuild; extra member killed | PASS |

## Pre-adoption incident

The first unadopted U5 profile (`phase1_pairwise2_u5r1_profile.json`, commit
`f915cbd5021c82987b0589e65a5b0ec782e0f2ea`) produced deterministic experimental artifacts, but
the final blocker-tamper test used JSON-mode model serialization and failed strict tuple/enum
validation before reaching the intended blocker predicate. Those generated files were deleted
and never committed. The test fixture and profile path were corrected append-only, the rev2
implementation/profile were committed before rerun, and the complete evidence sequence was
repeated. No population, floor, exclusion, or substantive predicate changed.

## Reproduction

```powershell
.venv\Scripts\python.exe -m lab.qualification.verify_u5_successor `
  --root lab/qualification/registry/phase1_pairwise2_u5r1_draft.json `
  --bundle lab/qualification/portable/phase1_pairwise2_u5r1_draft.zip `
  --store <empty-store> --repo .
```

Expected summary:

```text
verified U5 successor draft: 30 selected, 23 heldout, 7 typed not-applicable ambiguity refusals; removals=122364; blockers=('external_adapter_lineage_completeness_unverified', 'independent_reviewer_approvals_missing')
```
