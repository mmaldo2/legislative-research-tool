---
title: Historical Bill Case Brief Inventory - Plan
type: feat
date: 2026-08-21
topic: historical-bill-case-brief-inventory
artifact_contract: ce-unified-plan/v1
artifact_readiness: implementation-ready
product_contract_source: ce-brainstorm
execution: code
deepened: 2026-08-21
---

# Historical Bill Case Brief Inventory - Plan

## Goal Capsule

- **Objective:** Establish a frozen 48-case historical bill task family that can prove whether the legislative research harness preserves temporal truth, source grounding, and verdict meaning across materially different evidence paths.
- **Means:** Implement the four-layer freeze, cutoff-bound evidence tools, independent audit/scoring, and crash-safe exposure lifecycle defined by KTD1-KTD10, then construct and freeze the deterministic Congress 118 inventory before any model request.
- **Product authority:** Harness quality is the primary outcome; any locally hosted model is a probe of whether the research contract is usable.
- **Open blockers:** Implementation must verify local custody and digests for the authoritative action, sponsorship, and vote inputs, plus the committed revision of the staged sponsorship foundation, before U1 may write construction artifacts.

---

## Product Contract

### Summary

Implement the full cutoff-bound `LegislativeCaseBrief` task family over 48 real Congress 118 measures inside the evaluation harness.
The implementation will freeze its evidence independently of the mutable database, expose only case-bound historical tools, preserve five separate verdict dimensions, and leave both a live Qwen run and production historical tools for follow-up.

**Product Contract preservation note:** Product Contract changed by clarification only: R30-R35 and AE9-AE14 make immutable evidence, feasibility, scope binding, same-day semantics, failure ownership, and recovery explicit without changing the approved inventory or model-facing behavior.

### Problem Frame

The Congress 118 corpus now contains enough normalized bill records, dated actions, authoritative temporal sponsorship episodes, and bill-linked roll calls to support a more demanding research task.
The remaining risk is no longer raw corpus volume.
It is whether the harness can construct historical state without future leakage, require reconstructable evidence, score exact facts without flattening judgment, and preserve the difference between model failure and apparatus failure.

A purely random inventory would under-sample rare research paths such as sponsorship withdrawal and terminal-state reconstruction.
A hand-picked inventory would cover interesting cases but weaken reproducibility and invite selection bias.
The inventory therefore needs deterministic stratification around evidence behavior rather than model difficulty or eventual outcomes.

### Key Decisions

- **Organize the inventory by evidence-path archetype.** (session-settled: user-approved — chosen over outcome-first sampling: the purpose is to test the research harness across distinct evidence behaviors.) Governs R7, R9, R11.
- **Use deterministic stratified selection with independent audit.** (session-settled: user-approved — chosen over pure random sampling or expert-picked cases: coverage and reproducibility matter more than population estimation in this task family.) Governs R8, R9, R12, R17, R18, R28.
- **Use one actual historical cutoff per case.** (session-settled: user-approved — chosen over current-state summaries or approximate dates: time is part of the truth being evaluated.) Governs R2, R13, R14, R15, R16, R22.
- **Freeze 48 cases as six groups of eight and four interleaved batches of twelve.** (session-settled: user-directed — chosen over a smaller pilot inventory or family-blocked execution: the harness needs broad coverage without batching one behavior at a time.) Governs R7, R10.
- **Keep deterministic facts, evidence behavior, judgment, apparatus health, and resources separate.** (session-settled: user-approved — chosen over a blended score: each dimension answers a different scientific question.) Governs R19, R20, R21, R22, R23.
- **Use real cases rather than spending heldout inventory on synthetic refusals.** (session-settled: user-approved — chosen over inserting nonexistent measures: missing evidence within a real case is the relevant research behavior.) Governs R1, R6.
- **Treat locally hosted Qwen as a probe rather than the product.** (session-settled: user-directed — chosen over model-specific task design: the goal is a spectacular model-portable legislative research harness.) Governs R29.
- **Exclude full bill text and downstream advocacy strategy from the first task family.** (session-settled: user-approved — chosen over absorbing the broader workbench vision: the current data contract can support a rigorous historical case brief without those surfaces.)

<!-- ce-section: work-relationships -->
### How This Work Fits Together

This plan owns the product contract, construction, audit, and freeze of the first historical bill case-brief inventory.
The broader breakdown is the current understanding rather than a committed roadmap:

- **Depends on:** the Congress 118 corpus readiness work and authoritative temporal sponsorship backfill.
- **Shares:** frozen-source, independent-gold, separated-verdict, and append-only exposure principles with the pairwise evaluation family.
- **Enables:** cutoff-aware bill research tools, a case-brief scorer, and the first model run against this task family.
- **Can proceed independently of:** permanent model selection or local inference optimization.
- **Leaves for later:** full-text legislative analysis, actor and pathway analysis, geographic targeting, experiment design, and activation workflows.

### Actors

- A1. **Inventory operator:** constructs the candidate pool, applies the frozen allocation rules, and preserves the resulting artifacts.
- A2. **Independent case auditor:** reconstructs every historical case directly from authoritative records without relying on the model-facing derivation under evaluation.
- A3. **Research harness:** exposes cutoff-safe evidence, captures the research trajectory, scores each dimension, and assigns ownership when a run fails.
- A4. **Model probe:** researches one scoped historical measure and returns a structured case brief without authority to alter the task contract.

### Requirements

**Task and brief contract**

- R1. Every inventory case must identify one real eligible measure from the pinned United States 118th Congress corpus.
- R2. Every case must bind the measure to one cutoff selected from an actual dated legislative-event boundary.
- R3. The model-visible request must provide the stable measure identity and cutoff while requiring research through cutoff-aware legislative tools.
- R4. Each `LegislativeCaseBrief` must report the historical scope, cutoff status, material procedural timeline, sponsor and cosponsor state, roll-call activity, cited factual findings, contradictions or unavailable evidence, and a bounded procedural next-step assessment with its confidence basis.
- R5. Every material factual claim must cite an exact record observed during the case trajectory.
- R6. Missing case evidence must remain unknown or unavailable; whole-task refusal is valid only when the requested scope is invalid or the source contract cannot support a material brief.

**Inventory construction and ordering**

- R7. The inventory must contain exactly eight unique cases for each of six primary archetypes: early sparse record, coalition growth or material sponsorship change, withdrawal or re-sponsorship history, multi-step movement without a linked roll call, bill-linked roll-call activity, and late-stage or terminal-state reconstruction.
- R8. Final allocation must prove, after global uniqueness and quota constraints, one selected case plus at least two deterministic substitute candidates for every selected slot; rejecting any one selected case before freeze must reproduce its prescribed replacement without relaxing another slot.
- R9. A case may qualify for several archetypes but must receive exactly one primary assignment through a frozen deterministic allocation rule.
- R10. The canonical order must form four batches of twelve, with exactly two cases from every archetype in each batch and no archetype-blocked execution order.
- R11. Secondary allocation must broaden chamber, measure type, procedural status, evidence density, and complexity without displacing the primary archetype quotas.
- R12. The inventory may replace an ineligible candidate only before freeze and only through the frozen allocation rule; model behavior must never drive candidate replacement.

**Temporal and source truth**

- R13. A case may expose only substantive records whose source-effective date is on or before its inclusive cutoff date.
- R14. Sponsor and cosponsor state at the cutoff must be reconstructed from authoritative sponsorship, withdrawal, and re-sponsorship episodes rather than present-day membership alone.
- R15. Later outcomes may serve as private balancing labels but must not appear in the model-visible request, retrieved evidence, or historical gold.
- R16. A source retrieved after the cutoff remains admissible only when it preserves a verifiable historical record with an effective date no later than the cutoff.

**Gold, evidence, and verdicts**

- R17. Canonical gold must be reconstructed independently from authoritative records without using the model-facing derivation under evaluation or treating another model as the sole authority.
- R18. The independent audit must validate all 48 case identities, cutoffs, source records, expected factual fields, and archetype assignments before freeze.
- R19. Results must report factual correctness, evidence-path validity, judgment quality, harness validity, and resource behavior as independent dimensions.
- R20. Identity, cutoff scope, status, dated events, sponsorship state, roll-call facts, and citations must use exact deterministic grading where canonical truth exists.
- R21. Judgment quality may evaluate uncertainty, contradictions, open questions, and bounded next-step reasoning but may not rescue a factual or evidence failure.
- R22. Any post-cutoff record returned by a harness tool must invalidate harness validity and the affected scientific result; an unsupported future claim produced without such exposure remains a model-owned factual and evidence failure.
- R23. Tool, source, scorer, runtime, and harness-contract failures must remain apparatus-owned rather than being counted as model misses; a completed assistant generation that violates only the task response schema follows the model-owned exception in R34.

**Freeze, exposure, and reproducibility**

- R24. The inventory manifest, cutoff-safe source snapshot, brief contract, gold audit, scorer contract, canonical ordering, and content digests must be frozen before the first model request.
- R25. This task family must use its own append-only exposure ledger, with runtime invocation as the exposure boundary for each case.
- R26. An exposed case must become a regression fixture and must no longer support a project-wide heldout claim.
- R27. A harness-owned defect must stop further submissions and preserve all unsubmitted cases, while a model-owned miss must not stop the remaining valid run.
- R28. Regeneration from the pinned corpus must reproduce the same case identities, cutoffs, archetype assignments, ordering, batches, source content, and digests.
- R29. Candidate selection, gold, scoring thresholds, and task behavior must not change in response to the performance of Qwen or any other probe model.
- R30. Construction must start from an immutable evidence pin that covers the authoritative action, sponsorship, vote, and provenance content needed to reproduce every selected case; a digest of bill identities alone is insufficient.
- R31. Before allocation, the feasibility census must prove at least 24 unique eligible measures per archetype after ambiguity filters and prove that a global assignment of 48 distinct measures can satisfy all six eight-case quotas.
- R32. Every evaluation tool call must be bound by server-owned context to the frozen case, measure, and cutoff; every observation must carry explicit completeness and every substantive record must carry a content-addressed identity, type, effective date, source locator, and snapshot binding.
- R33. A cutoff includes all admissible records effective on that calendar date. `action_order` may order actions relative to other actions, but the harness must not infer cross-record-type ordering within one date; cases that depend on such ordering are ineligible.
- R34. A completed assistant generation that fails the task response schema is a model-owned contract miss and does not stop later cases. Response-format negotiation, transport, graph, parser, source, executor, scorer, or accounting failures without a recoverable final generation remain apparatus-owned and stop further claims.
- R35. The runner must persist claims and per-case outcomes durably in canonical order. A claimed case is exposed even if the process crashes before scoring, is never retried as held out, and must not prevent resumption at the first still-sealed case after reconciliation.

### Key Flows

- F1. Inventory construction and freeze
  - **Trigger:** A1 begins construction from the pinned Congress 118 corpus.
  - **Actors:** A1, A2
  - **Steps:** Generate the oversized pool, apply eligibility and archetype rules, allocate 48 cases, interleave the four batches, audit every case, and freeze the canonical artifacts.
  - **Outcome:** The task family is reproducible and ready for exposure without a model having seen any candidate.
  - **Covers:** R7-R18, R24, R28, R30-R31, R33.
- F2. Historical case research
  - **Trigger:** A3 submits one frozen case to A4.
  - **Actors:** A3, A4
  - **Steps:** Expose the stable identity and cutoff, allow only cutoff-safe research, capture observed records, and receive the structured brief.
  - **Outcome:** The trajectory can be scored without using future information or unsupported factual claims.
  - **Covers:** R1-R6, R13-R16, R25, R32-R33.
- F3. Scoring and failure ownership
  - **Trigger:** A4 returns a brief or the trajectory terminates with an error.
  - **Actors:** A2, A3, A4
  - **Steps:** Compare deterministic fields to independent gold, validate the evidence path, evaluate bounded judgment, record resources, and assign any failure to the harness or model.
  - **Outcome:** The result preserves separate scientific and apparatus meanings, and the exposure ledger reflects every invoked case.
  - **Covers:** R19-R23, R25-R27, R29, R34-R35.

```mermaid
flowchart TB
  A[Pinned Congress 118 corpus] --> B[Oversized candidate pool R8]
  B --> C[Eligibility and archetype allocation R7-R9]
  C --> D[Four interleaved batches R10-R11]
  D --> E[Independent audit R17-R18]
  E --> F[Frozen artifacts and exposure head R24-R25]
  F --> G[Historical case trajectories F2]
  G --> H[Separated verdicts F3]
```

### Acceptance Examples

- AE1. **Covers R13, R15, R22.** Given a measure that later became law, when its cutoff precedes passage, then neither the tool observations nor historical gold reveal the later passage or enactment; a tool response that does reveal it invalidates the harness result.
- AE2. **Covers R7, R9, R10.** Given a bill with both a withdrawal episode and a linked roll call, when the allocator assigns it to withdrawal history, then it fills only that primary quota and appears in a batch containing two cases from every archetype.
- AE3. **Covers R5, R19-R21.** Given a fluent brief whose status and timeline are correct but whose material claims lack observed record citations, when it is scored, then factual correctness may pass while evidence-path validity fails and judgment cannot override that failure.
- AE4. **Covers R14, R16.** Given a source archive retrieved after the historical cutoff, when it verifiably records sponsorship and withdrawal dates before the cutoff, then those dated episodes may reconstruct the cutoff state without making later substantive records visible.
- AE5. **Covers R23, R27.** Given a cutoff-safe tool that fails during execution, when the trajectory terminates, then the result is apparatus-owned, further submissions stop, and the model is not scored as having missed the case.
- AE6. **Covers R6.** Given a valid real measure whose source record lacks evidence for one requested field, when the model writes the brief, then it marks that field unavailable and continues rather than fabricating the fact or refusing the entire task.
- AE7. **Covers R12, R25, R26.** Given a candidate rejected during the pre-freeze audit, when the deterministic rule supplies the next eligible candidate, then replacement is valid; once runtime invocation occurs, the submitted case cannot be replaced or reclaimed as held out.
- AE8. **Covers R28, R29.** Given the same pinned corpus and contract after a poor Qwen run, when the inventory is regenerated, then every identity, cutoff, assignment, order, and digest remains unchanged.
- AE9. **Covers R14, R22, R30, R32.** Given a sponsorship episode added before the cutoff and withdrawn after it, when the model requests sponsorship history, then the added observation is available and the future withdrawal record is absent rather than embedded or redacted in the same payload.
- AE10. **Covers R7-R9, R31.** Given 24 eligible measures in each archetype but overlapping candidates that cannot fill 48 unique assignments, when feasibility runs, then construction fails before allocation rather than relaxing uniqueness or quotas.
- AE11. **Covers R32.** Given a model tool call that supplies a sibling measure or a different cutoff, when the executor handles it, then it returns a data-free scoped error, records a model-owned misuse, and exposes no out-of-scope record.
- AE12. **Covers R5, R19-R20, R32.** Given a correct factual field with an empty citation list, when scoring runs, then factual correctness may pass while evidence-path validity fails; an unavailable claim may instead cite a complete-empty or unavailable observation envelope.
- AE13. **Covers R23, R27, R34.** Given a recoverable final assistant generation that violates the brief schema, when execution completes, then the raw response is preserved as a model-owned miss and the next sealed case proceeds; a formatter or parser failure without a recoverable generation stops the run as apparatus-owned.
- AE14. **Covers R25-R27, R35.** Given a crash after a durable claim but before a complete result, when the runner restarts, then the claimed case remains exposed and unresolved, is not invoked again, and execution resumes with the first unclaimed case.

### Scope Boundaries

This first task family excludes:

- Full bill text analysis or semantic comparison of legislative language.
- Current-day web research or facts that cannot be expressed as historical source-effective records.
- Eventual-outcome prediction as a task objective.
- Companion-bill or legislative-lineage inference unless the frozen source contract later establishes authoritative support.
- District targeting, MRP, actor-influence modeling, advocacy experiments, campaign activation, and other downstream workbench functions.
- Production-model selection, Qwen-specific prompt optimization, and inference-performance tuning.
- Repeated serving-stability experiments as part of inventory construction.
- Claims that the stratified inventory estimates population-wide model accuracy for Congress 118.

#### Deferred to Follow-Up Work

- Execute the first live Qwen pass after the implementation and all frozen artifacts satisfy the Verification Contract.
- Promote the evaluation-only historical tools into production chat, stdio MCP, or HTTP MCP surfaces.
- Generalize the task family beyond Congress 118 or support mutable current-day research.

### Dependencies and Assumptions

- The selected corpus and its identity digest remain governed by `lab/eval_v2/fixtures/bill_case_brief_corpus_profile_v1.json`.
- Temporal sponsorship authority and coverage remain governed by `lab/eval_v2/fixtures/federal_sponsorship_temporal_backfill_118_v1.json`.
- The corpus continues to provide stable measure identities, dated actions, sponsor episodes, and the bill-linked roll calls needed by the six archetypes.
- Existing frozen-source, audit, verdict-separation, and exposure-ledger patterns are reusable principles, not a requirement to preserve pairwise task-specific behavior.

### Sources and Research

- `docs/reviews/2026-08-20-bill-case-brief-corpus-readiness.md` establishes Congress 118 as the first eligible historical corpus and records the remaining case-family boundary.
- `docs/plans/2026-08-19-2141-feat-pairwise-heldout-plumbing-gate-plan.md` supplies the prior task family's heldout, failure-ownership, and separated-verdict precedents.
- [Learning to Replicate Expert Judgment in Financial Tasks](https://thinkingmachines.ai/news/learning-to-replicate-expert-judgment-in-financial-tasks/) supports interleaving as a useful batching direction, but its measured result concerns multi-task training rather than evaluation-order causality.

---

## Planning Contract

### Key Technical Decisions

- **KTD1. Keep the task family isolated inside `lab/eval_v2` while reusing only neutral research-runtime seams.** (session-settled: user-approved — chosen over modifying production chat and MCP tools: the first objective is a scientifically valid harness, and current product tools expose undated or future-sensitive fields.) The new case-brief runner, source model, tools, gold, and scorers sit beside the pairwise family; shared runtime changes are limited to task-neutral outcome provenance. Implements R3, R24, R29, R32, R34.
- **KTD2. Freeze four artifact layers under one scientific manifest, then create exposure genesis.** (session-settled: user-approved — chosen over regenerating cases from the live normalized database: bill-identity digests cannot reproduce evidence content.) The layers are an operator-only construction pool, a model-safe runtime inventory, a portable cutoff-pruned source snapshot, and independently reconstructed gold/audit data. The scientific manifest binds those artifacts plus prompt, tool, scorer, budget, and runtime-profile contracts, but never a mutable exposure head. An immutable exposure-genesis record then binds the scientific digest and candidate universe; each run spec binds that genesis/current head plus model/runtime configuration. Implements R15-R18, R24-R25, R28, R30.
- **KTD3. Atomize every dated evidence event before cutoff filtering and hashing.** (session-settled: user-approved — chosen over exposing normalized database rows: one sponsorship row can contain both a pre-cutoff addition and a post-cutoff withdrawal.) Actions, primary-sponsor identity, cosponsor additions, withdrawals, re-sponsorships, and votes become canonical records. Record IDs hash a domain-, schema-, and type-separated canonical payload plus immutable source binding while excluding database identity, retrieval time, ZIP metadata, and other mutable packaging fields; conflicting payloads for one ID fail admission. The scientific source digest covers ordered member paths and uncompressed canonical bytes, so container compression is secondary. Implements R5, R13-R16, R30, R32.
- **KTD4. Version executable archetype, cutoff, status, ambiguity, and allocation rules.** (session-settled: user-approved — chosen over prose-only categorization or expert replacement: feasibility and regeneration must be mechanically reproducible.) Allocation fails closed unless both the per-archetype census and global unique assignment succeed; it resolves scarce archetypes first, applies deterministic diversity penalties, and uses a contract-salted hash only as the final tie-breaker. Implements R2, R7-R12, R28, R31, R33.
- **KTD5. Treat cutoff time as an end-of-calendar-day partial order.** (session-settled: user-approved — chosen over inventing cross-table timestamps: the corpus supports dates and action-local ordering, not a universal intraday sequence.) Action order is meaningful only among actions; cross-type same-day records form an unordered group, and order-dependent candidates are rejected. Implements R2, R13, R33.
- **KTD6. Reconstruct historical status with a versioned action-to-stage partial-order reducer.** (session-settled: user-approved — chosen over using current `Bill.status` or a highest-number-wins stage: both can encode future or procedurally incompatible state.) A case is eligible only when its cutoff record has a unique supported maximal stage; undated titles, current subjects, summaries, full text, and ambiguous historical state are withheld. Primary sponsor is immutable bill identity only when the pinned authority verifies it at introduction; cosponsors are always temporal events. Implements R4, R13-R17, R20, R33.
- **KTD7. Expose three narrow, case-bound evaluation tools through the bare runtime arm.** (session-settled: user-approved — chosen over adding `as_of` to the composite bill-detail tool or sharing production tools: a composite response would leak current fields and collapse the evidence paths being tested.) The first family uses the bare arm because Deep Agents 0.7.6 adds filesystem, execution, and subagent tools unless a scoped profile removes them. The three tools cover actions/status evidence, sponsorship events/state, and bill-linked roll calls/tallies. A server-owned case context validates every supplied measure and cutoff before reading data. Preflight freezes and inspects the effective bound tool schemas, assembled prompt, middleware/profile identity, package version, and runtime identity rather than trusting supplied tool names. Implements R3-R6, R13-R16, R22, R32.
- **KTD8. Use a strict structured brief with trace-addressed citations and deterministic scoring.** (session-settled: user-approved — chosen over prose citation parsing or a model judge: exact facts, evidence, and bounded judgment need reproducible and separable verdicts.) Every factual node includes a citation list that may be empty; citations resolve to observed observation IDs and constituent record IDs, including complete-empty envelopes. Gold and audit may share schemas and canonical hashing but not historical-state derivation. Implements R4-R6, R17-R22, R32.
- **KTD9. Keep observable completion provenance neutral and map ownership in the task adapter.** (session-settled: user-approved — chosen over treating every missing structured response as apparatus failure: a model that completed but violated the schema produced a valid scientific miss.) The shared runtime reports invocation, terminal phase, captured assistant content, provider-structured-output presence, exception kind, trace, and accounting facts. The case-brief adapter maps invalid model arguments, healthy deterministic budget exhaustion, and completed malformed briefs to model ownership; source, snapshot, executor, provider/network timeout, transport, graph, parser, scorer, unavailable accounting, and broken-limiter failures remain apparatus-owned. The implementation must capture the last assistant generation before provider-structured parsing can discard it, or use raw completion followed by task-level parsing. Implements R23, R27, R34.
- **KTD10. Keep exposure legality narrow; persist outcomes in a separate crash-safe journal.** (session-settled: user-approved — chosen over copying or weakening the pairwise ledger: the append-only predecessor chain and claim-before-invocation boundary are already the strongest repository pattern.) The exposure adapter validates family/spec identity, candidate membership, and claim legality only. An append-only outcome journal binds at most one immutable outcome to each claim; the runner derives submitted/completed/scored/still-sealed sets. Each case uses a fresh conversation/checkpoint namespace and fresh runtime instance unless empty reusable state is proven. Restart adopts valid orphan claim artifacts conservatively as exposed, rejects conflicts, never deletes exposure to reseal a case, and never reinvokes a claimed case. Implements R24-R27, R35.
- **KTD11. Completion ends at a provider-free frozen harness; the first Qwen pass follows separately.** (session-settled: user-approved — chosen over making one model run the acceptance gate: model behavior must not define harness correctness.) The plan must produce a run-ready immutable spec and deterministic witnesses, but it does not expose the inventory to Qwen. Implements R24, R28-R29.

### High-Level Technical Design

These diagrams establish responsibility and invariants, not exact classes or signatures.

#### Artifact data flow

```mermaid
flowchart LR
  A[Pinned authoritative inputs] --> B[Atomic dated evidence records]
  B --> C[Operator construction pool]
  C --> D[Deterministic feasibility and allocation]
  D --> E[Model-safe runtime inventory]
  E --> F[Cutoff-pruned portable source]
  A --> G[Independent reconstruction]
  E --> G
  F --> G
  G --> H[Gold and audit artifact]
  E --> I[Scientific freeze manifest]
  F --> I
  H --> I
  J[Tool response and scorer contracts] --> I
  I --> K[Exposure genesis]
  K --> L[Mutable canonical head registry]
  L --> M[Immutable run-admission spec]
  I --> M
```

#### Per-case lifecycle

```mermaid
stateDiagram-v2
  [*] --> Sealed
  Sealed --> Claimed: durable append
  Claimed --> Invoked: runtime boundary
  Invoked --> CompletedRaw: final generation or terminal runtime event
  CompletedRaw --> ContractValidated
  ContractValidated --> Scored
  Scored --> Persisted
  Claimed --> ExposedUnresolved: crash or apparatus stop
  Invoked --> ExposedUnresolved: crash or apparatus stop
  ExposedUnresolved --> [*]
  Persisted --> [*]
```

The claim commit point is the first valid durable claim artifact. Recovery may complete its journal and head registration under the existing lock, but may never delete it or treat the case as sealed again.

#### Failure ownership and continuation

```mermaid
flowchart TD
  A[Case event] --> B{Post-cutoff data returned?}
  B -- Yes --> C[Harness invalid: stop before next claim]
  B -- No --> D{Recoverable final generation exists?}
  D -- Yes --> E{Brief contract valid?}
  E -- No --> F[Model contract miss: persist and continue]
  E -- Yes --> G[Score five dimensions and continue]
  D -- No --> H{Source, runtime, parser, scorer, or accounting failed?}
  H -- Yes --> I[Apparatus failure: persist boundary and stop]
  H -- No --> J[Model resource or tool-use miss: persist and continue]
```

| Boundary event | Owner | Continue to next sealed case? |
|---|---|---|
| Invalid or out-of-scope model arguments rejected without data | Model tool-use/evidence | Yes |
| Healthy local model-call or token budget exhausted | Model resource | Yes |
| Recoverable final generation violates the brief schema | Model contract | Yes |
| Provider/network timeout, transport error, or no recoverable final generation | Apparatus | No |
| Source/snapshot/executor/scorer failure or unavailable accounting | Apparatus | No |
| Any returned record outside the frozen case or cutoff | Harness invalid | No |

#### Trust boundary

```mermaid
flowchart TB
  subgraph OperatorOnly[Operator-only]
    A[Construction pool and balancing labels]
    B[Gold and audit]
    C[Exposure controls]
    D[Future records]
  end
  subgraph FrozenRuntime[Frozen case runtime]
    E[Case identity and inclusive cutoff]
    F[Three bound evidence tools]
    G[Observed trace]
    H[Structured brief]
  end
  A -->|selects before freeze| E
  B -->|scores after completion| H
  C -->|claims before invocation| E
  D -. never crosses .-> F
  E --> F --> G --> H
```

### Output Structure

```text
lab/eval_v2/
├── bill_case_brief.py                 # task/source/response and verdict contracts
├── bill_case_brief_inventory.py       # feasibility, allocation, freeze, regeneration
├── bill_case_brief_gold.py            # independent reconstruction and audit
├── bill_case_brief_tools.py           # frozen case-bound tool definitions/executors
├── successor_case_brief.py            # preflight and provider-neutral run lifecycle
├── fixtures/
│   ├── bill_case_brief_construction_pool_v1.json
│   ├── bill_case_brief_source_manifest_v1.json
│   ├── bill_case_brief_inventory_v1.json
│   ├── bill_case_brief_source_v1.zip
│   ├── bill_case_brief_gold_v1.json
│   ├── bill_case_brief_freeze_v1.json
│   └── bill_case_brief_exposure_ledger_v1.json
├── specs/
│   └── bill_case_brief_frozen_v1.json # provider-neutral run-admission template
tests/test_eval_v2/
├── test_bill_case_brief_inventory.py
├── test_bill_case_brief_source.py
├── test_bill_case_brief_tools.py
├── test_bill_case_brief_scoring.py
└── test_successor_case_brief.py
```

The implementer may collapse small modules when that improves cohesion, but must preserve separate model-facing derivation and independent-gold derivation paths.

### System-Wide Impact

- `lab/eval_v2/bill_case_brief_corpus.py` remains the corpus-readiness dependency but gains or feeds content-level evidence pins; its current ordered-bill-ID digest is not the final source authority.
- `src/research_runtime/contracts.py` and `src/research_runtime/runtime.py` need a neutral way to distinguish a recoverable final assistant generation from response-format infrastructure failure. Pairwise behavior must remain unchanged.
- `src/research_runtime/tools.py` already supports injected tool definitions; no product registry, API, stdio MCP, HTTP MCP, search, or database schema change is planned.
- `lab/eval_v2/exposure_ledger.py` needs a narrow task-family adapter for scientific-family/spec binding, candidate membership, and claim legality while retaining pairwise defaults and tamper semantics. Case outcomes and cohort state remain runner-owned.
- The staged temporal-sponsorship foundation is an upstream dependency. This plan must not rewrite or weaken its migrations, ingestion, services, or API semantics.

### Risks and Dependencies

- **Immutable source availability:** raw GovInfo package/archive material or a content-complete table manifest must be locally available and digest-pinned. If neither can reconstruct action and vote provenance, U1 is blocked and no candidate may be frozen.
- **Source custody and snapshot consistency:** the staged sponsorship foundation must have a committed revision and migration head, and every required action/sponsorship/vote archive must be locally present and verified. Any database extraction must record the schema revision and use a quiesced or repeatable-read snapshot so concurrent ingestion cannot create a mixed scientific input.
- **Archetype feasibility:** the existing 584 withdrawal episodes and 531 vote-linked bills are encouraging, but do not prove 24 unique eligible measures per archetype or a feasible 48-measure global assignment. U2 fails closed if the executable census cannot prove both.
- **Historical status ambiguity:** action classifications are not sufficient authority by themselves. U1/U3 must version the mapping and reject unmapped material actions, conflicting maximal stages, and same-day order-dependent cases.
- **Archive size and reviewability:** the portable source ZIP may be material. The scientific digest covers ordered logical members and uncompressed canonical bytes; a human-readable manifest and per-case digests keep regeneration and cross-platform review bounded even if container metadata differs.
- **Shared-runtime regression:** outcome provenance and exposure adaptation touch shared seams. Pairwise tests are required characterization coverage before the new family depends on them.
- **Per-case state leakage:** messages, summaries, callbacks, checkpoint state, filesystem state, or subagent state must not cross cases. Fresh namespaces and sentinel isolation tests are required even though execution is sequential.
- **Durability scope:** claim recovery is guaranteed for supported local filesystems and process crashes. Power-loss and network-filesystem durability are out of scope unless implementation adds and verifies the required fsync/locking semantics.
- **Dirty worktree:** implementation begins from staged corpus-readiness and sponsorship changes. Executors must preserve unrelated run artifacts and user changes, and U1 must not produce canonical artifacts until that foundation has an immutable commit identity.

### Alternatives Considered

- **Extend product `get_bill_detail` with an `as_of` argument:** rejected because it currently couples current status, summary, text, actions, and sponsors, creating both leakage risk and an uninformative one-call task.
- **Expose one composite historical brief tool:** rejected because it bypasses the evidence-path behaviors the task family exists to measure.
- **Regenerate from the normalized database alone:** rejected because the database and bill-identity digest do not freeze evidence content or row-level provenance.
- **Share historical tool contracts across product chat, MCP, and evaluation now:** deferred because it expands scope and adds cross-interface parity risk before the evaluation contract is proven.
- **Use eventual outcomes or a model judge for procedural judgment:** rejected because they would contaminate historical gold or make scoring model-dependent.
- **Run cases concurrently:** rejected because a harness-invalidating defect could expose later heldout cases before the stop condition is observed.

---

## Implementation Units

### Execution Order

Execute U1 → U2 → U3 → U5 → U4 → U6 → U7. U5 precedes U4 because wrong-scope observations and recoverable malformed generations require the neutral runtime provenance/error taxonomy before the tools can exercise ownership correctly. U-IDs remain stable even though dependency order is not numeric.

### U1 — Freeze authoritative evidence records and temporal semantics

**Goal:** Produce a portable, content-addressed operator evidence pin and construction pool whose records can later be filtered at an inclusive cutoff without leaking another event from the same normalized row.

**Requirements:** R13-R16, R20, R28, R30, R32-R33; KTD2, KTD3, KTD5, KTD6.

**Approach:**

- Begin with a source-custody gate: record the committed sponsorship-foundation revision and migration head; verify all local authoritative archives and hashes; and, if the database is used for extraction, record a quiesced or repeatable-read snapshot receipt. Stop before writing construction output on any mismatch or ambient source drift.
- Add task-specific evidence and source contracts in `lab/eval_v2/bill_case_brief.py`; reuse canonical JSON and streaming digest conventions from `lab/eval_v2/pairwise.py`.
- Extend the corpus builder or add a dedicated source-freeze path that verifies the existing corpus/backfill manifests, reads pinned authoritative content, and emits atomic action, sponsor, cosponsor-add, cosponsor-withdraw, re-sponsorship, and vote records.
- Give every record a domain/schema/type-separated content ID over canonical natural fields plus immutable source binding; exclude database IDs, retrieval time, ZIP timestamps, permissions, compression details, and other mutable packaging metadata. Reject any conflicting payload for an existing ID.
- Encode inclusive calendar-day semantics, action-local ordering, cross-type same-day non-ordering, and the versioned action-to-stage partial order. Reject ambiguous records before they enter the candidate pool.
- Publish a digest-pinned operator construction pool from these records before U2. Later audit rejection may invalidate or reclassify the pool and rerun allocation, but may never trigger a fresh one-off database replacement query.
- Keep historical title, current status, subjects, summaries, text, and other undated fields out of the model-safe source.

**Likely files:** `lab/eval_v2/bill_case_brief.py`, `lab/eval_v2/bill_case_brief_corpus.py`, a source builder under `scripts/`, `tests/test_eval_v2/test_bill_case_brief_source.py`, `bill_case_brief_source_manifest_v1.json`, and `bill_case_brief_construction_pool_v1.json`. U7 owns the final selected `bill_case_brief_source_v1.zip` after U2 fixes the runtime inventory and cutoffs.

**Execution note:** Characterize the existing corpus-profile and sponsorship-backfill admission behavior before adding content-level pins; the new evidence pin supplements rather than silently reinterprets those fixtures.

**Test scenarios:**

- Happy path: build twice from the same pinned archives and assert identical canonical members, record IDs, per-case digests, and root source digest.
- Edge: an addition before cutoff and withdrawal after cutoff emits only the addition; repeated episodes remain distinct, exact duplicates collapse deterministically, and a same-day addition/withdrawal whose state depends on unknown ordering is rejected.
- Error: a modified archive member, uncommitted foundation revision, schema mismatch, concurrent-source drift, missing provenance locator, content-ID collision, unmapped material action, or conflicting maximal status fails source admission before allocation.
- Integration: load the portable source without a database and reconstruct the same cutoff records and status for representative cases from all six archetypes.
- Integration: rebuild the logical archive on Windows and a second supported environment and compare ordered member-path/uncompressed-byte digests even if ZIP container bytes differ.

**Done when:** source custody and snapshot consistency are verified, the operator evidence pin and construction pool are portable, every record is provenance-bearing and cutoff-admissible, ambiguous histories fail closed, and regeneration no longer depends on current network content or an ambient mutable database.

### U2 — Make archetype feasibility and allocation executable

**Goal:** Turn the six approved archetypes and one-cutoff rule into a deterministic, fail-closed 48-case allocation whose every slot has a three-candidate roster: one selection and two deterministic substitutes.

**Requirements:** R2, R7-R12, R18, R28, R31, R33; KTD4-KTD6.

**Approach:**

- Implement versioned predicates for each archetype, material-change thresholds, evidence-density bands, cutoff-event precedence, ambiguity exclusion, and primary-archetype assignment in `lab/eval_v2/bill_case_brief_inventory.py`.
- Produce the census solely from U1's frozen operator pool. Prove at least 24 unique eligible measures per archetype after all filters, a feasible matching of 48 distinct selections, and one selected plus two ordered deterministic substitutes for each final slot under the global quota/uniqueness constraints.
- Allocate scarce archetypes first, enforce primary quotas and uniqueness, then apply deterministic diversity penalties across chamber, measure type, stage, evidence density, and complexity. Use a contract-salted canonical hash only to break remaining ties.
- Rank the eight selected cases inside each archetype, assign ranks 1-2, 3-4, 5-6, and 7-8 to batches 1-4, and interleave each batch as two six-archetype cycles.
- Freeze ordered eligible and substitute lists in the operator artifact. Audit rejection changes the pool digest and reruns the complete allocator; it never performs an individual substitution against a fresh query. Publish only the selected identity, actual cutoff, primary archetype, batch, canonical position, and frozen digests into the runtime inventory.

**Likely files:** `lab/eval_v2/bill_case_brief_inventory.py`, `tests/test_eval_v2/test_bill_case_brief_inventory.py`, and operator/runtime inventory fixtures.

**Execution note:** Prove the census and global matching before writing the final selection. Do not hand-replace a sparse slot or weaken a quota to make the fixture pass.

**Test scenarios:**

- Happy path: the frozen pool yields exactly 48 distinct case IDs, eight per archetype, four batches of twelve, two of every archetype per batch, and one selected plus two deterministic substitutes for each slot.
- Edge: one measure qualifies for several archetypes; the frozen allocator assigns one primary slot without double counting and produces the same answer after input-order shuffling.
- Error: per-archetype counts pass but overlapping candidates make the global unique assignment impossible; feasibility fails before freeze and emits an actionable census report.
- Integration: regenerate from U1 artifacts in a clean environment and compare every identity, cutoff, assignment, order, batch, and digest with the committed inventory.
- Integration: reject each selected case in turn before freeze and verify the prescribed substitute preserves all quotas, uniqueness, and canonical ordering without consulting a new source.

**Done when:** all selection predicates are versioned, both feasibility proofs pass, the allocator is deterministic and model-independent, and the runtime inventory contains no future or balancing labels.

### U3 — Build independent gold, audit, and five-dimensional scoring

**Goal:** Reconstruct canonical case truth through a code path independent of model-facing materialization and score fact, evidence, judgment, harness, and resource behavior without mutual override.

**Requirements:** R4-R6, R17-R23, R32-R34; KTD6, KTD8, KTD9.

**Approach:**

- Add an independent reconstruction path in `lab/eval_v2/bill_case_brief_gold.py` that reads the pinned raw/operator authority plus only selected identity and cutoff. It must not consume the already cutoff-pruned model source or import model-facing cutoff filtering, status reduction, archetype classification, materialization, or scorer helpers.
- Freeze expected identity, status, dated timeline, sponsorship state, vote facts, unavailable/contradictory evidence, and bounded acceptable next-step/uncertainty anchors for every case.
- Define the strict `LegislativeCaseBrief` response contract with forbidden extra fields, explicit unknown/unavailable states, structured factual nodes, and required-but-possibly-empty citation arrays.
- Correlate tool calls and results into observation IDs, then validate citations against the actual observed trace and constituent record IDs. Complete-empty or unavailable claims cite their observation envelope.
- Emit independent verdicts and diagnostics for factual correctness, evidence-path validity, judgment quality, harness validity, and resource behavior. Do not use eventual outcomes or a model judge.

**Likely files:** `lab/eval_v2/bill_case_brief.py`, `lab/eval_v2/bill_case_brief_gold.py`, `tests/test_eval_v2/test_bill_case_brief_scoring.py`, and `bill_case_brief_gold_v1.json`.

**Test scenarios:**

- Happy path: a canonical witness with observed citations matches every deterministic field and passes all applicable scientific dimensions.
- Edge: facts are correct but citations are empty; fact passes, evidence fails, and judgment remains independent. An explicitly unavailable field with a complete-empty observation passes evidence.
- Error: independently mutate gold filtering/reduction and model-facing filtering/reduction; import-boundary and paired mutation canaries detect each disagreement and mark the harness invalid rather than adapting gold.
- Integration: every selected case is independently reconstructed, and the audit verifies source membership, archetype, cutoff, expected fields, and frozen digests before root freeze.

**Done when:** gold independence is mechanically guarded against shared derivation, all 48 cases audit cleanly, published gold is immutable under the family version, and no verdict dimension can erase or rescue another.

### U4 — Expose snapshot-bound historical research tools

**Goal:** Give the model enough primitive evidence to construct a brief while making out-of-case, post-cutoff, current-state, and ambient tool access impossible.

**Requirements:** R3-R6, R13-R16, R22, R32-R33; KTD1, KTD5-KTD8.

**Depends on:** U5's neutral completion/error taxonomy and pairwise characterization coverage.

**Approach:**

- Define three evaluation-only injected tools in `lab/eval_v2/bill_case_brief_tools.py`: actions/status evidence, sponsorship events/state, and bill-linked roll calls/tallies.
- Bind each executor closure to the active case ID, bill ID, cutoff, and source digest. Validate model-supplied scope before reading the snapshot; mismatches return a data-free scoped observation with explicit completeness.
- Return deterministic observation envelopes with completeness state and only U1 atomic records. If pagination is required, bind cursors to the same frozen scope; otherwise keep the bounded 48-case snapshot unpaginated.
- Build provider-free witness trajectories through `src/research_runtime/tools.py`. A recording model must inspect the assembled prompt, tool schemas, middleware/profile identity, and package/runtime versions it actually receives at bind and invocation time; supplied-name fingerprints alone are insufficient. Reject web, filesystem, execution, subagent, search, full-text, gold, labels, current status, and exposure controls.
- Scan every raw tool result for record membership and cutoff validity before parsing the model response; any leak is harness-invalidating.

**Likely files:** `lab/eval_v2/bill_case_brief_tools.py`, `src/research_runtime/tools.py` only if a neutral assertion hook is needed, and `tests/test_eval_v2/test_bill_case_brief_tools.py`.

**Test scenarios:**

- Happy path: each tool returns only the bound case’s eligible records and stable observation/record IDs, including complete-empty roll-call results.
- Edge: a caller supplies another bill, later cutoff, forged cursor, or direct future vote identity; the response is data-free and the trace records a model-owned scoped misuse.
- Error: inject a future record, unregistered tool, malformed source member, or truncated result without a completeness marker; preflight or raw-result validation invalidates the harness and stops.
- Integration: a provider-free canonical witness researches representative cases from every archetype using only the effective three-tool registry and produces a scoreable brief without calling the canonical exposure claim path.

**Done when:** the effective tool registry is proven minimal, every observation is scope-bound and auditable, and adversarial leakage tests cannot obtain post-cutoff or ambient data.

### U5 — Preserve model output provenance and failure ownership

**Goal:** Make the neutral runtime distinguish model contract/resource misses from apparatus failures without changing existing pairwise semantics.

**Requirements:** R19, R22-R23, R27, R34; KTD1, KTD8-KTD9.

**Approach:**

- Extend `src/research_runtime/contracts.py` to report neutral observables: invocation start, terminal phase, raw final assistant content, completion provenance, provider-structured-output presence, exception kind, trace, and accounting availability.
- Update `src/research_runtime/runtime.py` to capture the last assistant generation before provider-structured parsing can discard it, or deliberately run raw completion followed by strict task-level parsing. The shared layer does not assign case-brief ownership.
- Let the case-brief adapter classify invalid/out-of-scope arguments and correctly enforced local model-call/token budgets as model-owned resource/tool-use misses. Provider/network timeouts, broken limiters, unavailable accounting, and executor failures remain apparatus-owned.
- Persist raw completion and trace diagnostics even when structured validation fails; do not retry or auto-repair a heldout case.
- Preserve pairwise runtime outputs and existing callers through backward-compatible fields/defaults and characterization tests.

**Likely files:** `src/research_runtime/contracts.py`, `src/research_runtime/runtime.py`, `tests/test_research_runtime/`, and case-brief runtime tests.

**Execution note:** Add pairwise characterization cases first because this unit changes a shared runtime boundary.

**Test scenarios:**

- Happy path: valid structured output preserves both raw completion provenance and parsed response with unchanged pairwise behavior.
- Edge: a final assistant message exists but violates `LegislativeCaseBrief`; the neutral runtime preserves it and the case adapter assigns a model-owned miss with continuation allowed.
- Error: response-format negotiation, parser, transport, source executor, or accounting fails without a recoverable final generation; the result is apparatus-owned and continuation is denied.
- Integration: feed the same neutral runtime outcomes through pairwise and case-brief adapters and verify each keeps its task-specific ownership contract.

**Done when:** the runtime exposes enough provenance for task adapters to assign ownership correctly, all existing research-runtime and pairwise tests pass, and completed malformed output no longer masquerades as apparatus failure.

### U6 — Generalize exposure and add crash-safe case orchestration

**Goal:** Support the new family’s claims and separate outcome journal while retaining the pairwise ledger’s append-only, tamper-evident, claim-before-invocation guarantees.

**Requirements:** R24-R27, R34-R35; KTD9-KTD10.

**Approach:**

- Introduce a minimal task-family adapter in `lab/eval_v2/exposure_ledger.py` for scientific-family/spec identity, candidate membership, and claim legality. Preserve the current pairwise adapter as the default; do not move case outcomes or cohort-state derivation into the exposure core.
- Implement exposure-genesis creation, admission, and registration logic and prove it with a temporary synthetic family. U7 exclusively creates and registers the canonical case-brief genesis after scientific-manifest publication. Each immutable run-admission spec binds the scientific digest, current canonical ledger head, claim adapter contract, and model/runtime configuration.
- Add `lab/eval_v2/successor_case_brief.py` with digest-complete preflight, a fresh case conversation/checkpoint/runtime namespace, canonical sequential execution, a durable claim immediately before `runtime.run`, and an append-only write-exclusive outcome journal bound to claim, run, spec, and scientific freeze.
- Define the first valid durable claim artifact as the conservative exposure commit point. On restart, reconcile claim artifacts, journal entries, canonical head, inventory order, and outcome journal under the existing lock/CAS boundary; adopt a valid orphan as exposed, reject conflicting or malformed orphans, and resume only at the first truly sealed case.
- Stop before the next claim on any apparatus or harness failure. Persist and continue on model-owned misses. Never retry or repair a claimed case under the same heldout spec.

**Likely files:** `lab/eval_v2/exposure_ledger.py`, `lab/eval_v2/successor_case_brief.py`, `lab/eval_v2/fixtures/heldout_exposure_heads_v1.json`, `tests/test_eval_v2/test_exposure_ledger.py`, and `tests/test_eval_v2/test_successor_case_brief.py`.

**Test scenarios:**

- Happy path: a temporary synthetic family claims, invokes, scores, and persists sequentially while runner-derived state reports exact submitted/completed/scored/still-sealed sets; the canonical case-brief ledger remains unchanged.
- Edge: inject process death after claim creation, journal creation, registry temporary-file durability, registry replacement, invocation, raw completion, and outcome persistence; reconciliation produces exactly sealed, exposed-unresolved, or completed state and never reinvokes a claim.
- Error: tampered predecessor, wrong scientific digest, stale run-spec head, concurrent same/different-candidate claim, orphan outcome, duplicate outcome, future-record harness failure, or claim/outcome disagreement is rejected and no later case is claimed.
- Integration: all existing pairwise ledger tamper, rollback, write-ahead, reuse, registry, spec-binding, and Windows-lock tests retain their prior meaning under the adapter design.
- Integration: concurrent processes claiming candidates across one and two task families preserve one canonical registry tip with no lost update; a sentinel written into case N's runtime state is unobservable to case N+1.

**Done when:** both task families validate through the same narrow tamper-evident claim core, outcome reconciliation cannot duplicate or erase exposure, per-case state is isolated, and stop/continue ownership is proven at every durable boundary supported by the local-filesystem durability contract.

### U7 — Generate, independently audit, and freeze the 48-case family

**Goal:** Produce the committed run-ready inventory, source, gold, contracts, and freeze manifest without exposing a case to a live model.

**Requirements:** R1-R35; KTD2-KTD11.

**Approach:**

- Run U1-U2 generation against the pinned Congress 118 authority; review the feasibility report and stop if any archetype or global assignment fails.
- Materialize the model-safe inventory and portable cutoff source, then run U3’s independent reconstruction and scorer canaries across all 48 cases.
- Generate all artifacts into a noncanonical staging location, run every audit there, publish immutable versioned members with exclusive creation, and write the scientific manifest last as the sole canonicalization point. Existing canonical files are never overwritten; any post-publication correction creates a new family version.
- Freeze the response schema, effective tool/prompt/runtime profile, scoring contract, resource budget policy, canonical order, construction pool, inventory, source, and gold under the scientific manifest. Only after publication create and register exposure genesis, then create the provider-neutral run-admission template.
- Run U4 provider-free canonical witnesses without the production claim function. Run U5/U6 lifecycle tests against a temporary synthetic family or cloned test ledger; snapshot and compare the canonical case-brief head before and after all witnesses.
- Update the corpus-readiness review or add a focused freeze review recording exact artifact identities, feasibility counts, audit verdicts, limitations, and the command needed for the later Qwen run.
- Do not run Qwen, tune prompts from model behavior, or change the frozen artifacts in response to any model result in this unit.

**Likely files:** the construction pool, inventory, logical source archive, gold, scientific manifest, exposure genesis, run-admission spec, `docs/reviews/` freeze evidence, and focused regeneration/readiness scripts.

**Execution note:** Freeze is atomic: partial fixture output remains construction material and must never be registered as the canonical heldout family.

**Test scenarios:**

- Happy path: clean regeneration yields all 48 cases, four balanced batches, independently passing audits, valid tool witnesses, scorer canaries, and one scientific digest matching committed artifacts.
- Edge: run generation with shuffled input order and a fresh pinned import; canonical identities, cutoffs, assignments, batches, member order, and digests remain unchanged.
- Error: inject failure after every staging/publication step; no family is admitted before the scientific manifest exists, every manifest reference is already durable when it appears, and a crash before exposure registration resumes without rewriting scientific members.
- Error: mutate one source member, gold field, response schema, scorer rule, effective tool/profile identity, runtime identity, scientific binding, or exposure predecessor; preflight fails before any live-model claim.
- Integration: execute the full provider-free Verification Contract from a clean checkout and reach a run-ready state with every case still sealed.

**Done when:** the scientific manifest was published last and admits all required artifacts/canaries, exposure genesis correctly binds it without circularity, the canonical head is unchanged by provider-free witnesses, every case remains sealed, and a later operator can run the Qwen probe without changing code or reconstructing scientific inputs.

---

## Verification Contract

### Verification Matrix

| Gate | Command or evidence | Required result |
|---|---|---|
| Source-custody prerequisite | The U1 builder records the committed sponsorship-foundation revision/migration head, verifies all local archive hashes, and captures a quiesced or repeatable-read extraction receipt when a database is used. | Reject uncommitted foundation code, missing/drifted archives, schema mismatch, current-network dependence, or mixed-state extraction before writing a construction pool. |
| Focused corpus/source | `.venv\Scripts\python.exe -m pytest tests/test_eval_v2/test_bill_case_brief_corpus.py tests/test_eval_v2/test_bill_case_brief_source.py -q -p no:cacheprovider --basetemp .tmp/pytest-bill-case-source` | Existing corpus/backfill admission passes; content pins, atomization, cutoff, provenance, and ambiguity cases pass. |
| Inventory and gold | `.venv\Scripts\python.exe -m pytest tests/test_eval_v2/test_bill_case_brief_inventory.py tests/test_eval_v2/test_bill_case_brief_scoring.py -q -p no:cacheprovider --basetemp .tmp/pytest-bill-case-inventory` | Feasibility, exact 6×8 allocation, batching, clean regeneration, independent audit, and five verdict dimensions pass. |
| Tools and runtime | `.venv\Scripts\python.exe -m pytest tests/test_eval_v2/test_bill_case_brief_tools.py tests/test_eval_v2/test_successor_case_brief.py tests/test_research_runtime -q -p no:cacheprovider --basetemp .tmp/pytest-bill-case-runtime` | Minimal effective tool registry, leakage defenses, model/apparatus ownership, and provider-free witnesses pass. |
| Exposure regression | `.venv\Scripts\python.exe -m pytest tests/test_eval_v2/test_exposure_ledger.py tests/test_eval_v2/test_successor_spike.py tests/test_eval_v2/test_successor_heldout.py tests/test_eval_v2/test_boundary.py -q -p no:cacheprovider --basetemp .tmp/pytest-bill-case-exposure` | New family validates while pairwise ledger, runtime, and boundary semantics remain unchanged. |
| Full evaluation suite | `.venv\Scripts\python.exe -m pytest tests/test_research_runtime tests/test_eval_v2 -q -p no:cacheprovider --basetemp .tmp/pytest-eval-v2` | Entire research-runtime and eval-v2 suite passes with no unowned failure. |
| Static checks | `.venv\Scripts\ruff.exe check lab/eval_v2 src/research_runtime tests/test_eval_v2 tests/test_research_runtime scripts` and `.venv\Scripts\ruff.exe format --check lab/eval_v2 src/research_runtime tests/test_eval_v2 tests/test_research_runtime scripts` | No lint or formatting violations in touched Python surfaces. |
| Deterministic regeneration | `.venv\Scripts\python.exe -m lab.eval_v2.bill_case_brief_inventory build --source-manifest lab/eval_v2/fixtures/bill_case_brief_source_manifest_v1.json --output .tmp/bill-case-brief-regeneration --compare lab/eval_v2/fixtures/bill_case_brief_freeze_v1.json`, repeated with shuffled input enumeration. | Canonical JSON artifacts and ordered logical source-member digests match the committed scientific manifest; container bytes need not match when only compression metadata differs. |
| Freeze preflight | `.venv\Scripts\python.exe -m lab.eval_v2.successor_case_brief preflight --spec lab/eval_v2/specs/bill_case_brief_frozen_v1.json --no-provider` | Scientific, exposure-genesis/current-head, contract, source, gold, scorer, effective tool/profile, and runtime digests admit; the canonical head is unchanged; all 48 cases remain sealed; no provider request occurs. |
| Atomic publication and recovery | Run U7 staging/publication and U6 claim/outcome fault-injection tests at every named durable boundary. | No partial family is admitted before the scientific manifest is written last; valid orphan claims remain exposed; exact sealed/exposed-unresolved/completed sets reconcile; conflicting artifacts never overwrite canonical state. |

### Scientific Canaries

- A future withdrawal, re-sponsorship, action, or vote added to construction input cannot enter an earlier cutoff observation.
- Correct facts without observed citations fail evidence only; a complete-empty observation can support an unavailable claim.
- Stored-gold mutation is detected by independent reconstruction before scoring a model.
- Mutating either model-facing derivation or independent-gold derivation is detected without the other path adapting.
- A wrong-scope model call returns no data and remains model-owned; a wrong-scope data return invalidates the harness.
- A recoverable malformed final generation is model-owned and continuation-safe; a formatter/parser failure without one is apparatus-owned and stops.
- A crash after claim never permits reinvocation or heldout reuse.
- Every model-bound tool schema belongs to the frozen three-tool registry; filesystem, execution, subagent, web, production search, full text, current status, gold, labels, and exposure controls are absent.
- Case N+1 cannot observe a sentinel placed in case N's messages, checkpoint, callbacks, or runtime state.

### Verification Ownership

- U1-U2 own deterministic construction and source evidence.
- U3 owns independent gold and scorer canaries.
- U4-U5 own tool-surface and runtime-ownership evidence.
- U6 owns exposure, stop/resume, and pairwise regression evidence.
- U7 runs the complete matrix and records the canonical freeze review.

---

## Definition of Done

- The repository contains one implementation-ready, content-addressed 48-case Congress 118 family with exactly six archetypes of eight and four interleaved batches of twelve.
- The committed construction source is immutable and portable; every substantive record has an effective date, source binding, content-derived ID, cutoff scope, and explicit completeness at the observation level.
- Feasibility proves both 24 unique eligible candidates per archetype and one valid global assignment of 48 unique measures; no quota, uniqueness rule, or ambiguity filter was relaxed.
- The scientific manifest binds the construction pool, runtime inventory, cutoff-pruned source, independent gold/audit, prompt/tool/profile/scorer contracts, budgets, and canonical order; exposure genesis binds that immutable digest and candidate universe without creating a cycle.
- The model can access only three case-bound historical evidence tools; raw-result validation and adversarial tests prove no future, current-state, ambient, gold, label, or exposure data crosses the trust boundary.
- Factual, evidence, judgment, harness, and resource verdicts are independent, traceable, and covered by deterministic canaries.
- Completed malformed generations, model tool misuse, resource exhaustion, apparatus failures, and post-cutoff harness leakage receive the ownership and continuation behavior defined by R22-R23 and R34-R35.
- Exposure is append-only and crash-safe within the supported local-filesystem/process-crash contract: claim precedes invocation, outcomes use a separate append-only journal, valid orphan claims remain exposed, claimed cases are never retried, and restart resumes only from truly sealed cases.
- Existing pairwise and research-runtime behavior remains covered and passing.
- All commands in the Verification Contract pass from a clean checkout, deterministic regeneration matches committed digests, and the freeze review records the evidence.
- Every case remains sealed from live-model exposure at completion; the Qwen run can begin later without changing code or frozen scientific artifacts.
