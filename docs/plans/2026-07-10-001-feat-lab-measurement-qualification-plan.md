---
title: Lab Measurement-System Qualification - Plan
type: feat
date: 2026-07-10
topic: lab-measurement-qualification
artifact_contract: ce-unified-plan/v1
artifact_readiness: implementation-ready
deepened: 2026-07-10
product_contract_source: ce-brainstorm
execution: code
---

# Lab Measurement-System Qualification - Plan

## Goal Capsule

- **Objective:** Establish a default-deny qualification system that must approve every task, data source, gold path, tool surface, evaluator, analyzer, and experiment specification before it can support paid or confirmatory AI research.
- **Product authority:** This contract supersedes the assumption that registration, passing component tests, hashes, or prior use are sufficient evidence of measurement validity.
- **Open blockers:** Confirmatory work ultimately requires independent technical and task/data reviewers outside the relevant authorship chain; the repository can enforce and prepare those approvals but cannot manufacture their independence. Specialist legislative-domain review is required only when task meaning, source interpretation, or adjudication is genuinely contested.
- **Execution profile:** Implement one zero-spend vertical slice for `lift.pairwise2_118house` on the open-model/Tinker adapter candidate. Every other task, schema, backend, and paid stage remains `DRAFT` and fail-closed.
- **Tail ownership:** The coordinating implementer owns qualification schemas and every shared execution chokepoint through final integration. Isolated source/gold, oracle, challenge-fixture, and evidence-bundle units may be delegated only after their input/output contracts are frozen.

---

## Product Contract

### Summary

Build a qualification layer that treats every measurement component as untrusted until a versioned evidence bundle proves task validity, source reproducibility, gold correctness, tool-surface solvability, evaluator fidelity, analyzer replayability, and independent approval. Paid and confirmatory runners must refuse any component whose qualification is missing, stale, incomplete, or inconsistent with the frozen experiment.

### Problem Frame

Repeated reviews have found result-changing defects at different layers: silent model-to-evaluator coercion, ambiguous task construction, incomplete grounding, non-reproducible source state, and post-data analyzer repairs. Each repair addressed a discovered failure, but the program still relies on component tests and author judgment to infer that the assembled measurement system is valid.

The current protections are real but narrower than certification requires. The deterministic oracle returns stored gold rather than solving through the evaluated tool surface. Grounding can agree with an incomplete retrieved subset. Generic analysis validates hashes and splits but trusts persisted verdicts. Health checks can tolerate zero or torn rows without stopping execution. Dataset fingerprints cannot detect in-place source edits, and ignored raw rows prevent clean-clone reproduction.

The research program therefore needs a qualification boundary above individual tests. The boundary must catch both known incident classes and unknown failures that violate general invariants.

### Key Decisions

- **Default-deny qualification:** Existing and new task versions begin unqualified. Historical use or passing tests does not grandfather them into confirmatory work.
- **Qualification belongs to exact versions:** A task qualification binds prompt construction, gold generation, source state, public tool behavior, submission schema, grading, grounding, and canary expectations as one unit. A material change invalidates that unit.
- **Evidence completeness precedes grounded agreement:** An answer cannot be fully grounded merely because it matches a retrieved subset. The system must prove that the retrieval covers the requested universe.
- **Post-data semantic changes end certification:** Any change after the first row to generation, grading, grounding, loading, exclusion, aggregation, statistics, or verdict logic makes that run diagnostic-only. Append-only disclosure supports interpretation but does not restore certification.
- **Independent approval is a real boundary:** Certification needs separate technical-measurement and task/data approvals outside the relevant authorship chain. Specialist legislative-domain review is reserved for genuinely contested interpretation rather than every deterministic task.
- **Cost controls remain monotone:** Zero-cost qualification and deterministic canaries precede paid smoke tests. Trained-arm hard guards may stop spending early only when the stopping rule was frozen and failure cannot be repaired by later arms.
- **Prove one vertical slice before generalizing:** Phase 1 qualifies `lift.pairwise2_118house` on the open-model/Tinker adapter path. Every other task and backend remains explicitly `DRAFT` until equivalent evidence exists.

### Actors

- A1. **Research operator:** Defines the intended experiment and requests execution.
- A2. **Qualification runner:** Enforces task, data, evaluator, analyzer, environment, and evidence prerequisites before allowing execution.
- A3. **Measurement reviewer:** Independently reviews evaluator behavior, manifests, splits, analysis, statistics, and reproducibility.
- A4. **Task/data reviewer:** Independently reviews task meaning, prompt answerability, authoritative sources, gold, ambiguity, and tool sufficiency; specialist domain competence is required when interpretation is contested rather than for every deterministic task.
- A5. **Independent replicator:** Reconstructs a candidate result proposed for adoption from its portable evidence bundle in a clean environment.

### Qualification boundary

```mermaid
flowchart TB
  A[Content-addressed source state] --> B[Task contract and frozen items]
  B --> C[Independent gold triangulation]
  C --> D[Same-tool procedural oracle]
  D --> E[Evaluator fault injection and replay]
  E --> F[Executable experiment specification]
  F --> G[End-to-end deterministic canaries]
  G --> H[Independent technical and domain approvals]
  H --> I[Paid apparatus smoke]
  I --> J[Confirmatory model execution]
  J --> K[Portable evidence bundle and clean replication]
```

### Requirements

**Qualification registry and task validity**

- R1. One authoritative registry must cover every base and lift task version and expose `DRAFT`, `QUALIFIED`, `SUSPENDED`, or `RETIRED` qualification state with its bound evidence.
- R2. Production training-corpus export, paid evaluation, confirmatory analysis, and claim generation must reject absent, non-qualified, expired, suspended, or hash-mismatched task versions before model interaction or spend. An explicitly labeled qualification-only mode may generate `DRAFT` evidence, but its outputs must remain isolated from training and ineligible for research claims or later relabeling.
- R3. Each task version must define its intended construct, authentic research-workflow correspondence, authoritative interpretation, question-to-gold semantics, answerability and uniqueness rules, legitimate empty-answer behavior, refusal conditions, accepted answer shape, boundary classes, known shortcuts, permitted conclusions, prohibited conclusions, and known limitations.
- R4. Every frozen evaluation item must be checked through production entity resolution and public tools before execution; unintended ambiguity, missing evidence, payload truncation, non-unique gold, or an infeasible tool budget must prevent emission rather than become a post-hoc exclusion.
- R5. A portfolio completeness gate must enumerate every registered task and fail with the missing qualification dimensions rather than infer coverage from scattered test files.
- R6. Confirmatory item sets must receive an independent item-level audit of prompt meaning, answerability, expected evidence, gold, and refusal status before model outputs exist.
- R46. The candidate universe, construction procedure, deterministic sampling seed, and rejection rules must be frozen before item inspection. Every candidate and disposition must remain in an audit ledger; acceptance and rejection rates must be reported by task family and construction class, and independent review must sample both accepted and rejected items.

**Source and gold validity**

- R7. Certification must bind every source relation capable of affecting sampled items or gold to a read-only content-addressed snapshot or canonical export that detects in-place edits.
- R8. Source evidence must include schema identity, canonical row identity, ingest-code identity, upstream provenance, and enough material for another clone to regenerate every frozen prompt and gold.
- R9. Every qualified task must triangulate gold using the production method, a structurally independent recomputation, and deterministic checks against authoritative primary-source or manually reasoned evidence for every boundary class.
- R10. Agreement between implementations that share the same query structure or ingested source is not independent gold validation and must be labeled accordingly.
- R11. Gold dependency lineage must be mechanically enumerated and reject unapproved literals, tables, files, services, or other inputs in production gold paths.
- R12. Any source correction creates a new dataset version, invalidates affected task qualifications, and requires a fresh confirmatory item set and run.
- R47. Each qualified task must preregister a deterministic, source-stratified sample of ordinary frozen items for direct authoritative-source verification in addition to complete boundary-class checks. Any discrepancy must fail qualification and trigger a wider audit; planning must justify sample size against the tolerated undetected-error bound.

**Public-tool solvability and grounding completeness**

- R13. Each qualified task must have a deterministic black-box same-tool procedural oracle that receives only the exact rendered model prompt and public tool schemas, then resolves entities, retrieves and paginates evidence, computes, and submits through the same public tools, schemas, budgets, and payload limits used by evaluated models. Gold, generator parameters, canonical IDs, split or qualification labels, hidden item metadata, and item-specific lookup tables are prohibited inputs; the oracle input and dependency closure must be auditable and must generalize to held-out generated items.
- R14. Qualification must fail when the same-tool oracle cannot solve an answerable frozen item or can substantively answer an item designated as an unavoidable refusal.
- R15. Full grounding must require a verifiable coverage certificate for the requested evidence universe, including query identity and exhaustion or an equivalent count/set commitment.
- R16. Removing any relevant record from a complete evidence trace must reduce grounding or make it unavailable; it must not preserve full grounding unless the record is proven irrelevant.
- R17. Every task version must declare whether grounding is required, exempt, or unavailable. Unexplained grounding missingness on a grounding-required task is an apparatus failure, not a neutral score component.
- R18. Grounding eligibility and missingness must be audited by task and arm, with symmetry requirements frozen before execution.
- R48. The Phase 1 qualification envelope is `lift.pairwise2_118house` with its answerable items, ambiguity twins, dict-valued submission schema, pair-scoped grounding, split rules, analysis predicates, and open-model/Tinker adapter path. Full qualification applies inside this envelope; all other tasks, schemas, and backends remain `DRAFT` and unusable for certification until equivalent evidence is added.

**Evaluator and trace fidelity**

- R19. Model malformation, tool failure, evaluator failure, and apparatus failure must be distinct typed outcomes. Evaluator-owned exceptions or schema drift must never silently become `no_answer`, missing evidence, or model failure.
- R20. Submission acknowledgment must be equivalent to acceptance; every accepted submission must map to a non-empty persisted answer; and persistence must equal the declared winning acknowledgment.
- R21. Generated seam tests must cover every submission schema and backend inside the active qualification envelope across JSON types, missing and extra field patterns, refusal forms, and cancellation boundaries. Each newly admitted schema or backend must pass equivalent coverage before use.
- R22. Targeted mutation tests must prove the suite kills weakened boolean parsing, field-key checks, acknowledgment selection, persistence checks, grounding denominators, evidence scope, evaluator exception handling, split checks, hash checks, apparatus exclusions, and statistical-unit logic.
- R23. A deterministic trace auditor must reconstruct the winning answer from model interactions, rerun grading, grounding, scoring, and apparatus classification, and compare every persisted result field.
- R24. The trace auditor must fail on missing, duplicate, extra, malformed, torn, noncanonical, hash-divergent, split-invalid, or unknown-subtype rows.
- R25. Run health must consume manifest-declared expected populations, emit a structured artifact, and stop execution with a failing process status on any breach. Zero-row input and silently skipped rows can never be healthy.

**Executable experiment governance and statistics**

- R26. A single versioned machine-readable experiment specification must define the target estimand, exact claim text or stable claim identifier, inference population, qualified supporting task versions, permitted pooling and aggregation, prohibited generalizations, population, arms, source snapshot, hashes, statistical unit, outcomes, exclusions, margins, floors, tests, stopping rules, expected cells and rows, and spend ceilings.
- R27. Runner and analyzer must consume the same experiment specification; narrative preregistration must be generated from or cryptographically bind that specification rather than restate predicates independently.
- R28. Paid execution must reject an uncommitted or dirty specification, unexpected dependency closure, incompatible environment, changed source snapshot, changed task qualification, or incomplete expected population.
- R29. The complete dependency closure for generation and analysis must be bound to execution identity, including repository tree, manifests and loaders, analysis and health code, lockfiles, runtime, database schema, model and adapter identity, and available external-service version identifiers.
- R30. An append-only execution ledger must bind provider and local timestamps, repository identity, experiment-specification hash, task and dataset identities, request IDs, spend, and first and last row identities.
- R31. Split audits must cover exact semantic entities and construction tuples across all training corpora and evaluation sets. Certification may not use unaudited split declarations or blanket synthetic-item exemptions.
- R32. Analysis must enforce the declared experimental unit, pairing, family structure, missingness treatment, apparatus exclusions, and multiplicity policy from the executable specification.
- R33. Pooling across task families requires a frozen substantive and statistical justification plus family-level reporting; a pooled result cannot conceal a failed family guard.
- R34. Any post-first-row change to load-bearing semantic or analytical logic must automatically mark the run diagnostic-only and require a new specification version and fresh confirmatory sampling.
- R49. Generated reports must bind every conclusion to the experiment specification's licensed claim and visibly fail or reject language, aggregation, or generalization outside that scope.

**End-to-end qualification, independence, and evidence portability**

- R35. A frozen end-to-end canary battery must run through every backend inside the active qualification envelope, persistence, manifest loading, deterministic replay, and final analysis with exact expected classifications and verdicts. Out-of-envelope backends remain `DRAFT` until they pass the same battery.
- R36. Canaries must cover correct, wrong, over-refusal, ambiguity fabrication, malformed values, missing and extra fields, no and multiple submissions, reject-then-accept, rejection exhaustion, timing and cancellation boundaries, tool/parser/validator exceptions, context exhaustion, corrupt rows, population defects, model drift, and split contamination.
- R37. The complete deterministic qualification battery must reproduce its structured outputs twice before any paid smoke test.
- R38. Confirmatory execution requires signed technical-measurement and task/data approvals from reviewers outside the relevant implementation, task, gold, training, item-selection, and prior-adjudication authorship chain. Reviewers must receive independent instructions and raw evidence, disclose relevant conflicts, and have an escalation or veto path not controlled by the task author or research operator.
- R39. Review artifacts must identify reviewer identity and relevant competence, disclosed conflicts, independent instructions, inspected accepted and rejected items, source checks, independent recomputations, clean-clone results, disagreements, adjudications, approval time, and work performed. Specialist legislative-domain competence is required only for contested interpretations, subjective rubrics, conflicting sources, or unresolved legislative semantics.
- R40. Every adopted result must publish a content-addressed evidence bundle containing raw rows, source and task identities, experiment specification, environment and dependency locks, complete hashes, qualified analyzer, and generated report.
- R41. A documented clean-clone command must reproduce the adopted verdict and reported numbers from the evidence bundle without access to the original mutable database or ignored local files.

**Cost and launch control**

- R42. No paid model request may occur before registry, source, same-tool oracle, evaluator, replay, population, split, environment, and deterministic canary gates pass.
- R43. The first paid stage must be a small apparatus smoke whose only purpose is verifying the production service path and accounting, not estimating model performance.
- R44. Later paid stages may use trained-first guards and early stopping only for frozen monotone predicates whose failure cannot be repaired by unobserved arms.
- R45. Comparison arms, factorial experiments, and further training remain locked until the trained candidate can still satisfy every absolute safety and validity guard.
- R50. Before the Phase 1 reference task can become qualified, the complete workflow must reject a blinded challenge set containing concealed task-meaning, gold-uniqueness, source-corruption, tool-inaccessibility, ambiguity, incomplete-grounding, split-contamination, and analyzer-classification defects for the expected reasons. Challenge construction must be independent of the corresponding qualification-check implementation, and new incident classes must extend the challenge set.
- R51. Task qualification must document the intended capability, its correspondence to authentic research work, construct-irrelevant shortcuts, evidence that a simple shortcut policy cannot satisfy the task, and the exact inferential limits that follow. Domain-specialist review is required only when this argument depends on contested substantive judgment.

### Key Flows

- F1. **Qualify a task version**
  - **Trigger:** A task is registered or any bound component changes.
  - **Actors:** A1, A2, A3, A4.
  - **Steps:** Create the task contract and source snapshot; validate all frozen items; triangulate gold; run the same-tool oracle; run evaluator and replay canaries; record independent approvals; publish the qualification record.
  - **Outcome:** The exact version becomes `QUALIFIED`, or remains `DRAFT` with machine-readable missing evidence.
  - **Covered by:** R1-R25, R35-R39.
- F2. **Authorize a confirmatory run**
  - **Trigger:** A1 presents an executable experiment specification.
  - **Actors:** A1, A2.
  - **Steps:** Verify clean committed state, dependency closure, qualified tasks, source snapshot, semantic split disjointness, expected populations, deterministic replay, canaries, approvals, and spend controls.
  - **Outcome:** Paid execution is authorized only when all gates pass; otherwise it stops without spending.
  - **Covered by:** R26-R39, R42-R45.
- F3. **Adopt and replicate a result**
  - **Trigger:** A confirmatory run completes without a gate breach or post-data semantic change.
  - **Actors:** A2, A3, A5.
  - **Steps:** Replay every trace, run frozen analysis, build the portable bundle, reconstruct in a clean clone, and compare the exact verdict and numbers.
  - **Outcome:** The result is adopted only after replication succeeds; otherwise it is diagnostic.
  - **Covered by:** R23-R25, R34, R40-R41.
- F4. **Handle a post-data defect**
  - **Trigger:** A defect is discovered after the first row exists.
  - **Actors:** A1, A2, A3.
  - **Steps:** Mark the run diagnostic; preserve the original evidence; append the incident and correction; qualify the repair on synthetic evidence; freeze a new version and fresh item set.
  - **Outcome:** The old run remains interpretable but cannot certify a claim; a new run is required.
  - **Covered by:** R12, R34.

### Acceptance Examples

- AE1. **Covers R1-R2.** Given a registered template with passing unit tests but no qualification record, when a paid runner requests it, then execution stops before contacting the model service and names the missing qualification dimensions.
- AE2. **Covers R4, R6.** Given a frozen prompt whose displayed name resolves to two entities, when item qualification runs, then the item is rejected unless ambiguity and refusal are the intended reviewed construct.
- AE3. **Covers R7-R8.** Given an in-place edit that preserves table counts and maximum timestamps, when source identity is recomputed, then the dataset version changes and affected qualifications become stale.
- AE4. **Covers R9-R10.** Given production SQL and a second implementation that copies its joins and predicates, when gold evidence is assessed, then the second implementation does not satisfy independent recomputation.
- AE5. **Covers R13-R14.** Given an answerable item whose evidence is unavailable through the public tool or exceeds its payload limit, when the procedural oracle runs, then task qualification fails even though direct SQL knows the gold.
- AE6. **Covers R15-R16.** Given an answer that matches a cherry-picked subset of voting records, when grounding runs without a complete-scope certificate, then it cannot receive full grounding.
- AE7. **Covers R19-R20.** Given a tool acknowledgment of `recorded` whose mapper produces `no_answer`, when the submission seam executes, then the row is an apparatus failure and execution stops.
- AE8. **Covers R23-R25.** Given a persisted row whose verdict differs from deterministic replay, when health and analysis load it, then both fail nonzero and no result is emitted.
- AE9. **Covers R26-R28.** Given narrative preregistration that disagrees with the executable specification, when launch validation runs, then execution stops rather than choosing either predicate silently.
- AE10. **Covers R31.** Given distinct prompt text but an evaluation member/vote tuple that appears in training, when semantic split audit runs, then the task is rejected as contaminated.
- AE11. **Covers R34.** Given an analyzer defect corrected after rows exist, when the corrected analyzer produces the same verdict, then the original run remains diagnostic-only.
- AE12. **Covers R38-R39.** Given approvals from the task author and another agent operating under the same authored assumptions, when certification is requested, then the independence gate remains unsatisfied.
- AE13. **Covers R40-R41.** Given a fresh clone without the original live database, when the evidence bundle's replication command runs, then it reconstructs the exact adopted numbers and verdict or fails certification.
- AE14. **Covers R42-R45.** Given a trained arm that commits the first independently confirmed fabrication under a frozen zero-fabrication guard, when staged execution evaluates the guard, then later arms remain locked and no further performance-estimation spend occurs.
- AE15. **Covers R46.** Given repeated candidate generation that would replace rejected items until a target sample size is reached, when qualification runs, then every candidate and rejection remains visible and replacement cannot alter the frozen estimand.
- AE16. **Covers R13.** Given a procedural oracle that receives a canonical member ID absent from the rendered prompt, when qualification audits its inputs, then the task fails even if the oracle submits the correct gold through public tools.
- AE17. **Covers R2.** Given a `DRAFT` task in qualification-only mode, when its items are generated, then those artifacts are diagnostic, excluded from training and claims, and cannot be promoted into confirmatory evidence.
- AE18. **Covers R47.** Given an ingest error affecting ordinary records but no designed boundary class, when the stratified authoritative-source sample finds a discrepancy, then qualification fails and expands the audit.
- AE19. **Covers R50.** Given a polished evidence bundle with a concealed non-unique gold or incomplete-grounding defect, when the blinded challenge runs, then the workflow rejects it for the expected reason.
- AE20. **Covers R26, R49, R51.** Given a qualified pairwise2 result, when a report asserts that the model is generally reliable at legislative research, then report generation rejects or visibly flags the claim as outside the licensed inference.

### Success Criteria

- Every production template version appears in the qualification registry, and the completeness command reports no implicit or unclassified task surface.
- Paid runners demonstrably refuse every unqualified or stale task, incomplete population, dirty specification, unbound source, failed canary, and missing approval before external model interaction.
- The targeted mutation suite kills every listed load-bearing mutation class.
- The end-to-end deterministic battery reproduces exact classifications and verdicts twice across every backend in the active qualification envelope.
- The blinded seeded-defect challenge rejects every invalid package for the expected reason before the reference task can become qualified.
- The Phase 1 pairwise2 envelope can be regenerated, replayed, analyzed, and independently reproduced from a portable bundle in a clean clone while every out-of-envelope task and backend remains visibly `DRAFT`.
- No confirmatory claim depends on persisted verdicts that were not deterministically replayed.
- No generated report exceeds the task qualification's and experiment specification's licensed inference.
- Further Round 6 work remains blocked until its exact task versions and experiment specification satisfy this contract.

### Scope Boundaries

- New task families, additional fine-tuning, matched tool-surface factorials, and further Round 6 paid evaluation are deferred until the qualification system admits them.
- This phase establishes reliable measurement for qualified tasks; it does not by itself establish generalization to other legislative domains, models, jurisdictions, or real users.
- Existing protections remain usable when they satisfy this contract; wholesale replacement of the harness is not required.
- The system prepares and enforces independent review evidence but does not claim an AI-authored approval is equivalent to an independent human domain review.

### Dependencies and Assumptions

- Official legislative source material must remain obtainable for the selected qualification samples or be preserved in the content-addressed source bundle.
- The first implementation may qualify a narrow task subset while leaving the rest explicitly `DRAFT`; completeness means every task is classified, not that every task passes immediately.
- Raw evidence may require a content-addressed artifact store rather than ordinary Git, but adopted results must remain accessible and independently retrievable.
- The current `r5gate1` result is diagnostic evidence under the strict correction policy because analyzer logic changed after rows existed.

### Sources and Research

- `lab/README.md` documents the current hash surfaces and the limitation that dataset fingerprints do not reproduce in-place source state.
- `lab/templates.py` and `lab/experiments/lift_instances.py` contain the current base and lift task registries.
- `lab/grounding.py`, `lab/solvers.py`, `lab/harness.py`, and `lab/scoring.py` define the current submission, grounding, persistence, and scoring boundaries.
- `lab/experiments/run_health.py`, `lab/experiments/lift_analysis.py`, and `lab/manifest.py` define current health, integrity, split, and provenance behavior.
- `tests/test_lab/test_gold_fixtures.py`, `tests/test_lab/test_lift_pairwise_validate.py`, `tests/test_lab/test_briefing.py`, `tests/test_lab/test_submit_seam.py`, and `tests/test_lab/test_no_fixture_imports.py` illustrate existing validation strengths and coverage gaps.
- `docs/plans/2026-07-10-rev6.2-r5gate1-recert-prereg.md` and its append-only analyzer corrections provide the immediate governance evidence for the strict post-data policy.

---

## Planning Contract

### Product Contract preservation

The Product Contract above is authoritative and preserved verbatim. Implementation units organize delivery but do not narrow, renumber, reinterpret, or supersede R1-R51, F1-F4, AE1-AE20, the success criteria, or the scope boundaries. If implementation convenience conflicts with the Product Contract, the implementation must change. Traceability in each unit names the requirements it advances; omission from a unit does not waive a requirement.

For implementation traceability, U3 and U4 extend F1's task-qualification coverage to R46-R48, while U8 and U9 extend it to R50-R51. This supplements F1's preserved coverage line without modifying the Product Contract.

### Phase 1 deliverable

Phase 1 delivers a default-deny qualification kernel and proves it on exactly one candidate envelope: `lift.pairwise2_118house`, including answerable items, ambiguity twins, dict-valued submission, pair-scoped complete grounding, `dev`/`eval` split rules, and the open-model/Tinker adapter surface. The candidate may finish as `DRAFT`; successful implementation means the system correctly determines and explains its status, not that it forces qualification.

No implementation or verification step in this plan authorizes a Tinker request. Sampling preflight, paid apparatus smoke, model comparison, training, and performance estimation remain locked. Tests must use deterministic fakes or recorded fixtures.

### Key Technical Decisions

- **Append-only CAS registry:** Qualification state is derived from immutable, content-addressed records linked by predecessor/supersession identity. This makes corrections visible, prevents quiet rewrites, and permits historical reconstruction.
- **Authority versus discovery:** An immutable `QualificationRecord` and its verified evidence closure are the authority for qualification. The registry is only a discovery/index surface mapping component identities to record digests; deleting, rebuilding, or corrupting the index cannot create authority, and every lookup must verify the referenced record and closure.
- **Content-addressed dependency closure:** Task, source, gold, tool schema, grader, grounding, replay, health, analyzer, runtime, lockfile, model/adapter identity, and specification are bound by canonical hashes. A material byte change creates a new identity and invalidates affected qualifications.
- **Digest references across layers:** `ExperimentSpec` references exact qualification, source, task, and predicate digests rather than mutable names. `RunManifest` records the resolved spec digest and complete resolved qualification/dependency closure used at launch; neither manifest parameters nor registry aliases may substitute for those digests.
- **Distinct qualification artifact class:** Qualification-only evidence lives beneath `lab/qualification/artifacts/`, carries a diagnostic execution mode, and cannot be renamed, copied, or promoted into training or confirmatory evidence. Separation is structural as well as descriptive.
- **Central admission:** One authorization API is called from generation, training export, matrix execution, analysis, and reporting. The paid matrix seam checks authorization before backend construction or preflight, preventing policy drift among round-specific runners.
- **Pairwise2-only Phase 1 envelope:** Only `lift.pairwise2_118house` plus its dict submission schema and open-model/Tinker adapter candidate may accumulate qualification evidence. The slice exercises ambiguity, persistence, pair scope, completeness, splits, and analysis while keeping every other surface explicitly `DRAFT`.
- **Frozen candidate universe with no silent top-up:** Candidate construction, seed, disposition rules, and target population freeze before inspection. Rejections remain in the ledger and are not invisibly replaced until a desired sample size is reached; any replacement policy must itself be preregistered and reported.
- **Structurally independent gold:** Production SQL, a row-oriented recomputation over the canonical export, and authoritative-source checks are separate evidence. Agreement between queries sharing joins or the same unverified ingest is not independent validation.
- **Constrained black-box oracle:** The procedural oracle receives only the rendered prompt and public tool schemas, uses production limits/execution, and is dependency-audited. It cannot use gold, generator metadata, canonical IDs, or item lookup tables.
- **Coverage certificates before grounding:** Pairwise grounded correctness requires a verifiable commitment to the complete requested evidence universe and exhaustion, not agreement with a retrieved subset.
- **Deterministic replay over persisted verdict trust:** Every adopted row is reconstructed from acknowledged interactions and regraded/regrounded/reclassified. Divergence is an integrity failure; analysis never repairs rows silently.
- **One executable `ExperimentSpec`:** Runner, health, analyzer, stopping logic, and reporter consume one canonical specification containing the population, statistics, guards, spend ceiling, estimand, and claim license. Narrative text binds the spec rather than reimplementing it.
- **Explicit first-row events:** The execution ledger records the first persisted row as the irreversible boundary. Any subsequent semantic change to generation, grading, grounding, loading, exclusion, aggregation, statistics, or verdict logic marks that execution diagnostic-only.
- **Separate lifecycles:** Component qualification (`DRAFT` → `QUALIFIED`/`SUSPENDED`/`RETIRED`), execution (`PLANNED` → `AUTHORIZED` → `STARTED` → `COMPLETE`/`DIAGNOSTIC`/`ABORTED`), and result adoption (`CANDIDATE` → `REPLICATED` → `ADOPTED`/`WITHDRAWN`) are distinct state machines. A qualified component does not authorize a run, and a completed run does not adopt a result.
- **Two-phase atomic promotion:** Writers first create the complete immutable closure in a staging directory, fsync/verify every digest and invariant, then atomically publish a small pointer or append-only promotion event. Recovery is idempotent: an unpublished complete stage may be reverified and promoted, while partial stages and pointers without valid closures confer no state.
- **Dependency-DAG invalidation and TOCTOU defense:** Records enumerate a dependency DAG; suspension, withdrawal, replacement, or digest movement invalidates every transitive dependent for new admission. Admission resolves and verifies the DAG initially, then rechecks the exact closure immediately before the first provider request and before every later paid stage so cached qualification cannot survive a concurrent suspension.
- **Local pluggable artifact backend:** Phase 1 uses an atomic local CAS rooted at `lab/qualification/artifacts/` behind a small storage interface. Bundle identity and validation must not depend on storage location, allowing later migration to object storage without changing evidentiary semantics.
- **Challenge authorship separation:** Blinded invalid packages are authored or frozen independently of the corresponding qualification checks. Implementers may know challenge classes but cannot tune checks to concealed instance labels.

### Dependency and state model

```mermaid
flowchart LR
  D["DRAFT registry record"] --> Q["Qualification-only evidence"]
  Q --> S["Source + candidate + gold"]
  S --> O["Black-box oracle"]
  O --> G["Coverage grounding + typed outcomes"]
  G --> H["Replay + hard health"]
  H --> E["ExperimentSpec + claim license"]
  E --> C["Canaries + mutations + blinded challenges"]
  C --> B["CAS bundle + clean-clone replay"]
  B --> A["Independent approvals"]
  A --> X["QUALIFIED exact version"]
  X --> P["Separately authorized paid smoke"]
```

`SUSPENDED` and `RETIRED` are terminal for admission until a new append-only record creates a distinct eligible version. Staleness in any bound dependency returns the exact version to fail-closed admission; it does not mutate historical state. The first-row event belongs to an execution, not a task qualification, and permanently determines whether later corrections require a fresh run.

Component records, execution ledgers, and result-adoption events use separate namespaces and event types. Promotion in any lifecycle follows the same two-phase rule: stage and verify the complete closure, then atomically publish its digest. Discovery indexes are rebuildable from published events. Withdrawal or suspension appends a new event and invalidates dependent admission without rewriting the record, execution, bundle, or previously reported history.

### Implementation risks

- A large shared-chokepoint diff could create a new seam failure; schema-first sequencing and single-owner integration are mandatory.
- Canonical source exports may be large. Streaming canonicalization and section hashes must avoid loading the full vote corpus in memory while retaining portable rows.
- A same-tool oracle can accidentally gain privileged metadata through Python object references; dependency auditing and a serialized prompt/schema boundary are required.
- Compatibility paths for historical traces could weaken strict new validation. Compatibility must be explicit, read-only, and never confer qualification.
- Mutation coverage can become cosmetic if mutations do not reach production paths. Each mutation must demonstrate that the unmutated full-path fixture passes and the targeted weakened implementation fails.
- Local CAS retention can consume disk and be accidentally cleaned. Atomic writes, verification, retention documentation, and later pluggable remote storage are required.
- Human approvals remain an external dependency. Their absence is an expected `DRAFT` outcome, not permission to synthesize or bypass them.

### Deferred follow-up

- Qualifying additional tasks, schemas, or backends after the pairwise2 vertical slice proves the kernel.
- Selecting and operating a durable remote/object artifact store; Phase 1 only defines the pluggable backend and local CAS semantics.
- Paid Tinker apparatus smoke, model comparison, factorial experiments, retraining, and performance claims.
- Broad construct-validity and user-validity studies beyond the precise pairwise2 claim license.
- Automated external reviewer identity verification or signing infrastructure beyond content-addressed approval records.

### Package and artifact layout

- Create `lab/qualification/` as the reusable kernel rather than adding more round-specific branches:
  - `models.py` for Pydantic qualification identities, states, typed outcomes, approvals, and artifact references.
  - `canonical.py` for canonical JSON/JSONL bytes and SHA-256 content identities.
  - `registry.py` for append-only records, state derivation, staleness, and portfolio completeness.
  - `admission.py` for qualification-only versus production authorization.
  - `source_snapshot.py` and `gold_audit.py` for the Phase 1 source, lineage, candidate, and gold evidence.
  - `oracle.py` for the black-box same-tool procedural oracle.
  - `replay.py` and `health.py` for deterministic row replay and manifest/spec-backed population health.
  - `experiment_spec.py` and `reporting.py` for executable predicates and claim licensing.
  - `canaries.py`, `challenges.py`, and `evidence.py` for deterministic qualification, seeded defects, portable bundles, and offline replication.
  - `cli.py` for explicit qualification-only, validate, bundle, and replicate commands.
- Store reviewed immutable inputs under `lab/qualification/registry/`, `lab/qualification/specs/`, and `lab/qualification/challenges/`. Records are append-only: corrections create new content-addressed records and supersession links; code must never rewrite an adopted record in place.
- Store generated qualification output beneath a structurally separate `lab/qualification/artifacts/<sha256>/` content-addressed root. Qualification-only rows must not use training-corpus paths or ordinary confirmatory run names. Raw adopted evidence must be included in its bundle even when `lab/runs/*.jsonl` is ignored.
- Use canonical UTF-8 JSON with sorted keys and a terminal newline, and canonical JSONL with independently sorted rows where ordering is not semantically meaningful. Content identity is SHA-256 of canonical bytes.
- Add focused tests as `tests/test_lab/test_qualification_*.py`; extend existing tests only where a shared chokepoint changes.

### Ownership and merge discipline

- **Coordinator-owned throughout:** `lab/qualification/models.py`, `canonical.py`, `registry.py`, `admission.py`, `experiment_spec.py`, and shared edits to `lab/trace.py`, `lab/manifest.py`, `lab/harness.py`, `lab/ablation.py`, `lab/solvers.py`, `lab/openmodel_driver.py`, `lab/grounding.py`, `lab/experiments/lift_analysis.py`, and training exporters. These define cross-unit schemas or paid/execution chokepoints and must not receive concurrent edits from separate agents.
- **Safe isolated delegation after schemas freeze:** source snapshot and independent gold audit; black-box oracle; blinded challenge fixtures; portable evidence/clean-clone tooling. Each delegated owner works only in its assigned new modules and tests until coordinator integration.
- **Single-owner coupled unit:** replay and health share the typed outcome and `ExperimentSpec` population contracts and should be implemented or integrated by one owner.
- Delegated work must return canonical fixture artifacts, tests, and a dependency inventory. The coordinator performs all imports into shared chokepoints and the final full-suite validation.

### Architectural constraints

- `lab/ablation.py::run_matrix` is the central paid matrix admission seam. Qualification must be checked there before structural/sampling preflight can contact an external service.
- `lab/harness.py::prepare_run` is the central generation/context seam. It must distinguish isolated qualification-only generation from production research execution.
- All training exporters, beginning with `lab/experiments/sft_corpus.py`, must call the same admission API; a `DRAFT` artifact cannot become training data.
- `lab/manifest.py::RunManifest` remains the crash-safe run index, but a typed `ExperimentSpec` and qualification identities become authoritative. Untyped `params` must not carry independent copies of load-bearing predicates.
- `lab/trace.py::TraceRecord` remains the only persisted row schema and `write_trace` remains the only writer. Typed outcome migration must be additive until all consumers are migrated.
- Existing `round6_twin_intake.py` candidate regeneration and `structural_overlap_audit.py` overlap gates should be reused, then extended with the frozen candidate universe and disposition ledger.
- Existing `dataset_fingerprint()` is retained as telemetry only. It cannot satisfy source reproduction because it misses in-place edits.
- Existing `run_health.py` remains historical tooling; qualification health must consume the exact manifest/spec population, reject malformed rows, emit structured output, and fail nonzero.

## Implementation Units

### U1. Freeze the qualification schemas and append-only registry

**Goal:** Establish the immutable vocabulary, identities, state machine, and complete default-deny inventory on which every later unit depends.

**Requirements:** R1, R5, R12, R29, R34, R38-R40; F1, F4; AE1, AE3, AE11, AE12.

**Dependencies:** None. This unit freezes canonicalization, identity, state, approval, artifact-reference, and execution-mode contracts before parallel implementation begins.

**Files:** create `lab/qualification/__init__.py`, `lab/qualification/models.py`, `lab/qualification/canonical.py`, `lab/qualification/registry.py`, and records under `lab/qualification/registry/`; create `tests/test_lab/test_qualification_models.py` and `tests/test_lab/test_qualification_registry.py`; modify `lab/manifest.py` only after the schema is stable.

**Approach:**

- Define exact task/component identities, `DRAFT`/`QUALIFIED`/`SUSPENDED`/`RETIRED`, evidence-dimension statuses, immutable artifact references, supersession, expiration, typed reviewer approvals, and an execution mode enum.
- Make authoritative state derive from immutable `QualificationRecord` closures and append-only promotion events; treat the registry as a rebuildable discovery index only. Reject duplicate identities with divergent bytes, missing predecessors/evidence, cycles, backward state transitions, stale bound hashes, and edits to adopted records.
- Implement two-phase promotion: write the full closure to staging, durably verify it, then atomically publish the digest pointer/event. Recovery after interruption must be idempotent, concurrency-safe, and incapable of treating an absent/dangling pointer or partial stage as qualified.
- Model the dependency DAG and transitive invalidation separately from component, execution, and result lifecycles.
- Seed the portfolio from both current task registries. Add one Phase 1 candidate record for `lift.pairwise2_118house`; mark every other task/schema/backend explicitly `DRAFT` with missing dimensions.
- Implement a completeness command that fails on unregistered surfaces and names every missing dimension.
- Extend manifest provenance to bind the exact registry record and specification identities. Avoid silently growing another untyped parameter convention.

**Test Scenarios:** Canonical round-trip; one-byte dependency movement; divergent duplicate identity; missing/cyclic predecessor; missing evidence; illegal transition; expired/suspended record; unregistered task/schema/backend; historical record reconstruction; missing approval dimensions; crash after each staging/verification/pointer/event write; absent or dangling pointer; concurrent promotion of identical and divergent records; truncated or reordered event; stale discovery index; idempotent recovery from every recoverable intermediate state.

**Verification:** Authoritative records and promotion events round-trip canonically, detect one-byte changes, report full portfolio classification through a rebuildable index, and confer no implicit qualified state. Run `tests/test_lab/test_qualification_models.py` and `tests/test_lab/test_qualification_registry.py`; inject a crash after every write boundary; rebuild the index; recover twice; and verify byte-identical final authority with no orphan, partial, concurrent, truncated, reordered, or missing-evidence promotion admitted.

**Ownership:** Coordinator only. These schemas are the merge boundary for all delegated work; no subagent edits shared models or registry semantics after freeze without coordinator approval.

### U2. Enforce central admission and qualification-only isolation

**Implementation status (2026-07-11): COMPLETE.** Central admission, exact runtime-envelope
binding, immutable input snapshots, diagnostic namespace isolation, crash-safe paid/corpus resume,
training-stream binding, and machine-checked side-effect coverage are implemented. Offline
verification: 828 passed, 10 environment-dependent skips; no provider or paid calls were made.

**Goal:** Make every production generation, export, paid-evaluation, analysis, and reporting path fail closed through one authorization decision while retaining a permanently diagnostic qualification-only path.

**Requirements:** R2, R21, R28, R42-R45, R48; F1, F2; AE1, AE7, AE14, AE17.

**Dependencies:** U1 state, identity, artifact-reference, and execution-mode schemas.

**Files:** create `lab/qualification/admission.py`; modify `lab/harness.py`, `lab/ablation.py`, `lab/experiments/sft_corpus.py`, other corpus exporters found by inventory, `lab/openmodel_driver.py`; create `tests/test_lab/test_qualification_admission.py`; extend `test_run_cli.py`, `test_sft_exporter.py`, and `test_openmodel_driver.py`.

**Approach:**

- Add one authorization API taking execution mode, task version, tool/schema/backend identities, registry record, and optional `ExperimentSpec`.
- Production training export, paid evaluation, confirmatory analysis, and claim generation require exact `QUALIFIED` identities. Qualification-only mode may generate `DRAFT` evidence only under `lab/qualification/artifacts/`, labels every row/artifact diagnostic, and cannot be resumed or relabeled as confirmatory.
- Call admission before solver/backend construction and before `preflight_tinker_sampling`; a denied request must make zero external calls and zero spend-meter changes.
- Resolve and verify the full dependency DAG rather than trusting cached registry state. Recheck the same resolved digests immediately before the first provider request and before every later paid stage; a suspension, withdrawal, replacement, or stale dependency at either point aborts before the request.
- Inventory all training exporters and make them use the same API. Add negative tests proving qualification-only rows cannot be exported.

**Test Scenarios:** Missing/DRAFT/suspended/stale task; stale cached qualification; component suspended before request; suspension injected between authorization and provider call; suspension before a later paid stage; transitive dependency withdrawal; out-of-envelope backend; hash mismatch; dirty or absent spec; attempted training export of qualification-only rows; attempted relabel/resume; monkeypatched sampling/backend counters; valid qualification-only generation into the isolated root.

**Verification:** Attempts to use any out-of-envelope task, backend, stale record, dirty spec, or qualification-only artifact in production fail before interaction or spend. Tests assert zero backend calls and zero spend-meter movement for every denial.

**Ownership:** Coordinator owns `admission.py` and all shared imports. A subagent may inventory exporters read-only, but only the coordinator edits `harness.py`, `ablation.py`, exporters, and `openmodel_driver.py`.

### U3. Freeze pairwise2 candidates, source state, lineage, and gold evidence

**Goal:** Create a portable, auditable evidentiary basis for exactly which Phase 1 items exist, which were rejected, what source rows determine them, and why their gold is correct.

**Requirements:** R3-R12, R31, R46-R48, R51; F1, F4; AE2-AE5, AE10, AE15, AE18, AE20.

**Dependencies:** U1 canonical artifacts/registry; U2 qualification-only isolation. Source and candidate artifacts must exist before oracle or grounding qualification.

**Files:** create `lab/qualification/source_snapshot.py`, `lab/qualification/gold_audit.py`, Phase 1 inputs under `lab/qualification/registry/` and `lab/qualification/specs/`, and generated CAS artifacts; modify `lab/experiments/round6_twin_intake.py` and, only if necessary, `lab/experiments/lift_instances.py`; create `tests/test_lab/test_qualification_source.py`, `tests/test_lab/test_qualification_gold.py`, and `tests/test_lab/test_qualification_candidates.py`.

**Approach:**

- Freeze candidate universe, construction procedure, seed, rejection predicates, and every accepted/rejected disposition before item inspection. Report rates by construction class and retain both accepted and rejected candidates for audit sampling.
- Produce a read-only canonical source export containing every source row and field reachable by either the Phase 1 gold path or the public tool path, including `people`, membership/party, vote-event, and vote-record dependencies. Bind schema and migration digests, ingest-code digest, exact gold-query digest, public-tool query digest, precompute-code/config/output digests, and upstream-source identities.
- Mechanically record gold dependency lineage and reject undeclared tables, files, literals, or services.
- Keep production `_pairwise_gold` as one method. Add a structurally independent row-oriented recomputation over the canonical export, not a copied SQL join.
- Add complete boundary-class checks and a preregistered deterministic ordinary-item sample stratified across the relevant Congress/session/source partitions. Bind authoritative artifacts and comparisons; any discrepancy fails qualification and expands the audit.
- Test in-place source edits that preserve counts and maximum timestamps, non-unique gold, unintended ambiguity, missing source rows, changed rejection rules, and silent candidate replacement.

**Test Scenarios:** In-place edit preserving counts/max dates; reordered export rows; undeclared table/file/literal; copied SQL joins masquerading as independent gold; ordinary-record ingest error; non-unique gold; intended versus unintended ambiguity; changed rejection rule; silent top-up/replacement; regeneration without Postgres.

**Verification:** Prompts and gold regenerate from the frozen export without the mutable database, and production, independent, and authoritative checks agree for the reviewed evidence. Canonical export, candidate ledger, and audit report regenerate byte-identically.

**Ownership:** Safe isolated subagent after U1/U2 contracts freeze, limited to `source_snapshot.py`, `gold_audit.py`, immutable evidence, and their new tests. Coordinator alone integrates changes to `round6_twin_intake.py` or `lift_instances.py`.

### U4. Implement the black-box same-tool procedural oracle

**Goal:** Demonstrate that answerable pairwise2 items can be solved, and ambiguity items refused, using exactly the information and public tool surface available to the evaluated model.

**Requirements:** R13-R14, R21, R35, R48; F1; AE5, AE16.

**Dependencies:** U1 schemas, U2 isolated execution, U3 frozen prompts/source/gold and held-out generator contract.

**Files:** create `lab/qualification/oracle.py`; reuse public schemas/execution from `lab/solvers.py`; create `tests/test_lab/test_qualification_oracle.py`.

**Approach:**

- Give the oracle only the exact rendered prompt and public tool schemas. Deny `Instance.params`, gold, generator parameters, canonical IDs, split labels, qualification labels, and item-specific lookup tables.
- Resolve displayed entities, retrieve/paginate evidence, compute pairwise counts, and submit through the same public executor, payload limits, turn/tool budgets, and dict schema as the evaluated model.
- Log canonical inputs, calls, observations, calculation trace, acknowledgement, persistence result, and dependency closure.
- Require success on answerable frozen and held-out generated items and correct refusal on intended ambiguity twins. Fail when evidence is inaccessible, truncated, or budget-infeasible.

**Test Scenarios:** Successful answerable item; correct ambiguity refusal; canonical-ID/gold/params injection; hidden object reference; incomplete pagination; unavailable evidence; payload/turn-budget infeasibility; held-out item defeating a lookup table; acknowledgement/persistence mismatch.

**Verification:** The oracle proves solvability from public information without privileged dependencies; prohibited-input injection and hard-coded-item policies are killed by tests. Audit output lists only prompt, schemas, public calls, and declared runtime dependencies.

**Ownership:** Safe isolated subagent owns only `oracle.py` and its tests after U3 artifacts freeze. Coordinator owns any modification to `solvers.py` or the public executor.

### U5. Add coverage-certified pairwise grounding and typed outcomes

**Goal:** Prevent subset-shaped evidence from receiving full grounding and make every failure attributable to model, tool, evaluator, or apparatus without silent coercion.

**Requirements:** R15-R22, R35-R36, R48; F1, F4; AE6, AE7, AE16.

**Dependencies:** U1 outcome/certificate schemas, U3 frozen evidence universe, U4 public-tool trace contract.

**Files:** extend typed outcome definitions in `lab/qualification/models.py`; modify `lab/grounding.py`, `lab/trace.py`, `lab/solvers.py`, `lab/openmodel_driver.py`, `lab/ablation.py`, and consumers; create `tests/test_lab/test_qualification_grounding.py` and `tests/test_lab/test_qualification_outcomes.py`; extend existing grounding, seam, and subtype tests.

**Approach:**

- Define separate model malformation, tool failure, evaluator failure, apparatus failure, success, and controlled exhaustion outcomes. Unknown outcome values fail validation; evaluator-owned exceptions never become `no_answer`.
- Require pairwise grounding to carry a coverage certificate binding both resolved people, chamber/Congress/window, query identity, expected event-set or count commitment, pagination/exhaustion, and retrieved-set identity.
- Full grounding requires both correct recomputation and complete coverage. Removing any relevant record, page, or exhaustion proof must reduce grounding or make it unavailable.
- A missing/unexplained certificate for a grounding-required task is typed apparatus failure. Preserve acknowledgement/persistence equivalence and dict-valued answers.
- Migrate all subtype consumers before making the new trace field mandatory.

**Test Scenarios:** Complete pair trace; remove each relevant record/page; wrong query identity/window/member; missing exhaustion; extra irrelevant record; dict answer; strict boolean/refusal variants; tool/parser/validator/evaluator exceptions; acknowledged-but-empty persistence; unknown outcome; historical compatibility read.

**Verification:** Incomplete-subset attacks cannot receive full grounding, every seam failure has one typed owner, and existing valid pairwise traces remain replayable through an explicit compatibility path that never grants qualification.

**Ownership:** Coordinator only because this unit edits `models.py`, `grounding.py`, `trace.py`, `solvers.py`, `openmodel_driver.py`, and `ablation.py`. Subagents may contribute fixtures without touching those files.

### U6. Build deterministic trace replay and hard population health

**Goal:** Make raw interactions and the declared population—not persisted verdicts or permissive globs—the authoritative basis for analysis and run validity.

**Requirements:** R19-R25, R31-R34; F2-F4; AE7, AE8, AE10, AE11.

**Dependencies:** U1 row/artifact identities and minimal expected-population protocol, U2 admission mode, and U5 typed outcomes and coverage grounding. U7 later supplies the concrete `ExperimentSpec` through that already-frozen protocol, so no U6-to-U7 implementation dependency is introduced.

**Files:** create `lab/qualification/replay.py`, `health.py`; modify `lab/experiments/lift_analysis.py` to require successful replay for qualified runs; create `test_qualification_replay.py`, `test_qualification_health.py`; extend manifest/trace tests.

**Approach:**

- Replay the winning acknowledged submission with production `_map_submit_args`, rerun grading, coverage grounding, scoring, and typed outcome classification, and compare every persisted answer/verdict/subscore/apparatus field.
- Use a single production mapping path; forensic tools may compare but cannot define a second authoritative mapper.
- Load only manifest-declared files and exact spec-declared population keys. Fail on missing, extra, duplicate, malformed, torn, noncanonical, hash-divergent, split-invalid, unknown-subtype, or replay-divergent rows.
- Emit a canonical structured health artifact and a nonzero process status on breach. Zero rows are never healthy. Preserve acknowledgement contradictions, coercion census, tool-error, tail-collapse, and cost telemetry as additional diagnostics/gates.

**Test Scenarios:** Correct dict submission; reject-then-accept; multiple acknowledgements; persisted-answer/verdict/grounding/outcome mismatch; zero rows; missing/extra/duplicate row; torn/malformed JSON; wrong hash/split; unknown subtype; historical drift compatibility; nonzero CLI breach status.

**Verification:** Persisted verdicts are never trusted without replay, and every population/integrity defect produces a failing canonical artifact and nonzero status rather than a warning or skipped row.

**Ownership:** One coordinator-designated owner for both replay and health; coordinator integrates `lift_analysis.py` and manifest consumers. Do not split replay and health across concurrent owners.

### U7. Make the experiment and permitted claim executable

**Goal:** Eliminate predicate drift by making one committed specification authoritative for execution, population health, analysis, stopping, spending, and the exact conclusion permitted.

**Requirements:** R26-R34, R42-R45, R49, R51; F2-F4; AE9, AE11, AE14, AE20.

**Dependencies:** U1 identity/canonical schemas, U2 admission, U3 task/source qualification identities, U5 outcome semantics, U6 replay/health interfaces.

**Files:** create `lab/qualification/experiment_spec.py`, `reporting.py`, Phase 1 spec; modify `lab/manifest.py`, `lab/ablation.py`, and qualified analysis entrypoints; create `test_qualification_experiment_spec.py`, `test_qualification_reporting.py`; migrate relevant `test_r5gate1.py` fixtures.

**Approach:**

- Define a Pydantic `ExperimentSpec` containing exact task/source/qualification identities, estimand, claim ID/text, inference population, arms, cells, instances, repetitions, statistical unit, exclusions, missingness, aggregation/pooling, floors/margins/tests, stopping rules, expected population, spend ceilings, required guards, and prohibited generalizations.
- Store those identities as full content digests. At authorization, resolve their dependency DAG and persist the resolved spec digest plus complete qualification closure in `RunManifest`; mutable names, aliases, and registry index entries are never sufficient provenance.
- Runner and analyzer load the same committed canonical spec. Narrative preregistration binds its hash; it does not duplicate executable predicates.
- Bind repository tree, lockfile/runtime, loaders, health/replay/analyzer code, model/adapter identity, and available service version identifiers as the dependency closure.
- Define and persist a first-row ledger event before the first successful trace append. Changes after that event to load-bearing semantics automatically set the execution to diagnostic-only and require a new spec/run identity.
- Replace Phase 1 hard-coded counts and verdict predicates with spec consumption while retaining exact McNemar and majority-of-three regression fixtures.
- Generate reports only through the claim license; reject unlicensed family pooling, broad reliability claims, or prose outside the declared inference population.

**Test Scenarios:** Narrative/spec disagreement; one-byte predicate/claim change; dirty spec/tree; unexpected dependency; wrong unit or repetition count; unlicensed pooling/generalization; first-row then analyzer correction; trained-first monotone stop; attempted paid stage under zero-spend implementation mode.

**Verification:** Changing one predicate or claim byte changes spec identity and prevents resume; runner, health, analyzer, and reporter agree on one population and one licensed conclusion. A post-first-row semantic correction remains diagnostic even when its verdict is unchanged.

**Ownership:** Coordinator owns `ExperimentSpec`, shared manifest/runner/analyzer integration, first-row ledger, and claim reporter. No parallel edits to `manifest.py` or `ablation.py`.

### U8. Prove rejection behavior with canaries, mutations, and blinded defects

**Goal:** Show that the assembled qualification system rejects known-invalid measurement systems for the right reason, rather than merely producing internally consistent paperwork.

**Requirements:** R21-R25, R35-R37, R50; F1, F2; AE7-AE10, AE19.

**Dependencies:** U1-U7 complete production paths and frozen expected classifications. Challenge fixtures must be authored/frozen outside the check implementation ownership.

**Files:** create `lab/qualification/canaries.py`, `lab/qualification/challenges.py`, immutable fixtures under `lab/qualification/challenges/`, `tests/test_lab/test_qualification_canaries.py`, `tests/test_lab/test_qualification_challenges.py`, and targeted mutation configuration/tests.

**Approach:**

- Drive deterministic policies through the full writer → manifest → loader → replay → health → analyzer path for correct, wrong, over-refusal, ambiguity fabrication, malformed values, absent/extra fields, no/multiple submit, reject-then-accept, cancellation boundaries, tool/parser/validator errors, context exhaustion, corrupt rows, population defects, drift, and split contamination.
- Run the complete battery twice and compare canonical bytes.
- Add targeted mutations for boolean parsing, field keys, winning acknowledgement, persistence, grounding scope/denominators, evaluator exceptions, split/hash gates, apparatus exclusions, and statistical unit.
- Keep blinded challenge construction separate from the check implementation. Seed concealed defects for task meaning, gold uniqueness, source corruption, inaccessible tools, ambiguity, incomplete grounding, split contamination, and analyzer classification; require rejection for the expected class.
- New incidents must add a regression and a challenge class before closure.

**Test Scenarios:** Every R36 policy/fault class; two byte-identical battery runs; each targeted mutation with passing control; concealed wrong-meaning/non-unique/corrupt/inaccessible/ambiguous/incomplete-grounding/contaminated/misclassified packages; leaked challenge label; unexpected rejection reason.

**Verification:** All canaries classify exactly, all listed mutations are killed, and every seeded invalid package is rejected for the expected reason. Produce a matrix mapping challenge identity to concealed expected class and observed failure class without exposing labels to checks.

**Ownership:** A safe isolated subagent may author/freeze challenge packages and expected labels; a different owner implements checks. Coordinator integrates canaries through production paths and prevents either side from editing the other's concealed artifacts.

### U9. Produce portable evidence, offline replication, and approval gates

**Goal:** Package all adopted evidence so an independent clean clone can reproduce exact results offline, while keeping qualification contingent on genuine external approvals.

**Requirements:** R34, R38-R41; F1, F3, F4; AE11-AE13.

**Dependencies:** U1 append-only records/CAS interface and all evidence emitted by U2-U8. Approval can remain absent; absence must yield a valid `DRAFT` result.

**Files:** create `lab/qualification/evidence.py`, extend `lab/qualification/cli.py`, add the bundle manifest/schema under `lab/qualification/specs/`, create `tests/test_lab/test_qualification_evidence.py` and `tests/test_lab/test_qualification_replication.py`; update `lab/README.md` with operator commands.

**Approach:**

- Build a local content-addressed bundle containing raw rows, source export, candidate/disposition ledger, gold/oracle evidence, registry chain, spec, approvals, environment/lock identity, dependency hashes, analyzer, health/replay artifacts, and generated report.
- Implement storage behind a pluggable artifact-backend protocol; Phase 1 supplies an atomic local filesystem backend, and bundle hashes remain location-independent.
- Canonical bundle manifests use normalized relative POSIX paths only. Reject absolute paths, drive-qualified paths, `..` traversal, duplicate/case-colliding normalized paths, unlisted extra files, and symlinks whose resolved target escapes the bundle root.
- Verify every file against a canonical bundle manifest. Bundle creation is atomic; a different payload creates a different directory and never overwrites an existing hash.
- Publish a committed locator containing the bundle's full SHA-256 identity, backend type, and retrieval instructions; abbreviated digests are display-only and never resolve authority.
- Provide one offline clean-clone command that uses neither the mutable database nor Tinker nor ignored local files and reproduces exact verdict/report bytes.
- Implement technical-measurement and task/data approval records with conflict disclosure, inspected evidence, work performed, disagreements/adjudication, timestamps, and veto/escalation. Specialist domain competence is required only under the Product Contract conditions.
- Result withdrawal appends a `WITHDRAWN` adoption event and invalidates downstream claims/admission without deleting or rewriting the original bundle, locator, replication, or publication history.
- Approval absence keeps the candidate `DRAFT`. The code prepares and verifies evidence but never self-asserts reviewer independence.

**Test Scenarios:** Atomic local write; crash/recovery around publication; identical bundle deduplication; divergent payload/new identity; tampered/missing file; absolute, drive-qualified, traversal, duplicate, case-collision, and unlisted-extra paths; escaping symlink; moved storage root; truncated versus full-SHA locator; clean clone without database/network/ignored files; absent/conflicted/non-independent approval; valid approval record; append-only withdrawal with historical bundle and locator retained.

**Verification:** A copied bundle reproduces exact canonical verdict/report bytes in a fresh checkout; tampering fails validation, missing approvals retain `DRAFT`, and the execution ledger records no Tinker request or spend.

**Ownership:** Safe isolated subagent may implement `evidence.py`, local backend, and clean-clone tests against frozen interfaces. Coordinator integrates CLI, approval gates, registry transition, documentation, and final end-to-end verification.

## Verification Contract

### Test layers

1. **Schema and canonicalization:** property/table tests for stable bytes, hash sensitivity, append-only state, stale references, and enum exhaustiveness.
2. **Focused unit/integration:** each implementation unit lands with its `test_qualification_*` suite and existing adjacent regression tests.
3. **Full-path deterministic qualification:** pairwise2 answerable/twin fixtures traverse production schemas, submission, writer, replay, health, analyzer, and report generation twice with byte-identical outputs.
4. **Negative admission:** monkeypatched Tinker/sample functions count calls; every denied case asserts exactly zero calls and zero spend.
5. **Mutation and blinded challenge:** all required mutation operators are killed and every seeded defect is rejected for its expected class.
6. **Offline replication:** build a local bundle, copy it to a clean checkout/environment, remove database/service access, run the documented command, and compare exact canonical result bytes.

### Required commands

```powershell
.venv\Scripts\python.exe -m pytest tests/test_lab/test_qualification_*.py -q
.venv\Scripts\python.exe -m pytest tests/test_lab/test_manifest.py tests/test_lab/test_trace.py tests/test_lab/test_submit_seam.py tests/test_lab/test_grounding.py tests/test_lab/test_lift_analysis.py tests/test_lab/test_r5gate1.py tests/test_lab/test_round5_machinery.py -q
.venv\Scripts\python.exe -m pytest tests/test_lab -q
.venv\Scripts\ruff.exe check lab tests/test_lab
```

Live-Postgres tests may validate export construction when explicitly available, but the adopted Phase 1 verification and replication commands must run from the frozen export without Postgres. No command in the implementation verification sequence may contact Tinker.

### Evidence required from each unit

- Canonical machine-readable pass/fail artifact with input identities.
- Tests demonstrating at least one positive path and the required negative/fail-closed paths.
- Updated dependency inventory when a shared module or artifact is added.
- Explicit statement of whether outputs are qualification-only, candidate qualification evidence, or adopted evidence.
- For shared-chokepoint changes, regression proof that prior diagnostic artifacts remain readable but are not silently promoted.

## Definition of Done

- All 51 Product Contract requirements and 20 acceptance examples are traceable to implementation code and at least one verification artifact; no Product Contract text or identifier is reinterpreted in code-only documentation.
- The authoritative registry enumerates every current task/schema/backend; only the exact pairwise2/Tinker candidate can accumulate Phase 1 evidence, and nothing is implicitly `QUALIFIED`.
- Production matrix execution and every training exporter fail before backend creation or spend for absent, `DRAFT`, stale, suspended, dirty, mismatched, incomplete, or unapproved inputs.
- Qualification-only generation is structurally isolated, permanently diagnostic, and cannot be exported to training or relabeled as confirmatory.
- Pairwise2 candidates, source state, dependency lineage, gold, ordinary/boundary source audits, and black-box oracle traces are canonical and content-addressed; regeneration needs no mutable database.
- Pairwise2 full grounding requires a valid coverage certificate, and relevant-record removal or incomplete pagination cannot retain full grounding.
- Submission acknowledgement, persistence, grading, grounding, and outcome ownership replay exactly for every row; unknown/torn/extra/missing/duplicate/divergent rows fail health nonzero.
- Runner, analyzer, health gate, stopping logic, and report generator consume one committed `ExperimentSpec`; the report cannot exceed its claim license.
- The deterministic canary battery is byte-identical across two runs, required mutations are killed, and blinded seeded defects are rejected for expected reasons.
- The local content-addressed bundle contains raw evidence and reproduces exact adopted bytes in a clean clone without Postgres, Tinker, or ignored local files; tampering changes identity or fails validation.
- Reviewer approval schemas and gates are implemented, but the candidate remains `DRAFT` until genuinely independent approvals exist. No implementation artifact fabricates independence.
- Focused, adjacent-regression, full `tests/test_lab`, lint, and offline replication commands pass.
- The implementation records **zero Tinker requests and zero paid spend**. Any apparatus smoke or later Round 6 work requires a separate, newly authorized plan after qualification.
- The first paid run remains deferred and out of scope even if every deterministic gate and independent approval succeeds during implementation.
