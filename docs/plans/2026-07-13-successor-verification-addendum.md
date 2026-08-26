# Successor verification corrective addendum — 2026-07-13

This record is append-only. It corrects two verification descriptions without rewriting the
adopted U3r1–U6r1 evidence or their governing predicates.

## U3r1 current-runtime authentication

The reproduction command in `2026-07-13-u3-successor-qualification-status.md` invokes the
legacy U3r1 verifier. That verifier proves semantic replay and equality between the frozen
implementation-commit blobs and embedded CAS objects. By itself, it does **not** prove that every
currently executing dependency still equals those frozen bytes. The earlier status description
was therefore too broad.

The required standalone entry point is now
`lab.qualification.verify_u3_successor_runtime`. Its reviewed audit implementation commit is:

`e88fc311f910707106a09dcb8272743c0608e0e0`

Before invoking the legacy semantic verifier, the audit fails closed unless:

- the local U3r1 root and bundle match their adopted SHA-256 identities and their exact bytes at
  evidence commit `ab49110be85335523ac90bab554acf1da44ea966`;
- the audit module and must-fire test match the exact audit implementation commit, which must be
  an ancestor of the executing checkout;
- the dependency inventory is canonical and contains exactly the frozen U3r1 dependency paths;
- for every path, implementation-commit bytes, embedded CAS bytes, and normalized current
  checkout bytes are identical; and
- the legacy semantic/commit-CAS verifier subsequently passes.

The adopted U3r1 evidence remains valid and unchanged. At the time this seam was found, every U3
dependency at current HEAD already matched the frozen implementation, and U4r1/U5r1/U6r1 each
independently authenticated their current nested runtime closure. The correction therefore adds
the missing standalone audit rather than manufacturing a new predicate, population, or result.

Verified empty-store command:

```powershell
.venv\Scripts\python.exe -m lab.qualification.verify_u3_successor_runtime `
  --root lab/qualification/registry/phase1_pairwise2_u3r1_draft.json `
  --bundle lab/qualification/portable/phase1_pairwise2_u3r1_draft.zip `
  --store <empty-store> --repo . `
  --audit-commit e88fc311f910707106a09dcb8272743c0608e0e0
```

Observed summary:

```text
verified U3r1 runtime-current: state=draft; items=37; blockers=('external_adapter_lineage_completeness_unverified', 'independent_reviewer_approvals_missing', 'production_public_tool_preflight_missing')
```

## U6r1 registry-injection test wording

The U6r1 status says its must-fire test uses a “genuine verifier-receipted” registry object. The
test actually bypasses construction with `object.__new__` to create a type-valid
`VerifiedCoverageRegistry` carrying substituted root and manifest identities. It proves that the
canary rejects wrong identities even when the injected object passes the runtime type check; it
does not independently prove acquisition of the private verifier receipt. Production U6r1 obtains
the real object from the fully verified U5r1 closure before applying the same identity pins. This
wording correction does not change the test result or U6r1 evidence.
