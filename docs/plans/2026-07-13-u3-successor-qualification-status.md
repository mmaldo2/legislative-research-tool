# U3 successor qualification status — 2026-07-13

## Verdict

**U3r1 substantive measurement qualification: PASS.** The corrected U3 authority is
deterministic, portable, and independently replayable. It supersedes the historical U3 closure
for downstream qualification work; it does not rewrite or relabel that historical DRAFT.

**Overall qualification state: DRAFT / not claim-eligible.** The successor deliberately retains
three downstream blockers:

- `external_adapter_lineage_completeness_unverified`
- `independent_reviewer_approvals_missing`
- `production_public_tool_preflight_missing`

U4 owns only the production-public-tool preflight. U8/U9 own external lineage and independent
approval. This status does not authorize claim-eligible Round 6 work.

## Frozen authority and commit ordering

- Governing predicate commit: `784c133bf28979041df0c7e1d6e073351f12a574`
- Reviewed implementation commit: `3b3ca1397541f0f8985cb75c6b6247348aa5569a`
- Spec SHA-256: `04ba37738872a3f2e2d3d68478640706dbb8c3e34602c3ca45648de23c9cc621`
- Preregistration SHA-256: `da279eec68f98306bb7d3c70e6b4f934a7993a9fbfbf43428de9c88a6399edaa`
- Dependency inventory SHA-256: `31c5b92dc3b63ae1efc9dfbc8d87bad59d576ac882ab9e7b520bfcbd1c99d353`

Git ancestry and committed bytes are checked as
`governing predicate -> implementation -> evidence checkout`. The implementation commit pins the
exact code and inputs used by replay. The preregistration Markdown and JSON spec are both
commit-byte-bound.

## Adopted evidence

- Root: `lab/qualification/registry/phase1_pairwise2_u3r1_draft.json`
- Portable bundle: `lab/qualification/portable/phase1_pairwise2_u3r1_draft.zip`
- Root file SHA-256: `e247ef74697a9f3bcb9d418b524ec354cb67cd1c4db36bbfe6381c8d1e48097e`
- Evidence manifest SHA-256: `12e8bdc02e01d7318c6945151f8e53c36f93102a14a086d015fd49d7fc628890`
- Portable bundle SHA-256: `211c083453ee0936f69f4f82ee8bd9ea7112f3c4a3e1720a365542da81e1dfbb`
- Bundle size: 59,837,056 bytes

Two independent clean-store builds produced byte-identical roots and bundles. A third empty-store
restore replayed the portable bundle successfully.

## Substantive gates

| Gate | Evidence | Result |
|---|---|---|
| Fresh population | 30 selected + 23 held-out answerables; 7 selected + 3 held-out valid ambiguity twins; zero rejected | PASS |
| Exposure | 68 selected legislators; all 68 are model-visible; zero supervised-target, unordered-construction, rendered-prompt, or pair-bound-gold overlap | PASS for construction-heldout/entity-exposed estimand |
| Authoritative source | Frozen stratified 59-event Clerk sample, 59/59 available and matching; exact 95% undetected-error upper bound 0.049507609888227 <= 0.05 | PASS |
| Authoritative item census | 30/30 selected answerables recomputed from the complete 1,210-event official Clerk XML closure | PASS |
| Task semantics | Legitimate zero-shared pair independently yields `{agreements: 0, shared_events: 0}` and is answerable, not a refusal | PASS |
| Boundary coverage | 11/11 frozen classes have source-bound witnesses | PASS |
| Shortcut screen | Maximum exact accuracy 2/30 = 0.06666666666666667 <= 0.25 | PASS |
| Ambiguity task envelope | Seven prompts parse through the production oracle surface as `Rep. {token}` pairs and use canonical `person_ambiguous` refusal reason | PASS |

Key CAS identities:

- Candidate ledger: `5abba18f9141f1e644ace7a61d1cdfc94949089922e2a3ecc170fd7d9e025f9b`
- Exposure audit: `665c48a0b094bfc8f9a2f789ab5feab9417801349504bf6fe8a2dd001383d6d2`
- Authoritative source audit: `37c6125f5efb2ef6096bc5a959beed3aec1cf1d7d59837f15c043f77e71e67df`
- Authoritative item audit: `dc7f1cab2fd768467e1bab116a6159411f96041c3db712280ac405c76213907a`
- Semantic contract audit: `f69568b4d47cd532f4e0fb013ddd920d2b8f7f0b9002f2c5d990d2ad52e5c84c`
- Boundary audit: `ce90751b6c64925efb6650691884e9c01d0b9e31fe6d2dfba0dda1ce13c13ca6`
- Shortcut audit: `00d6d6fb53d45e0085292f3c398fa36223867e8e9a5f4bcb3aff6823232ee005`

## Review incidents caught before evidence

The pre-evidence review found and fixed: incomplete preregistration byte binding; a silent
non-ID training-key omission path; inert source-error and boundary-minimum predicates; ambiguity
prompts and refusal labels outside the production task envelope; historical U4 current-checkout
AST substitution; mutable U4 dependency-policy tuples; historical U5 embedded-U4 substitution;
and a mistaken 64-character validator for this repository's 40-character Git object IDs.

The first official build attempt stopped at the Git-ID validator before reading or grading source
data. The corrected implementation was committed and the adopted builds used only
`3b3ca1397541f0f8985cb75c6b6247348aa5569a`.

## Reproduction commands

```powershell
.venv\Scripts\python.exe -m lab.qualification.build_u3_successor `
  --store <clean-store> --root <root.json> --bundle <bundle.zip> `
  --governing-commit 784c133bf28979041df0c7e1d6e073351f12a574 `
  --implementation-commit 3b3ca1397541f0f8985cb75c6b6247348aa5569a `
  --clerk-cache lab/runs/clerk_xml_cache

.venv\Scripts\python.exe -m lab.qualification.verify_u3_successor `
  --root lab/qualification/registry/phase1_pairwise2_u3r1_draft.json `
  --bundle lab/qualification/portable/phase1_pairwise2_u3r1_draft.zip `
  --store <empty-store> --repo .
```

Expected verifier summary:

```text
verified U3 successor draft: 37 items, substantive_pass=True; blockers=('external_adapter_lineage_completeness_unverified', 'independent_reviewer_approvals_missing', 'production_public_tool_preflight_missing')
```
