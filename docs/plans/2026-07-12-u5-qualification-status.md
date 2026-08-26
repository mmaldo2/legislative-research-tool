# U5 Phase-1 pairwise2 qualification status

Status: **U5 implementation and deterministic evidence complete; Phase-1 candidate remains
DRAFT, analysis-only, and not claim-eligible**.

U5 consumes the exact U4 authority at commit
`f8bc31f69d461ab58ddcfb9eecdf4d830f6a6e28` without rewriting U1–U4 evidence. The append-only
U5 root and portable closure are:

- `lab/qualification/registry/phase1_pairwise2_u5_draft.json`
- `lab/qualification/portable/phase1_pairwise2_u5_draft.zip`
- evidence-manifest SHA-256:
  `6e1a98117d1f52d34524958ef6d88fd9ec157b9fa877d5ff7b43950478a68ce2`
- root-file SHA-256:
  `36e5c8d8329609046f15ec49fd64ed3dc0b6acd170c1dff88caba3b49b9f1258`
- bundle SHA-256:
  `fa7550896c085c6f215031186deb076da42382d204ef905943595438318aae55`

Two independent builds produced identical manifest, root, and bundle identities. The offline
verifier restores from an empty CAS, replays all 30 selected and 23 valid held-out U4 traces,
rebuilds the closure from the exact U4 predecessor, and rejects empty, partial, tampered,
substituted, stale-predecessor, and internally inconsistent evidence.

The pairwise grounding contract binds the exact prompt-derived name-resolution queries, ordered
people, Congress, chamber, requested window, source snapshot, complete unpaginated tool contract,
event and record sets, cardinalities, and recomputation evidence. Full grounding requires both a
correct recomputation and COMPLETE coverage. Every one of the 122,364 tagged-record deletion
implications exercises the production exact-count predicate; one actual deletion per candidate
also traverses the full assessor. This is a formal cardinality proof plus 53 full-assessor
canaries, not a claim that 122,364 full trajectories were rebuilt.

Runtime authority is not caller-injected. Qualified runners accept only root/bundle/store paths;
the harness checks that the root digest is an admission input, restores and fully verifies the
closure, resolves authority from the exact public instance identity, and persists the resolved
candidate and manifest identities. Typed outcomes keep model-caused protocol failures in the
evaluation population while excluding tool, evaluator, and apparatus failures. Legacy rows are
diagnostic-only and cannot acquire U5 reward or claim eligibility by adding self-asserted fields.
The SFT selector also replays pairwise coverage from each persisted prompt, params, and tool
trajectory against that admitted authority. It requires exact equality with the persisted COMPLETE
assessment and recomputes answer correctness and grounding from the replay-certified records;
deleted or substituted observations and forged persisted grounding are excluded.

U5 preserves the ten unresolved U4 blockers verbatim: boundary evidence, a fresh post-predicate
population, invalid frozen ambiguity candidates, independent approvals, model-visible entity
exposure policy, authoritative item and source samples, shortcut policy, task-semantic authority,
and the zero-shared contract conflict. U5 therefore does not certify a Round-6 claim or promote
the Phase-1 candidate beyond DRAFT.

Offline verification:

```powershell
.venv\Scripts\python.exe -m lab.qualification.verify_u5 `
  --root lab\qualification\registry\phase1_pairwise2_u5_draft.json `
  --bundle lab\qualification\portable\phase1_pairwise2_u5_draft.zip `
  --store <empty-local-store> `
  --repo .
```
