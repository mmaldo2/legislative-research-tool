# U4 Phase-1 pairwise2 qualification status

Status: **implementation complete; production public-tool preflight passed; Phase-1 candidate
remains DRAFT and not claim-eligible**.

The append-only U4 diagnostic root is
`lab/qualification/registry/phase1_pairwise2_u4_draft.json`. It references, but does not replace,
the exact U3 root from commit `1a747e4c70a21a8fb202501da0d9273894ecf77b`. Verify the portable
closure without PostgreSQL:

```powershell
.venv\Scripts\python.exe -m lab.qualification.verify_u4 `
  --root lab/qualification/registry/phase1_pairwise2_u4_draft.json `
  --bundle lab/qualification/portable/phase1_pairwise2_u4_draft.zip `
  --store lab/qualification/artifacts/u4-restore
```

Rebuild through the real local production public-tool dispatcher:

```powershell
.venv\Scripts\python.exe -m lab.qualification.build_u4 `
  --store lab/qualification/artifacts/u4-build `
  --root lab/qualification/registry/phase1_pairwise2_u4_draft.json `
  --bundle lab/qualification/portable/phase1_pairwise2_u4_draft.zip
```

Two independent database builds produced the same evidence-manifest digest
`58d6da121b6b104150a4fb447af9423c3418d952c702825e6e51db20250a5b26` and the same
root-file SHA-256
`f31d1b8a4196c3c306110d92f1d4dbef1f835fbb187067de4b9b044bc866a91f`. Independent
portable packaging produced byte-identical bundles with SHA-256
`2b78e786beef0b8d48a26f63942885f677a1b0e7e7e86846903d059f6690736c`.

The production preflight passed all 30 selected answerable items and all 23 valid unselected
answerable candidates used as a real-tool held-out cohort. Each gold-free trace records the exact
prompt, schemas, declared runtime and payload budgets, raw public calls and observations,
single-response completeness checks, independent computation, submission acknowledgement, and
persistence. Offline replay matches every compact record to the frozen U3 source before comparing
the sealed trace with gold.

Two independently constructed synthetic fixtures prove intended refusal for zero and multiple
name resolution. They are explicitly non-certifying and do not repair the historical ambiguity
population. U4 therefore resolves only `production_public_tool_preflight_missing`. The remaining
ten U3 blockers are preserved verbatim, including `fresh_post_predicate_population_required`,
`frozen_ambiguity_candidates_invalid`, missing authoritative item/source evidence, unresolved
task semantics and shortcut policy, model-visible exposure policy, boundary evidence, independent
approvals, and the zero-shared contract conflict.
