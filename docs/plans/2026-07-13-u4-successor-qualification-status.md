# U4 successor qualification status — 2026-07-13

## Verdict

**U4r1 production-public-tool preflight: PASS.** All 60 frozen U3 successor cases replayed
through the production dispatcher in read-only repeatable-read transactions: 30 selected
answerables, 23 held-out answerables, and 7 genuine ambiguity twins. Every answerable trace
matched the complete frozen U3 vote rows and gold; every ambiguity twin reproduced the exact
multi-match sets and persisted `person_ambiguous` refusal.

**Overall qualification state: DRAFT / not claim-eligible.** U4 resolves only
`production_public_tool_preflight_missing`. It deliberately retains:

- `external_adapter_lineage_completeness_unverified`
- `independent_reviewer_approvals_missing`

This status does not authorize claim-eligible Round 6 work.

## Frozen authority and ordering

- Adopted U3 evidence commit: `ab49110be85335523ac90bab554acf1da44ea966`
- Reviewed U4 implementation commit: `362735b2b0b65ad45daf3bc580eb770544770339`
- Governing U4 profile commit: `6d9245ab60f044e9403ea7f28e655de90bb62bf4`
- Profile SHA-256: `0a2625f2a1ef97a14fc1abc0b1014c244c7464b2b4eed41eb503f565c8780e29`
- Dependency inventory SHA-256: `9e8ea67e9ef128ec3e34f651ae30b0fb3fe640455382448abaf71db2fd6e2997`
- Oracle contract SHA-256: `1d7a2b2b33d7a0891fec4eb6d5e8fa7672ac39978d90994f5aaf46d8b3355367`

The verifier enforces `U3 evidence -> U4 implementation -> U4 profile -> evidence checkout`
Git ancestry. It authenticates both the U3 root and portable bundle at the adopted U3 commit,
and requires every executing U4 dependency in the current checkout to equal its implementation
commit and embedded CAS bytes.

## Adopted evidence

- Root: `lab/qualification/registry/phase1_pairwise2_u4r1_draft.json`
- Portable bundle: `lab/qualification/portable/phase1_pairwise2_u4r1_draft.zip`
- Root file SHA-256: `82973fa07fc11faaedf429393f391d856cf16b6a9ac13ea24425e6ecaa8ca1b6`
- Evidence manifest SHA-256: `9fa7748add57b0a1cf8587acd189fd664fd7ca63eeff953155a55e67d8d4d79c`
- Portable bundle SHA-256: `09bfca221540f3e6ffb47f48876496e16476ae799aa575de830d517de3d8c92e`
- Bundle size: 57,702,821 bytes
- Assessment set SHA-256: `b134002887b589f122b4efff28d72d9ec16162ce0a95c06a885b0e7ef9bd2803`

Two independent clean-store builds produced byte-identical roots and bundles. Each build
performed a second production-dispatch live replay and required byte-identical traces. A third
empty-store restore reconstructed the exact portable member closure, performed full semantic
verification, and again live-replayed all 60 sealed inputs successfully.

## Adversarial controls

- Answerable traces require exact prompt-derived resolution calls, unique frozen people, complete
  frozen position rows, independent calculation, strict submit mapping, recorded acknowledgement,
  matching persistence, and exact budget accounting.
- Ambiguity traces require two exact prompt-derived multi-match sets, then exactly
  `{"refused": true}`, recorded acknowledgement, `no_answer` persistence, and typed
  `person_ambiguous` outcome.
- Portable verification is explicitly labeled semantic replay only. Production-origin
  certification requires `--live-replay`, which re-executes every sealed public input through
  `LabPublicExecutor` and requires byte identity.
- A must-kill test rejects a current-checkout verifier dependency that differs from the pinned
  implementation commit.

## Reproduction

```powershell
.venv\Scripts\python.exe -m lab.qualification.verify_u4_successor `
  --root lab/qualification/registry/phase1_pairwise2_u4r1_draft.json `
  --bundle lab/qualification/portable/phase1_pairwise2_u4r1_draft.zip `
  --store <empty-store> --repo . --live-replay
```

Expected summary:

```text
verified U4 successor draft: {'selected_answerable': 30, 'heldout_answerable': 23, 'selected_ambiguity': 7}; mode=live-production-replay; preflight=True; blockers=('external_adapter_lineage_completeness_unverified', 'independent_reviewer_approvals_missing')
```
