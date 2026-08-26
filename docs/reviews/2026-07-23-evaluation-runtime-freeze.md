# Evaluation runtime freeze

Status: **FROZEN FOR NEW SCIENTIFIC EXECUTION**.

The incident-specific runtime under `lab/qualification/` remains historical evidence and a
read-only compatibility source. It is not the active foundation for new evaluation work.

## Preserved evidence

- `lab/qualification/runs/u8b_gate2_active_primary_v1/`
- `lab/qualification/runs/u8b_gate2_active_replacement_v1/`
- Existing protocols, authorizations, journals, positions, raw captures, manifests, closures,
  portable bundles, registries, plans, and reviews

These artifacts keep their original bytes and scientific status. The clean evaluation core
may read named data files through a data-only decoder. It must not import or execute
`lab.qualification` modules, rewrite prior outcomes, or promote historical rows into new
certification evidence.

## Active boundary

New evaluation behavior lives under `lab/eval_v2/`. It may reuse independently characterized
domain data and pure algorithms, but it does not extend proposal, successor, grant, checkout
attestation, hash-chain journal, registry, closure, or incident-version machinery.

The first active population is limited to the 48 effective U8B
`lift.pairwise2_118house` rows:

- 38 `pairwise2_answerable`
- 10 `pairwise2_refusal`
- primary raw captures for positions 81–127, except that position 80 is supplied only by the
  preserved replacement run

The machine-readable inventory and independently readable source snapshot are qualification
inputs, not new evidence. If either cannot be resolved without the legacy runtime or a live
database, the clean path stops as `NOT_READY`.

The independently portable inputs are:

- `lab/eval_v2/fixtures/u8b_pairwise_inventory_v1.json` — data references and the 48-position
  slice boundary
- `lab/qualification/portable/u8b_topup_identity_freeze_v2.zip` —
  `selected_identities.jsonl`, `source_snapshot.jsonl`, and its manifest
- `lab/qualification/specs/u8b_gate2_pairwise_coverage.jsonl` — stable member IDs and complete
  pairwise evidence records
- `lab/qualification/specs/u8b_gate2_tool_snapshot.zip` — broader frozen product-tool view

The identity-freeze archive is readable with standard ZIP/JSON tooling. No live database or
legacy qualification import is needed to reconstruct the 48 task identities and source rows.

## Execution prohibition

No provider calls, credential resolution, Tinker control-plane calls, training, reserve,
U8C, Round 6, or paid execution are authorized by this freeze or by the clean-core
implementation plan.

## Active entrypoints

Provider-free qualification and replay use:

```text
.venv\Scripts\python.exe -m lab.eval_v2.feasibility
.venv\Scripts\python.exe -m lab.eval_v2.replay historical
.venv\Scripts\python.exe -m pytest tests\test_eval_v2 -q
```

The only prepared external entrypoint is the non-certifying two-route smoke:

```text
.venv\Scripts\python.exe -m lab.eval_v2.smoke --execute-paid-smoke
```

That command is not authorized by this document. It requires fresh, explicit user
authorization matching `lab/eval_v2/specs/pairwise_operational_smoke_v1.json` and refuses
to run when the paid-smoke flag is absent. It does not invoke the frozen qualification
runtime.
