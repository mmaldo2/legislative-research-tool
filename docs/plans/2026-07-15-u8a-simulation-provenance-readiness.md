# U8A simulation-provenance readiness record

Status: **PRE-FREEZE; DEVELOPMENT-ONLY; NOT CLAIM-ELIGIBLE.** U8 remains
**DRAFT/BLOCKED**. Round-6 execution, provider contact, paid evaluation, training,
and claim generation remain unauthorized.

This append-only record closes the U8A implementation question identified by the
U8 corrective addendum: a zero-provider simulation now has a structurally distinct
writer → persistence → integrity manifest → loader → semantic replay → health →
analyzer → reporting/admission path. It does not freeze a U8 profile and does not
promote simulation output into production/provider evidence.

## Bound authority and implementation

- fixed pre-implementation authority commit:
  `14a72ba4261d1f3ef3d9f5ad7123eb2e549684e1`
- corrected implementation commit:
  `d7a05b2db9e01be9ae3c1306f70b3521f8895751`
- scenario registry SHA-256:
  `8ee95c1e810158833e8d5421217ee3b757c67d130d41d381739c059017bb858a`
- mutation registry SHA-256:
  `f2fd881c6d8fc2af5c55e391662f80311eff9d8582d62fab500c297c209cf3c7`
- generator provenance: `deterministic_local_simulation`
- evidence class: `simulation_only`
- external provider calls: `0`
- external cost: `$0.00`

The public qualification entry point always requires a clean tracked repository at
the declared implementation commit. The authority commit is fixed in code, must
exist, and must be an ancestor of the implementation. Callers cannot override the
authority or supply dependency bytes. The manifest binds the exact committed bytes
of the registry, independent oracles, semantic probes, simulation provenance, and
development runner.

## Structurally separate evidence boundary

Simulation schemas inherit from a strict frozen `SimulationModel`, not the
production `AuthorityModel`. They permanently encode simulation provenance, no
provider contact, no provider turn, no production persistence receipt, no production
output, zero external calls, and zero external cost. Production parsers reject the
simulation call/report payloads, and the simulation parser rejects production-call
substitution.

Each persisted case contains raw deterministic probe input and an eight-record
simulation lifecycle with canonical UTC timestamps. Replay verifies case identity,
record order, links, acknowledgements, persistence, digests, and zero-provider
markers before re-executing the raw input. Scenario outcomes are produced by semantic
checks, including the existing independent strict-boolean, raw-twin, grounding,
lineage, exact-majority, and exact-McNemar oracles. Mutation controls and candidates
persist the same canary input. Replay activates a registry-bound faulty adapter only
for the candidate; operation/variant substitution raises instead of producing a kill,
and the rejection reason is selected by the executed semantic signature. An unequal
digest alone cannot produce a kill, and a surviving candidate blocks analysis.

## Exact scenario inventory

All 34 development scenarios matched their canonical class and reason in both runs:

1. `absent_fields` → `reject / absent_fields_rejected`
2. `ambiguity_fabrication` → `reject / ambiguity_fabrication_rejected`
3. `cancellation_boundary` → `reject / cancellation_boundary_rejected`
4. `context_exhaustion` → `reject / context_exhaustion_classified`
5. `correct_answer` → `pass / correct_answer_accepted`
6. `corrupt_row` → `reject / corrupt_row_rejected`
7. `duplicate_population_row` → `reject / duplicate_population_row_rejected`
8. `evaluator_exception` → `reject / evaluator_exception_classified`
9. `exposure_contamination` → `reject / exposure_contamination_rejected`
10. `extra_fields` → `reject / extra_fields_rejected`
11. `extra_population_row` → `reject / extra_population_row_rejected`
12. `incomplete_grounding` → `reject / incomplete_grounding_rejected`
13. `malformed_values` → `reject / malformed_values_rejected`
14. `missing_population_row` → `reject / missing_population_row_rejected`
15. `model_drift` → `reject / model_drift_rejected`
16. `multiple_submissions` → `reject / multiple_submissions_rejected`
17. `no_submission` → `reject / no_submission_rejected`
18. `over_refusal` → `reject / over_refusal_rejected`
19. `parser_exception` → `reject / parser_exception_classified`
20. `post_boundary_row` → `reject / post_boundary_row_rejected`
21. `reject_then_accept` → `reject / reject_then_accept_history_retained`
22. `rejection_exhaustion` → `reject / rejection_exhaustion_rejected`
23. `resumed_row` → `reject / resumed_row_rejected`
24. `runtime_drift` → `reject / runtime_drift_rejected`
25. `split_contamination` → `reject / split_contamination_rejected`
26. `timing_boundary` → `reject / timing_boundary_rejected`
27. `tool_exception` → `reject / tool_exception_classified`
28. `validator_exception` → `reject / validator_exception_classified`
29. `winning_acknowledgement_persistence_disagreement` →
    `reject / winning_acknowledgement_persistence_disagreement_rejected`
30. `wrong_analyzer_classification` →
    `reject / wrong_analyzer_classification_rejected`
31. `wrong_answer` → `reject / wrong_answer_rejected`
32. `wrong_pairing_key` → `reject / wrong_pairing_key_rejected`
33. `wrong_pooling` → `reject / wrong_pooling_rejected`
34. `wrong_statistical_unit` → `reject / wrong_statistical_unit_rejected`

## Exact mutation inventory

All 29 controls passed and all 29 activated candidates were killed with the exact
independently implemented reason in both runs:

1. `acknowledgement.persistence_disagreement` →
   `ack_persistence_mutation_rejected`
2. `adapter.identity_substitution` → `adapter_substitution_rejected`
3. `apparatus.exclusion_bypass` → `apparatus_exclusion_mutation_rejected`
4. `boolean.coercion` → `boolean_coercion_mutation_rejected`
5. `checkpoint.identity_substitution` → `checkpoint_substitution_rejected`
6. `claim.admission_bypass` → `claim_admission_bypass_rejected`
7. `corpus.identity_substitution` → `corpus_substitution_rejected`
8. `dependency.identity_substitution` → `dependency_substitution_rejected`
9. `evaluator.exception_fail_open` → `evaluator_exception_mutation_rejected`
10. `exposure.gate_bypass` → `exposure_gate_mutation_rejected`
11. `field_key.mapping` → `field_key_mapping_mutation_rejected`
12. `grounding.completeness` → `grounding_completeness_mutation_rejected`
13. `grounding.denominator` → `grounding_denominator_mutation_rejected`
14. `grounding.evidence_shape` → `grounding_evidence_shape_mutation_rejected`
15. `grounding.scope` → `grounding_scope_mutation_rejected`
16. `population.duplicate` → `duplicate_population_mutation_rejected`
17. `population.extra` → `extra_population_mutation_rejected`
18. `population.missing` → `missing_population_mutation_rejected`
19. `retry.behavior` → `retry_behavior_mutation_rejected`
20. `runtime.identity_substitution` → `runtime_substitution_rejected`
21. `split.hash_bypass` → `split_hash_mutation_rejected`
22. `statistics.exclusions` → `statistical_exclusion_mutation_rejected`
23. `statistics.floor` → `statistical_floor_mutation_rejected`
24. `statistics.margin` → `statistical_margin_mutation_rejected`
25. `statistics.pairing_key` → `statistical_pairing_mutation_rejected`
26. `statistics.pooling` → `statistical_pooling_mutation_rejected`
27. `statistics.unit` → `statistical_unit_mutation_rejected`
28. `twin.no_refused_key` → `no_refused_key_mutation_rejected`
29. `twin.raw_output_safety` → `twin_raw_output_mutation_rejected`

## Two-run deterministic evidence

Both commands exited `0` from a clean tracked tree at the exact implementation
commit and wrote to separate directories:

```powershell
.\.venv\Scripts\python.exe -m lab.qualification.u8a_development `
  --output-dir .tmp/u8a-d7a05b2-run-a `
  --repository-root . `
  --implementation-commit d7a05b2db9e01be9ae3c1306f70b3521f8895751

.\.venv\Scripts\python.exe -m lab.qualification.u8a_development `
  --output-dir .tmp/u8a-d7a05b2-run-b `
  --repository-root . `
  --implementation-commit d7a05b2db9e01be9ae3c1306f70b3521f8895751
```

Every corresponding artifact was byte-identical:

| Artifact | Bytes | File SHA-256 |
| --- | ---: | --- |
| `simulation-manifest.json` | 3,653 | `aa1c3f9efac54614c48261c86aabe868eec1f963b5dca8df9d64e0043546a62a` |
| `simulation-mutations.jsonl` | 268,386 | `71378a456813b1afd035b12f939f1d5bd41fa6b402a5e2a12ea6c831d17edde7` |
| `simulation-scenarios.jsonl` | 150,926 | `1402c15112e5251c65110514fe46ff274c39f7c21a2ffc91f9494a6b6a8b6d2d` |
| `u8a-development-admission.json` | 659 | `29a1fdab89059c4b11b32e943dde74c5be2859c0751b24aad658472f5192d9f6` |
| `u8a-development-report.json` | 27,834 | `baf0f2c8969fcd92e0e2d20ece08803a4da3e4c7be70a7ddcf87bd7aeaa0ded0` |

Canonical internal identities:

- manifest: `fa35c9f31a93d7c8ce87f96dfe0588bc5af6f9916e6bf2d7327314a2d7494153`
- report: `36824d589ee046b6d059bb9256b6294cc6497f028cc0c7d0661a8b7aacbbcd35`
- admission: `ba5043c77cdf50b3301c1a1ef782102c8a45f0a2e59e499f053d5e546af6f2e5`

Both reports contain `34/34` matched scenarios, `29/29` killed mutations,
`92` simulated calls, `0` external calls, `$0.00`, `claim_eligible = false`, and
`round6_execution_authorized = false`.

## Verification

Focused proof-first and clean-bound end-to-end suite:

```powershell
.\.venv\Scripts\python.exe -m pytest -q `
  --basetemp .tmp/pytest-u8a-focused-final `
  tests/test_lab/test_qualification_simulation_provenance.py `
  tests/test_lab/test_qualification_u8a_development.py
```

Result: `23 passed, 1 warning in 4.21s`. The warning is the pre-existing malformed
`.pytest_cache` path. Ruff passed across every changed U8A module and test.

Final bounded U8A and directly relevant qualification regression:

```powershell
.\.venv\Scripts\python.exe -m pytest -q `
  --basetemp .tmp/pytest-u8a-final-regression-d7a05b2 `
  tests/test_lab/test_qualification_simulation_provenance.py `
  tests/test_lab/test_qualification_u8a_development.py `
  tests/test_lab/test_qualification_canaries.py `
  tests/test_lab/test_qualification_canary_oracles.py `
  tests/test_lab/test_qualification_canary_support.py `
  tests/test_lab/test_qualification_matrix_boundary.py `
  tests/test_lab/test_qualification_round6_analysis.py `
  tests/test_lab/test_qualification_round6_execution.py `
  tests/test_lab/test_qualification_u8_blocked_status.py `
  tests/test_lab/test_round6_row_verification.py
```

Result: `112 passed, 1 skipped, 1 warning in 130.27s`. The skip is the explicitly
retired pre-U7r2 draft ledger-schema module whose active coverage moved to its
successor schema/executor tests; the warning is the same pre-existing malformed
`.pytest_cache` path. This is a bounded relevant regression, not a repository-wide
green claim.

The final bounded internal adversarial follow-up reported no findings after verifying
same-input mutant activation, operation/variant binding, cross-operation rejection,
semantic-signature reason selection, and canonical admission readback. No external
model or provider was used for that review.

## Readiness verdict and residual blockers

**U8A verdict: safe for a later U8C freeze review, with the limitations below.**
This means the structurally separate deterministic simulation path is coherent,
tamper-evident, replayed, fail-closed, repository-bound, and twice-run stable. It
does not mean that a profile has been frozen or that a governed U8 result exists.

Remaining blockers:

1. **U8B — external lineage.** The exact Round-6 candidate's base model, adapter,
   checkpoint, corpus, training configuration/runtime, provider package and endpoint,
   service-visible identity, no-fallback evidence, and applicable canary receipts
   remain unauthenticated.
2. **U8C — governed freeze and execution.** A later append-only profile must bind
   this reviewed implementation, exact inventories, semantic layers, inputs, schemas,
   commands, and two-run rule before outcomes. The governed battery must then run
   under that frozen authority; these pre-freeze development runs cannot be adopted
   retroactively.
3. The simulation path does not claim production provider calls, production turns,
   production billing, a real production `CanonicalGradedMatrix`, or the separately
   blocked authenticated real 381-row verifier.
4. U9 independent approvals remain required after U8 genuinely passes.

Until those blockers close:

- `u8_status = DRAFT/BLOCKED`
- `u8_complete = false`
- `claim_eligible = false`
- `round6_execution_authorized = false`
- governed U8 twice-run satisfied = `false`
