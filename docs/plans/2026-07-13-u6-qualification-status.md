# U6 Phase-1 pairwise2 qualification status

Status: **U6 implementation and deterministic evidence complete; Phase-1 candidate remains
DRAFT, analysis-only, and not claim-eligible**.

U6 consumes the exact U5 authority at commit
`ab0533df926bf2219d9f606da1955a6a3fd943e2` without rewriting U1–U5 evidence. The append-only
U6 root and portable closure are:

- `lab/qualification/registry/phase1_pairwise2_u6_draft.json`
- `lab/qualification/portable/phase1_pairwise2_u6_draft.zip`
- evidence-manifest SHA-256:
  `7546f77aad2776a6d73cb4147d57e235ff90c9a7b98d866a08db2328a402b7f3`
- root-file SHA-256:
  `aa093331a409dcba5f4ace25c21a3065ae2e6749474be601cea7570b3c07f67d`
- bundle SHA-256:
  `e318d517a587877724420226c516267169043c8e492ddd8c94b8236c2ce2dcb9`

Two independent builds produced identical manifest, root, and bundle identities. The offline
verifier restores the portable closure into an empty CAS, rebuilds it from the exact U5
predecessor, and rejects partial, tampered, extra-member, relabelled, noncanonical, stale, or
internally inconsistent evidence. The build and verification path made no provider calls and
incurred exactly $0 in model spend.

The deterministic canary reconstructs an acknowledged submission from raw model/tool
interactions drawn from the verified U5 portable authority. It reruns the production submission
mapper, grading, complete-coverage grounding, scoring, and typed outcome classification, then
compares the reconstructed answer, verdict, subscores, coverage, and terminal outcome with every
persisted field. Persisted verdicts are comparison targets, never replay authority.

Terminal classification authority is the backend-owned sidecar receipt, not the persisted verdict.
Replay rejects disagreement with the trace, unknown subtypes, and any contradiction between a
recorded acknowledgement and a non-success terminal label. It does not infer the fine-grained
non-success cause from model messages alone; U8 must challenge producer-side terminal receipts.

Run health consumes only the exact manifest-declared population and artifacts. It fails closed on
zero, missing, extra, duplicate, malformed, torn, noncanonical, hash-divergent, split-invalid,
unknown-subtype, replay-divergent, or post-first-row dependency-moved input and emits one canonical
structured health artifact. The first-row event binds the expected population, experiment
identity, first logical row, and load-bearing dependency digest. Qualified analysis refuses to
emit a result unless this exact health audit succeeds; historical or otherwise diagnostic-only
rows remain ineligible.

Training exposure is not accepted as a blanket assertion. The signed admission inputs bind the
complete exposure inventory and, for each adapted arm, the canonical corpus manifest, raw
canonical JSONL corpus, and semantic-population ledger. Health verifies hashes and sizes, exact
manifest-to-corpus and manifest-to-ledger linkage, row-level semantic entity keys and construction
tuples, and exact agreement among all three views before performing the evaluation/training split
audit. Missing, undeclared, malformed, substituted, or inconsistently linked exposure evidence is
a hard breach.

These checks prove internal closure of the declared, signed exposure inventory. They do not prove
that an external adapter lineage enumerated every corpus ever used to train the adapter. That
external completeness question remains the preserved model-visible-exposure blocker and must be
challenged and independently approved in U8/U9 before claim eligibility.

The U6 evidence closure records 20 killed mutations spanning population completeness, duplicate
and extra rows, malformed/torn/noncanonical rows, file hashes, message-stream reconstruction,
persisted answer/verdict/grounding/outcome divergence, unknown result subtypes, semantic split
overlap, post-first-row dependency movement, first-row boundary loss, apparatus exclusions,
pairing keys, and statistical-unit logic. The focused closure tests also prove deterministic
portable rebuild and empty-store verification.

U6 preserves all ten unresolved U5 blockers exactly:

- `boundary_evidence_incomplete`
- `fresh_post_predicate_population_required`
- `frozen_ambiguity_candidates_invalid`
- `independent_reviewer_approvals_missing`
- `model_visible_entity_exposure_policy_unresolved`
- `preregistered_authoritative_item_sample_missing`
- `preregistered_authoritative_source_sample_incomplete`
- `shortcut_policy_not_validated`
- `task_semantic_authority_unresolved`
- `zero_shared_contract_conflict_unresolved`

The authoritative-source sample is **1 present and 58 missing**. Any earlier prose describing this
as 59 of 59 missing is incorrect. U6 qualifies replay and population-health machinery; it does
not manufacture the missing substantive evidence or convert these blockers into hygiene notes.

The successor sequence is therefore mandatory: repair and freshly freeze the substantive task,
source, exposure, sampling, shortcut, ambiguity, and zero-shared contracts through a successor U3
cycle; rebuild U4, U5, and U6 against that authority; complete U7 executable experiment and claim
governance; complete U8 adversarial challenges; then obtain U9 independent approvals and adoption.
Only after that sequence may a claim-eligible Round-6 evaluation be admitted.

Offline verification:

```powershell
.venv\Scripts\python.exe -m lab.qualification.verify_u6 `
  --root lab\qualification\registry\phase1_pairwise2_u6_draft.json `
  --bundle lab\qualification\portable\phase1_pairwise2_u6_draft.zip `
  --store <empty-local-store> `
  --repo .
```
