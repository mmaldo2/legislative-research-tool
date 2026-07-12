# U3 Phase-1 pairwise2 qualification status

Status: **implementation complete; evidence candidate DRAFT and not claim-eligible**.

The adopted diagnostic root is
`lab/qualification/registry/phase1_pairwise2_u3_draft.json`. Its portable CAS bundle is
`lab/qualification/portable/phase1_pairwise2_u3_draft.zip`. Verify it without PostgreSQL:

```powershell
.venv\Scripts\python.exe -m lab.qualification.verify_u3 `
  --root lab/qualification/registry/phase1_pairwise2_u3_draft.json `
  --bundle lab/qualification/portable/phase1_pairwise2_u3_draft.zip `
  --store lab/qualification/artifacts/u3-restore
```

Rebuild from the local read-only database and Clerk cache:

```powershell
.venv\Scripts\python.exe -m lab.qualification.build_u3 `
  --store lab/qualification/artifacts/u3-build `
  --root lab/qualification/registry/phase1_pairwise2_u3_draft.json `
  --bundle lab/qualification/portable/phase1_pairwise2_u3_draft.zip
```

Two independent final builds produced the same evidence-manifest digest
`c49cb1b9271fda646ba6d451499eeb19b6d91d604a27967c881092e4420aba68` and the same
portable-bundle SHA-256
`19de6277209d6a653e48bd5490e5488656840549ee8b8b011639bcb20917546c`.

The root remains DRAFT because the evidence itself found eleven blockers, including all seven
historical ambiguity twins failing the corrected predicates, the two predicates postdating
`r6intake0`, 59/59 preregistered Clerk XML files missing locally, unresolved model-visible entity
exposure, incomplete boundary evidence, missing ordinary-item authoritative validation, missing
production-public-tool preflight, and absent independent approvals. The historical intake is
retrospective diagnostic evidence only and cannot be rerun or promoted. A fresh population must
be constructed after the corrected predicates are committed.
