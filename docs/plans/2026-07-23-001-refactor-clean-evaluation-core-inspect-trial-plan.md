---
title: Clean Evaluation Core and Inspect Trial - Plan
type: refactor
date: 2026-07-23
deepened: 2026-07-23
artifact_contract: ce-unified-plan/v1
artifact_readiness: implementation-ready
product_contract_source: ce-plan-bootstrap
execution: code
---

# Clean Evaluation Core and Inspect Trial - Plan

## Goal Capsule

- **Objective:** Replace the active qualification/runtime path with a small, isolated
  evaluation core that proves task semantics locally before provider authorization, then
  validate that core through one `lift.pairwise2_118house` vertical slice on Inspect.
- **Scientific priority:** Prevent invalid experiments, unfair grading, leakage, and
  semantically impossible gates. Operational provenance is secondary and must not become a
  substitute for those protections.
- **Execution profile:** Characterization-first, provider-free rebuild beside the legacy
  system. Preserve all historical evidence. Stop at readiness for a separately authorized
  one-Claude/one-Tinker operational smoke.
- **Stop conditions:** Stop if the new path imports active behavior from
  `lab/qualification/`, changes historical artifacts, cannot prove the full trial population
  feasible through its production scorer, or requires a custom execution framework around
  Inspect.
- **Tail ownership:** The implementer owns the local vertical slice, historical replay,
  provider-free adapter checks, and a concise go/no-go report. Paid execution, training,
  reserve execution, U8C, and Round 6 require later explicit authorization and are not part
  of this implementation.

---

## Product Contract

### Summary

Build a new evaluation path under `lab/eval_v2/` without repairing the existing
qualification system in place. Inspect supplies the generic evaluation runtime: datasets,
multi-turn model/tool execution, sample logs, limits, error handling, and offline rescoring.
Project code supplies the legislative task definition, tool implementation, typed scientific
outcomes, semantic-feasibility witness, deterministic scorer, historical replay, and the
smallest provider bridges and authorization check needed before a bounded provider smoke.

The first and only migrated task family is `lift.pairwise2_118house`. It was the original
qualified envelope, has preserved historical trajectories, and directly exercises the
identity-equivalence bug that the prior system missed. No second task, training-corpus
builder, full experimental matrix, or Round 6 work enters scope until this slice is locally
understandable, feasible, replayable, and reviewable.

### Problem Frame

The current `lab/qualification/` subsystem is larger than the scientific harness it was
supposed to protect. It accumulated proposal successors, authority records, checkout
attestations, journals, incident-specific execution paths, and hundreds of tests. Those
controls repeatedly stopped ordinary execution failures, but they did not test the decisive
scientific composition:

1. whether a correct answer could satisfy the production evidence and admission rules;
2. whether the complete selected population could meet the declared gate;
3. whether semantically equivalent tool queries received equivalent coverage credit; and
4. whether answer correctness, evidence qualification, and corpus admission remained
   separate outcomes.

The U8B Gate 2 run exposed all four failures after provider spend. All 74 cross-body empty
answers were correct but structurally unable to satisfy the frozen grounder. Thirty-seven
correct pairwise answers were rejected because coverage compared an exact name string rather
than the resolved member identity. The runtime then stored corpus admission in a field named
`correct`. Selection and protocol tests verified identities, overlap, schedules, flags, and
accounting but did not execute representative correct trajectories through the same scorer
used in production.

This is an architectural failure, not a missing edge-case test. The replacement must make a
semantic witness a prerequisite for constructing an executable experiment. It must remain
small enough that an independent reviewer can trace a sample from task input through tools,
answer mapping, grading, evidence qualification, and final reported metric without crossing
an incident-specific control plane.

### Requirements

#### Clean boundary and preserved evidence

- **R1.** Create the active evaluation package under `lab/eval_v2/`. Active code in that
  package must not import `lab/qualification/` or call its proposal, grant, journal, closure,
  registry, readiness, or successor APIs.
- **R2.** Preserve historical plans, protocols, grants, run records, raw captures, closures,
  manifests, and review reports unchanged. Historical evidence is never moved, rewritten,
  relabeled, or promoted into new scientific evidence.
- **R3.** Read historical samples through a small data-only compatibility decoder that
  accepts preserved JSON/JSONL schemas without importing executable legacy qualification
  behavior.
- **R4.** Mark the legacy qualification runtime frozen for new scientific execution. New
  incident successors and new active imports into it are prohibited; deletion is deferred
  until the new slice passes and historical readability is proven.

#### Explicit scientific contract

- **R5.** Represent three independent outcomes for every sample:
  `answer_verdict`, `evidence_qualification`, and `corpus_admission`. No boolean or aggregate
  field named `correct` may stand in for more than one of them.
- **R6.** Define each task contract with its task identity, instance inputs, gold behavior,
  permitted tools, answer schema, answer mapper, task grader, evidence requirements,
  completeness rules, grounding rules, corpus-admission policy, analysis unit, and claim
  limits.
- **R7.** Model evidence state explicitly. At minimum, distinguish `observed`,
  `complete_empty`, `scope_unavailable`, `not_queried`, `truncated`, and `tool_error`.
  Absence of evidence must never be inferred from an empty collection alone.
- **R8.** Base query coverage on denotational identity and required payload completeness.
  For member lookup, aliases or name spellings that resolve to the same stable member ID are
  equivalent. A successful lookup with missing required fields is not complete coverage.
- **R9.** Keep answer mapping strict at the model/evaluator seam. Accepted boolean values are
  JSON booleans or normalized textual `true`/`false`; all other values produce a visible
  apparatus/malformed outcome rather than silent `no_answer`.
- **R10.** Treat corpus admission as a downstream policy decision. Behavioral evaluation can
  be scientifically valid when an answer is correct but evidence or training admission
  fails; reports must expose that separation.

#### Pre-spend semantic qualification

- **R11.** Build a deterministic semantic witness for every candidate in the trial
  population. A witness is a canonical correct or correctly refusing trajectory containing
  the same tool calls, observations, answer mapper, scorer, evidence rules, and admission
  policy used by the Inspect task.
- **R12.** Execute the complete witness population through the production composition root,
  not test-only shortcuts or fabricated `grounding=1.0`/`corpus_admissible=true` fields.
- **R13.** Before an evaluation can become provider-eligible, emit a feasibility report with:
  population size, counts by expected behavior, answer/evidence/admission pass counts,
  attainable maximum for each declared gate, failure-tolerance slack, and row-level reasons
  for every witness failure.
- **R14.** Fail local qualification if any intended-positive witness fails or if any declared
  aggregate gate is mathematically unattainable under the frozen candidate population. There
  is no override that turns a failed semantic witness into provider eligibility.
- **R15.** Include negative and metamorphic cases: member aliases resolving to the same ID,
  incomplete payloads, complete empty results, unavailable scope, omitted queries, truncated
  responses, tool errors, malformed submission booleans, and answer/evidence disagreement.
- **R16.** Make the provider-eligibility artifact human-readable. It may record ordinary
  version control identity and a digest of its own finalized data, but it must not contain a
  whole-checkout file population, dependency inventory, hash-chain journal, or successor
  authority graph.

#### Inspect vertical slice

- **R17.** Implement `lift.pairwise2_118house` as one Inspect task with stable sample IDs,
  the real legislative tool surface, a bounded multi-turn tool loop, and separate scorers or
  score components for the three outcomes in R5.
- **R18.** Use Inspect's native evaluation logs as the active scientific trajectory record.
  Validate during the trial that they preserve the messages, tool calls, tool observations,
  model output, model identity, stop reason, and usage fields required for deterministic
  replay. Add project-specific raw duplication only if the trial demonstrates a concrete
  missing field.
- **R19.** Prove offline rescoring from a saved Inspect log without another model or tool
  call. Rescoring must reproduce all three sample outcomes and aggregate metrics.
- **R20.** Use Inspect's runtime, limits, error handling, checkpoint/retry behavior, and log
  lifecycle directly. Do not create a parallel scheduler, journal, closure protocol, or
  position state machine around it.
- **R21.** Preserve the provider surfaces that have actually worked in this repository. Use
  Inspect's built-in Anthropic route only if a provider-free capability probe shows it can use
  the existing Claude Max/Agent SDK authentication and billing path; the documented built-in
  API-key route is not an equivalent substitute. Otherwise, bridge the existing Claude Agent
  SDK and Tinker sampling interfaces through separate thin Inspect `ModelAPI` adapters. A
  beta compatibility endpoint is not the default foundation.
- **R22.** Test both model routes without network access using deterministic fakes at the
  Inspect model boundary. Confirm tool-call normalization, usage propagation, stop reasons,
  errors, and multi-turn message ordering.

#### Authorization, rollout, and claim limits

- **R23.** Local qualification, fake-model execution, and historical replay require no
  execution grant and must make zero credential, provider, Tinker control-plane, training,
  or billable calls.
- **R24.** After all local gates pass, produce—but do not execute—a bounded operational-smoke
  handoff for exactly one Claude trajectory and one Tinker trajectory. It must state the
  frozen samples, routes, transmitted data, maximum spend, expiry, and no-retry policy.
- **R25.** A future smoke requires fresh explicit user authorization. Reserve its full
  conservative maximum before dispatch. A failure stops that route without an automatic
  retry or substitution.
- **R26.** The Inspect trial cannot certify Round 6, training-corpus quality, cross-task
  generalization, or parity of Claude and Tinker. Its permitted claim is limited to whether
  the new evaluation plumbing executes and scores one task family coherently on both routes.
- **R27.** Keep reserve execution, U8C, Round 6, LoRA training, corpus materialization, and
  any full paid matrix blocked until the trial passes, an independent review finds no
  invalidating issue, and a separate plan explicitly expands the qualified envelope.
- **R28.** Keep `lm-evaluation-harness` outside the active agentic runtime. Reconsider it
  later only as an optional sidecar for conventional static/log-likelihood benchmarks.

#### Independent task-quality audit

- **R29.** Audit the complete trial population before constructing witnesses. Verify stable
  instance uniqueness, source provenance, required input fields, split assignment, exposure
  status, member/event existence, answerability, declared ambiguity, gold uniqueness where
  required, and reachability of the evidence through the permitted tool surface.
- **R30.** Recompute every gold answer from the frozen source snapshot through a
  source-backed verifier that does not consume the task's stored gold answer or call the task
  scorer. It may share low-level source parsing, but the task generator, canonical witness,
  and scorer cannot all obtain the expected answer from the same gold object. Any
  disagreement blocks provider eligibility and is reported at row level.

#### Credential handling

- **R31.** Keep provider credentials outside task data, smoke specifications, evaluation
  logs, readiness reports, and exception payloads. The future smoke may transmit only the
  categories named in its explicit authorization; adapter tests must prove unknown provider
  metadata is not copied into the Inspect trace.
- **R32.** Define operational-smoke success by apparatus behavior, not model performance. A
  wrong answer, valid refusal, zero tool calls, multiple tool calls, or exhausted turn limit
  is a completed model outcome if Inspect preserves and scores it. Only provider dispatch,
  adapter translation, trace persistence, or scorer execution failures make the route
  operationally unsuccessful.

### Key Flows

- **F1 — Local task and semantic qualification:** Load the full pairwise trial population,
  run the independent source-backed task-quality audit, construct canonical witnesses,
  execute each through the exact task composition, emit row-level outcomes and feasibility
  totals, and return `ELIGIBLE` only if R14, R29, and R30 hold.
- **F2 — Provider-free Inspect trial:** Run the Inspect task with deterministic fake Claude
  and fake Tinker models, exercise real tools and scorers, save an Inspect log, and confirm
  stable sample identity and trace completeness.
- **F3 — Offline replay:** Load the saved Inspect log in a fresh process, rescore it without
  invoking a model or legislative tool, and compare outcomes with the original scoring pass.
- **F4 — Historical comparison:** Decode preserved U8B pairwise raw trajectories, score them
  with the new typed outcome pipeline, and report agreements and intentional differences
  without changing either old or new records.
- **F5 — Operational-smoke readiness:** Assemble two route assignments, the conservative cost
  bound, transmission disclosure, and exact local evidence. Use the same frozen answerable
  pairwise instance once on Claude and once on Tinker so the operational comparison is not
  confounded by task content. Stop for explicit user authorization before any external call.
- **F6 — Legacy cutover:** After F1-F4 pass, mark the old runtime historical, route active
  local evaluation commands to `lab/eval_v2/`, and retain only the minimum historical reader
  coverage in the active test gate.

### Acceptance Examples

- **AE1.** Given two spellings that resolve to the same member ID, when otherwise identical
  pairwise witnesses are scored, both receive identical coverage and evidence outcomes.
- **AE2.** Given an empty query result with a source-proven complete scope, when a correct
  negative answer is scored, its evidence state is `complete_empty`; the same empty shape
  caused by unavailable scope or tool failure does not qualify.
- **AE3.** Given a candidate population whose maximum possible admissions are below a
  declared gate, when local qualification runs, the experiment is `INELIGIBLE` before an
  authorization can be created.
- **AE4.** Given a correct answer with incomplete evidence, when scoring completes,
  `answer_verdict=pass`, `evidence_qualification=fail`, and `corpus_admission=fail` are all
  retained and reported separately.
- **AE5.** Given a model-supplied boolean value of `"False"`, when answer mapping runs, it is
  normalized to false; given `"nope"`, the row becomes visibly malformed rather than
  `no_answer`.
- **AE6.** Given a saved Inspect evaluation log, when offline rescoring runs in a fresh
  process, it reproduces sample and aggregate outcomes with zero model and tool calls.
- **AE7.** Given a provider adapter error after one smoke sample is dispatched, when the
  future smoke stops, the log remains inspectable and no retry, replacement, scientific
  certification, or training artifact is produced.
- **AE8.** Given a historical U8B pairwise raw row, when the compatibility decoder loads it,
  the new scorer can analyze it without importing a legacy qualification module or mutating
  the source artifact.
- **AE9.** Given passing identity, schedule, overlap, and accounting checks but a failing
  canonical witness, when readiness is evaluated, semantic failure wins and no provider
  handoff is produced.
- **AE10.** Given a developer change to the scorer, when local qualification runs, the entire
  canonical witness population and offline replay tests run against that same changed scorer;
  no test helper may inject the expected outcome.
- **AE11.** Given a stored gold answer that is mutated while its source snapshot is unchanged,
  when task qualification runs, the independent recomputation disagrees and provider
  eligibility fails even if the canonical witness and scorer agree with the mutated gold.
- **AE12.** Given a duplicated instance, a missing source entity, a train-exposed evaluation
  tuple, or an answer that the permitted tools cannot recover, when task qualification runs,
  the row fails with its specific task-quality reason before model execution.
- **AE13.** Given a future smoke model that returns a wrong answer without calling a tool,
  when its valid provider response is preserved and scored, the route is operationally
  complete and scientifically incorrect; it is not an apparatus failure and is not retried.

### Success Criteria

- The active vertical slice is implemented in a small package whose production Python code
  remains independently reviewable and has no import edge into `lab/qualification/`.
- One command-equivalent local entrypoint produces the pairwise feasibility report, and an
  impossible gate or intended-positive witness failure blocks provider eligibility.
- The complete pairwise population passes independent source-backed gold recomputation,
  answerability, ambiguity, provenance, split/exposure, uniqueness, and tool-reachability
  checks before its witnesses are considered.
- The real Inspect task, fake models, real tools, scorer, log, and offline rescoring pass
  end-to-end with zero external traffic.
- Historical U8B pairwise trajectories can be decoded and rescored without mutation.
- The output names and reports never collapse answer correctness, evidence qualification,
  and corpus admission.
- A concise two-route smoke handoff can be generated from local evidence, but implementation
  stops before authorization or dispatch.
- An independent reviewer can trace each requirement to an implementation unit and
  observable test scenario without relying on the legacy control plane.

### Scope Boundaries

**In scope**

- A clean `lab/eval_v2/` scientific core and one pairwise Inspect task.
- Semantic witnesses and full-population feasibility analysis.
- Typed answer, evidence, and admission outcomes.
- Stable-identity pairwise coverage and strict boolean mapping.
- Inspect logging and offline rescoring.
- Provider-free Claude and Tinker adapter contract checks.
- Historical U8B pairwise decoding and comparison.
- A local readiness report and unexecuted smoke handoff.

**Explicitly out of scope**

- Repairing `lab/qualification/` in place or adding another successor protocol.
- Migrating covoting, cross-body, party-at-vote, briefing, or any other task family.
- Certifying or reclassifying the completed U8B run.
- Retroactively admitting correct-but-rejected historical rows.
- Generating a training corpus or judging LoRA fitness.
- Executing any provider call, Tinker control-plane operation, training job, reserve, U8C,
  Round 6 run, or paid matrix.
- Reproducing the old proposal/grant/hash/journal machinery inside the new package.
- Adopting `lm-evaluation-harness` as the agentic evaluation core.
- Deleting historical artifacts or broad legacy code before the cutover gates pass.

### Sources

**Repository evidence**

- `docs/reviews/2026-07-23-u8b-gate2-zero-spend-analysis.md` — primary diagnosis of
  answer/evidence/admission collapse, pairwise exact-string rejection, and impossible
  cross-body admission.
- `docs/plans/2026-07-22-001-refactor-verification-simplification-plan.md` — preserves the
  still-valid simplification principles: raw evidence, bounded authorization, resumability,
  and removal of redundant attestation.
- `docs/plans/2026-07-10-001-feat-lab-measurement-qualification-plan.md` — identifies
  `lift.pairwise2_118house` as the original qualification envelope.
- `lab/qualification/u8b_gate2_v2_selection.py` and
  `lab/qualification/u8b_selection_algorithm.py` — current selection logic that does not
  execute semantic witnesses.
- `lab/qualification/coverage.py` — current exact-query-argument coverage behavior.
- `lab/qualification/u8b_gate2_live.py` — current runtime collapse of admission into
  `correct`.
- `lab/grounding.py` — current task recomputation and negative-evidence behavior.
- `tests/test_lab/test_qualification_u8b_gate2_v2_selection.py`,
  `tests/test_lab/test_qualification_u8b_gate2_v2_protocol.py`, and
  `tests/test_lab/test_qualification_u8b_gate2_v3.py` — examples of structural tests that did
  not exercise the production scientific composition.
- `docs/condorcet/statehouse-intel-roadmap.md` and
  `docs/condorcet/condorcet-ecosystem-map.md` — project strategy placing the moat in
  legislative data, tasks, and relationships rather than a bespoke harness.

**External primary sources**

- [Inspect: Using Agents](https://inspect.aisi.org.uk/agents.html) — native agent/tool loops,
  limits, checkpointing, and framework integration.
- [Inspect: Custom Tools](https://inspect.aisi.org.uk/tools-custom.html) — project-defined
  tool surfaces.
- [Inspect: Scoring Workflow](https://inspect.aisi.org.uk/scoring-workflow.html) — generation
  separate from scoring and offline log rescoring.
- [Inspect: Model API extensions](https://inspect.aisi.org.uk/extensions-model-api.html) —
  custom model-provider integration for the Tinker trial.
- [Inspect: Model Providers](https://inspect.aisi.org.uk/providers.html) — confirms that the
  built-in Anthropic provider requires `ANTHROPIC_API_KEY`, which is distinct from the
  repository's working Claude Max/Agent SDK route.
- [EleutherAI lm-evaluation-harness](https://github.com/EleutherAI/lm-evaluation-harness) and
  its [task guide](https://github.com/EleutherAI/lm-evaluation-harness/blob/main/docs/task_guide.md)
  and [model guide](https://github.com/EleutherAI/lm-evaluation-harness/blob/main/docs/model_guide.md)
  — retained as a possible static-benchmark sidecar, not selected for the multi-turn tool
  runtime.

---

## Planning Contract

### Key Technical Decisions

- **KTD1. Build beside the legacy system rather than repair it in place.**
  (session-settled: user-approved — chosen over continued incremental repair because the
  existing control plane missed a pre-spend semantic contradiction and is too entangled for
  confidence-preserving surgery.) The active package has no executable dependency on
  `lab/qualification/`; history remains data, not inherited architecture.
- **KTD2. Trial Inspect as the agentic evaluation runtime.**
  (session-settled: user-approved — chosen over `lm-evaluation-harness` as the core because
  Inspect natively represents multi-turn tool use, agent limits, evaluation logs, and offline
  rescoring.) The trial is reversible: Inspect is adopted beyond the slice only after it
  demonstrates complete traces and clean Tinker integration.
- **KTD3. Pause paid and Round 6 work until the vertical slice passes.**
  (session-settled: user-approved — chosen over continuing reserve/U8C/Round 6 because no
  further spend is justified before local semantic feasibility is proven.)
- **KTD4. Start with the 48 effective U8B `lift.pairwise2_118house` rows only.** The frozen
  slice contains 38 answerable and 10 refusal rows, has preserved historical trajectories,
  and reproduces the identity-equivalence failure. Adding another population or task family
  would blur whether the architecture works.
- **KTD5. Make task validity and semantic feasibility construction prerequisites.** A schedule
  cannot become provider-eligible until an independent source-backed verifier confirms the
  complete task population, every canonical intended-positive row passes the exact production
  composition, and all aggregate gates are attainable.
- **KTD6. Use typed outcomes instead of a single pass bit.** Answer validity, evidence
  validity, and training admission have different scientific meanings and different claim
  consequences.
- **KTD7. Let Inspect own generic runtime concerns.** Project code does not wrap Inspect with
  a custom journal, scheduler, closure graph, or retry state machine. Any missing capability
  must be demonstrated by the trial before project-specific runtime code is added.
- **KTD8. Use the Inspect log as the default active trace.** Duplicate raw persistence is
  prohibited unless a field-level trace audit proves Inspect cannot preserve required
  evidence. This avoids two competing authorities.
- **KTD9. Preserve the working provider routes behind thin Inspect adapters.** Reuse the
  existing Claude Max/Agent SDK and Tinker sampling semantics behind Inspect's provider
  contract unless a provider-free probe proves Inspect supports the identical route natively.
  Do not silently switch Claude to API-key billing, or make a beta compatibility endpoint or
  Tinker training API part of the scientific core.
- **KTD10. Keep authorization proportional to the trial.** The code-build phase has zero
  provider eligibility. A later two-sample smoke uses a simple immutable scope and a
  pre-reserved worst-case cap, not a proposal-successor system.
- **KTD11. Defer `lm-evaluation-harness` to static benchmarking.** It may later provide
  standard external benchmarks and model comparisons, but it does not own legislative
  tool-use trajectories or scientific admission.
- **KTD12. Do not build training qualification yet.** Corpus admission is computed and
  exposed so its semantics can be tested, but corpus materialization and SFT eligibility are
  separate downstream work after behavioral evaluation is reliable.

### High-Level Technical Design

The sketch is intentionally a boundary map rather than an implementation prescription.

```mermaid
flowchart LR
  subgraph Legacy["Frozen historical system"]
    LRUN["Raw U8B trajectories"]
    LART["Protocols, grants, manifests, reviews"]
  end

  subgraph Core["lab/eval_v2 — project-owned scientific core"]
    CONTRACT["Typed task and outcome contracts"]
    PAIR["Pairwise task + stable-identity coverage"]
    WITNESS["Canonical witness population"]
    TASKQA["Independent source-backed task audit"]
    FEAS["Feasibility and attainable-gate report"]
    SCORE["Deterministic scoring"]
    HISTORY["Data-only historical decoder"]
    SMOKE["Generated two-route smoke scope and cap"]
  end

  subgraph Inspect["Inspect-owned runtime"]
    TASK["Dataset + task"]
    LOOP["Multi-turn model/tool loop"]
    LOG["Evaluation log"]
    RESCORE["Offline rescoring"]
  end

  subgraph Providers["Conditional future smoke"]
    CLAUDE["Inspect Anthropic route"]
    TINKER["Thin Tinker ModelAPI"]
  end

  LRUN --> HISTORY --> SCORE
  CONTRACT --> PAIR --> TASKQA --> WITNESS --> SCORE --> FEAS
  FEAS -->|"eligible only"| TASK
  PAIR --> TASK --> LOOP --> LOG --> RESCORE --> SCORE
  FEAS --> SMOKE -->|"future explicit approval"| Providers
  Providers --> LOOP
  LART -. "preserved, never imported as runtime" .-> HISTORY
```

### Output Structure

The initial target is deliberately compact:

```text
lab/
  eval_v2/
    __init__.py
    contracts.py          # task, evidence-state, and three-outcome types
    pairwise.py           # one task family: instances, tools, gold, mapping, scoring
    feasibility.py        # canonical witnesses and attainable-gate report
    inspect_task.py       # Inspect dataset/task/solver/scorer composition
    claude_model.py       # thin bridge for the existing Max/Agent SDK route if required
    tinker_model.py       # thin Inspect ModelAPI adapter
    replay.py             # Inspect-log rescoring and data-only historical decoding
    specs/
      pairwise_operational_smoke_v1.json
tests/
  test_eval_v2/
    test_contracts.py
    test_pairwise_semantics.py
    test_feasibility.py
    test_inspect_task.py
    test_claude_model.py
    test_tinker_model.py
    test_replay.py
    fixtures/
docs/
  reviews/
    2026-07-23-clean-eval-v2-readiness.md
```

Files may be split only when a module becomes meaningfully multi-purpose. No `runtime/`,
`registry/`, `authority/`, `successors/`, or incident-version module tree is planned.

### Sequencing and Gates

1. **Freeze and characterize.** Establish the no-import boundary, preserve history, and
   capture current pairwise behavior before writing replacement semantics.
2. **Build the semantic core.** Define typed outcomes, evidence states, identity coverage,
   canonical witnesses, and the full-population feasibility gate.
3. **Build the provider-free Inspect slice.** Run fake models through real tools and scorers,
   audit the log, and prove offline rescoring.
4. **Compare historical evidence.** Decode preserved pairwise rows and explain agreements and
   prospective fixes without retroactive relabeling.
5. **Prepare provider readiness.** Prove Claude configuration and Tinker adapter contracts
   locally, generate a bounded two-route smoke handoff, and stop.
6. **Decide after evidence.** Only after a separately authorized smoke and independent review
   may the project plan task-family expansion or Round 6.

Each phase has a hard gate. Later phases cannot compensate for an earlier semantic failure.

### System-Wide Impact

- **Imports:** The new package is one-way isolated. Existing application and lab code may call
  the new local entrypoint only after cutover; `lab/eval_v2/` never imports active legacy
  qualification behavior.
- **Data lifecycle:** Historical evidence remains in place. New local trial logs use Inspect's
  standard log lifecycle. No migration rewrites prior records.
- **Grading:** Existing pure task/gold logic may be ported only after characterization.
  Legacy composite verdict fields are not copied into the new public contract.
- **Tools:** The pairwise Inspect task calls the existing legislative data/tool layer through
  narrow adapters. Tool outputs must carry stable IDs and explicit completeness/error state.
- **Provider boundary:** No provider is reachable during U1-U6. Claude and Tinker model
  interfaces are exercised with fakes. A real smoke is a separate, user-authorized rollout.
- **Testing:** The active readiness gate becomes a small semantic suite under
  `tests/test_eval_v2/`. The large legacy qualification suite remains available for history
  but does not become the authority for the new runtime.
- **Training:** No corpus writer consumes the new admission outcome in this plan. This prevents
  an unreviewed evaluation change from silently changing SFT data.
- **Reporting:** Readiness and future evaluation reports must name the three outcome rates and
  task strata. A single `correct` headline is forbidden.

### Risks and Mitigations

| Risk | Consequence | Mitigation |
|---|---|---|
| The rebuild copies legacy semantics accidentally | Old defects survive behind cleaner code | Port behavior only after characterization; write canonical and metamorphic cases first; prohibit imports from `lab/qualification/`. |
| Inspect logs omit a required provider field | Replay or accounting is incomplete | Perform a field-level trace audit with fakes before adoption; add one narrow extension only for a demonstrated gap. |
| A custom Tinker adapter becomes another framework | Maintenance sprawl returns | Limit it to Inspect `ModelAPI` translation, usage, stop reasons, and errors; no scheduling, retry, grading, or persistence logic. |
| Semantic witnesses become toy fixtures | The pre-spend gate gives false confidence | Generate witnesses for the complete candidate population and execute the production composition root; prohibit injected verdict fields. |
| The pairwise slice overfits the architecture | Later task families expose missing semantics | Treat the slice as a trial, not universal certification; require a separate expansion plan and per-family witness population. |
| Historical replay is mistaken for retroactive recertification | Old claims are silently changed | Report new analysis as prospective/diagnostic only; never modify historical artifacts or statuses. |
| Inspect dependency or API drift | Trial becomes unstable | Pin the selected release after the provider-free spike and keep project integration narrow enough to upgrade independently. |
| The old system remains tempting to extend | Two active architectures diverge | Add a visible frozen marker and active-import test; route new work to `lab/eval_v2/` after local cutover. |
| Authorization complexity regrows | Operational ceremony again blocks science | Scope the first authorization to two fixed samples and a worst-case cap; do not generalize until a real need appears. |
| The project keeps delaying experiments for cleanup | Rebuild becomes another week-long infrastructure project | Time-box to one task family and seven implementation units; stop at smoke readiness; legacy deletion and broad generalization are not prerequisites. |

### Planning-Owned Resolutions

- The first task family is `lift.pairwise2_118house`; this is not deferred to implementation.
- Inspect is the trial runtime; `lm-evaluation-harness` is not a competing implementation
  path in this plan.
- The default Tinker approach is a thin Inspect `ModelAPI` adapter over the existing sampling
  interface.
- The new package does not import the old active runtime.
- Paid execution is not part of the implementation run. The handoff stops before provider
  authorization.
- Corpus materialization and Round 6 remain blocked after code completion until the separate
  smoke and review gates pass.

---

## Implementation Units

### U1. Freeze the legacy runtime and establish the clean boundary

- **Goal:** Make the old system historical without risking evidence loss.
- **Requirements:** R1-R4, R27; KTD1, KTD3.
- **Dependencies:** None.
- **Files:** `lab/eval_v2/__init__.py`,
  `docs/reviews/2026-07-23-evaluation-runtime-freeze.md`, an import-boundary test under
  `tests/test_eval_v2/`, `lab/qualification/runs/u8b_gate2_active_primary_v1/protocol.json`,
  the primary run's pairwise raw rows, and
  `lab/qualification/runs/u8b_gate2_active_replacement_v1/raw/0000.json`.
- **Approach:** Create the new package and document that `lab/qualification/` accepts no new
  scientific execution paths. Inventory the exact 48 effective U8B pairwise rows, the
  replacement row, and the frozen source snapshot needed for independent recomputation; store
  only data references in the new fixture inventory. Add a structural test that parses imports
  in the new package and rejects any dependency on `lab.qualification`. Do not delete,
  relocate, or edit historical evidence. If the source snapshot is not independently portable,
  stop and report that data dependency rather than substituting a live database.
- **Test scenarios:**
  - The new package imports in a clean process without importing any
    `lab.qualification.*` module.
  - A deliberate forbidden import is detected by the boundary test.
  - The selected historical raw files are readable but remain byte-for-byte unchanged.
  - Local U1 checks resolve no credentials and make no network or provider calls.
- **Verification:** A boundary report lists the frozen legacy surface, all 48 effective
  pairwise identities and strata, preserved evidence roots, the independently readable source
  snapshot, and permitted data-only inputs to later replay.

### U2. Define typed scientific outcomes and evidence semantics

- **Goal:** Make invalid state collapse unrepresentable in the active contract.
- **Requirements:** R5-R10, R15; KTD5, KTD6.
- **Dependencies:** U1.
- **Files:** `lab/eval_v2/contracts.py`, `tests/test_eval_v2/test_contracts.py`.
- **Approach:** Define immutable task/outcome records and explicit evidence states. Keep the
  answer mapper, evidence qualifier, and admission policy as independently testable pure
  stages whose combined result retains every component. Encode strict boolean normalization
  and apparatus/malformed ownership.
- **Test scenarios:**
  - Covers AE4: correct answer plus incomplete evidence retains three distinct outcomes.
  - Covers AE5: JSON booleans and normalized textual booleans map correctly; all other values
    fail loudly.
  - Every evidence state has a distinct serialization and cannot be confused with an empty
    successful result.
  - Missing required outcome components reject report construction.
- **Verification:** No active result schema contains an ambiguous aggregate `correct` field,
  and the complete evidence-state truth table passes.

### U3. Port pairwise task semantics and build the production witness population

- **Goal:** Prove the pairwise task's intended semantics independently of any model.
- **Requirements:** R6-R16, R17, R29-R30; KTD4-KTD6.
- **Dependencies:** U2.
- **Files:** `lab/eval_v2/pairwise.py`, `lab/eval_v2/feasibility.py`,
  `tests/test_eval_v2/test_pairwise_semantics.py`,
  `tests/test_eval_v2/test_feasibility.py`, and task-specific fixtures.
- **Approach:** Port only the pairwise instance/gold behavior needed by the slice. Before
  constructing witnesses, independently recompute gold from the frozen source and audit every
  candidate for provenance, answerability, ambiguity, uniqueness, split/exposure, and tool
  reachability. Resolve member queries to stable IDs, validate required payload completeness,
  and produce canonical correct/refusal trajectories for every candidate. Run those witnesses
  through the same composition function later used by Inspect. Compute attainable maxima and
  slack for every declared gate.
- **Test scenarios:**
  - Covers AE1: alias and canonical name queries resolving to the same IDs score identically.
  - Covers AE2: complete empty, unavailable scope, truncation, omission, and tool error remain
    distinct.
  - Covers AE3 and AE9: an unattainable gate or one intended-positive witness failure returns
    `INELIGIBLE`.
  - Incomplete member payloads fail evidence qualification even when member identity resolves.
  - Covers AE10: no fixture or helper may provide a precomputed grading, grounding, or
    admission verdict to the composition root.
  - Covers AE11: mutating stored gold without changing its source makes independent
    recomputation fail even when witness and scorer share the mutated value.
  - Covers AE12: duplicates, absent source entities, exposure/split violations, and
    tool-unreachable answers each fail with distinct task-quality reasons.
  - The complete population count and expected-behavior strata match the frozen trial input.
- **Verification:** A deterministic, human-readable feasibility report shows every candidate,
  its independent task-quality checks, recomputed-gold comparison, witness trace, three
  outcomes, failure reason if any, attainable gate maxima, and final eligibility.

### U4. Implement the provider-free Inspect vertical slice

- **Goal:** Demonstrate that Inspect can execute the real task/tool/scorer composition without
  a custom runtime.
- **Requirements:** R17-R20, R22-R23, R31-R32; KTD2, KTD7, KTD8.
- **Dependencies:** U3 and an `ELIGIBLE` feasibility report.
- **Files:** `pyproject.toml`, `uv.lock`, `lab/eval_v2/inspect_task.py`,
  `tests/test_eval_v2/test_inspect_task.py`, and Inspect log fixtures generated by tests.
- **Approach:** Add Inspect as a pinned development/evaluation dependency. Construct the
  pairwise dataset with stable IDs, expose the real pairwise tools, use a bounded tool loop,
  and publish separate score components. Run deterministic fake-model trajectories through
  the actual Inspect task. Audit the resulting log against the required trace-field checklist
  before deciding whether any extension is necessary.
- **Test scenarios:**
  - A fake answerable trajectory performs multiple tool turns and produces the expected three
    outcomes.
  - A fake refusal trajectory preserves the negative-evidence state and refusal rationale.
  - Tool error, malformed call, turn limit, and model error produce visible owned outcomes.
  - Reordering the dataset does not change stable sample IDs or per-sample results.
  - The saved log contains messages, tool calls, observations, output, identity, stop reason,
    and usage without a parallel project journal.
  - Zero credential, network, provider, and Tinker control-plane sentinels remain at zero.
- **Verification:** The full pairwise witness population can execute through the Inspect task
  with fakes, and the trace audit finds either complete evidence or one explicitly justified
  narrow gap.

### U5. Prove offline rescoring and historical comparison

- **Goal:** Make preserved trajectories—not cached verdicts—the basis of analysis.
- **Requirements:** R2-R3, R18-R19; KTD6, KTD8.
- **Dependencies:** U4.
- **Files:** `lab/eval_v2/replay.py`, `tests/test_eval_v2/test_replay.py`, data-only fixtures
  selected from `lab/qualification/runs/u8b_gate2_active_primary_v1/raw/`, and the local
  readiness report.
- **Approach:** Rescore a saved Inspect log in a fresh process with model and tool calls
  disabled. Decode a representative set and then the complete available U8B pairwise stratum
  from the primary and replacement raw records. Compare the new typed outcomes with the raw
  trajectory and old derived fields, explicitly labeling prospective semantic corrections
  rather than rewriting history.
- **Test scenarios:**
  - Covers AE6: offline rescoring reproduces original sample and aggregate outcomes with zero
    generation or tool execution.
  - Covers AE8: historical rows decode without importing legacy executable modules.
  - A changed cached verdict cannot override the messages and tool observations in the trace.
  - Missing, duplicated, or mismatched stable sample IDs reject aggregate comparison.
  - Historical exact-string coverage differences are reported as intentional prospective
    differences, not silently normalized in the old artifact.
- **Verification:** The readiness report contains an outcome-level replay table, agreement and
  difference counts, and proof of zero external calls.

### U6. Validate the Claude and Tinker model boundaries locally

- **Goal:** Establish provider-route readiness without paying for another diagnostic attempt.
- **Requirements:** R21-R23, R25, R31; KTD9, KTD10.
- **Dependencies:** U4.
- **Files:** `lab/eval_v2/claude_model.py`, `lab/eval_v2/tinker_model.py`,
  `tests/test_eval_v2/test_claude_model.py`, `tests/test_eval_v2/test_tinker_model.py`, and
  provider-boundary fixtures.
- **Approach:** First prove locally whether Inspect's native Anthropic provider can preserve
  the repository's existing Claude Max/Agent SDK route; its API-key provider is explicitly not
  equivalent. If it cannot, implement the minimum `ModelAPI` translation for the Claude Agent
  SDK. Implement the corresponding minimum translation for Tinker using a fake sampling
  client. Characterize text, tool calls, multi-turn ordering, usage, stop reasons, model
  errors, and unsupported fields. Keep retry, persistence, scoring, and scheduling in Inspect.
- **Test scenarios:**
  - Fake Claude and fake Tinker receive equivalent Inspect message/tool semantics.
  - The Claude route cannot silently resolve `ANTHROPIC_API_KEY` or switch away from the
    existing Max/Agent SDK authentication and billing surface.
  - Tinker text and tool-call responses normalize into the same task-visible shape.
  - Usage and stop reasons survive round-trip translation.
  - Unsupported tool schema or response shape fails before any provider construction.
  - An adapter exception is surfaced once and is not retried by project code.
  - Importing and testing the adapters resolves no credentials and creates no external client.
  - Fake credentials and unknown provider metadata never enter task data, exception payloads,
    or Inspect logs.
- **Verification:** A provider-readiness matrix names the actual authentication/billing
  surface for each route, shows both routes passing the same local contract, and identifies
  any explicit route-specific limitation.

### U7. Produce the cutover report and bounded-smoke handoff

- **Goal:** End implementation with a clear go/no-go decision, not an automatic paid run.
- **Requirements:** R16, R23-R28, R31-R32; KTD3, KTD10-KTD12.
- **Dependencies:** U1-U6.
- **Files:** `docs/reviews/2026-07-23-clean-eval-v2-readiness.md`,
  `lab/eval_v2/specs/pairwise_operational_smoke_v1.json`, and the active-entrypoint
  documentation.
- **Approach:** Run the focused semantic and Inspect gates, summarize code size and active
  dependency boundaries, record the feasibility and replay results, and prepare the exact
  future smoke scope. Mark the legacy runtime historical for new work only if all local gates
  pass. Stop before creating an execution authorization or resolving credentials.
- **Test scenarios:**
  - A failing semantic, replay, trace-completeness, or adapter gate yields `NOT_READY` and no
    smoke handoff.
  - A fully passing local run yields `READY_FOR_AUTHORIZED_SMOKE`, never `CERTIFIED`.
  - The handoff runs the same frozen answerable instance exactly once on Claude and once on
    Tinker, with explicit transmission categories, expiry, worst-case cap, and
    no-retry/no-training limits.
  - Covers AE13: operational completion accepts any validly preserved and scored model
    outcome; correctness and exact tool-call count are not apparatus predicates.
  - The active package remains free of legacy imports and bespoke runtime/state-machine code.
  - Round 6, reserve, U8C, training, and full-matrix entrypoints remain blocked.
- **Verification:** The user receives one concise report stating what was proven, what was not
  proven, the exact cost-bounded next action, and the conditions for reverting or extending
  the trial.

---

## Verification Contract

| Gate | Applies to | Observable evidence |
|---|---|---|
| Clean-boundary gate | U1-U7 | `lab/eval_v2/` has no import edge into `lab/qualification/`; preserved historical artifacts remain unchanged. |
| Outcome-contract gate | U2-U7 | All three outcome components and every evidence state serialize distinctly; strict seam mapping and malformed ownership pass. |
| Independent task-quality gate | U3-U7 | Every candidate passes source-backed gold recomputation, provenance, answerability, ambiguity, uniqueness, split/exposure, and tool-reachability checks. |
| Full-population semantic gate | U3-U7 | Every pairwise candidate has a canonical production-path witness; intended-positive failures are zero; declared gates are attainable with reported slack. |
| Metamorphic/negative-evidence gate | U3-U7 | Stable-ID aliases are invariant; empty, unavailable, omitted, truncated, and error states follow the complete truth table. |
| Inspect execution gate | U4-U7 | Fake-model runs execute real tools/scorers, preserve stable IDs, and produce complete Inspect traces with zero external activity. |
| Offline replay gate | U5-U7 | A fresh-process rescore reproduces sample and aggregate outcomes without model or tool calls. |
| Historical comparison gate | U5-U7 | Preserved U8B pairwise rows decode without legacy runtime imports; agreements and prospective differences are explicit. |
| Provider-contract gate | U6-U7 | Fake Claude and Tinker routes pass message, tool, usage, stop, and error cases without credential resolution or network access. |
| Credential and transmission gate | U4, U6-U7 | Task data and logs contain no credentials or unknown provider metadata; the future smoke names the only permitted transmission categories. |
| Model/apparatus ownership gate | U4, U7 | Wrong answers, refusals, zero/multiple tool calls, and turn exhaustion remain scored model outcomes; only route/adapter/log/scorer failures are apparatus failures. |
| Scope and complexity gate | U7 | The active package contains no proposal/grant successor graph, hash-chain journal, repository attestation, custom scheduler, custom retry state machine, or training-corpus writer. |
| Zero-spend gate | U1-U7 | Provider calls, Tinker control-plane calls, credential resolutions, training calls, and billable usage are all zero. |
| Independent plan/reliability review | Before smoke authorization | Review finds no invalidating semantic, replay, or provider-boundary flaw; weakening findings are either fixed or explicitly accepted for a non-certifying smoke. |

The focused `tests/test_eval_v2/` suite and its full-population witness report are authoritative
for readiness. Legacy qualification-suite failures do not silently become new provider
authority, but any failure traced to shared task, data, tool, or grading code blocks readiness
until resolved.

---

## Definition of Done

- R1-R32 are implemented or, where explicitly conditional on later authorization, enforced as
  a stop boundary.
- The production active path is confined to `lab/eval_v2/`, remains small enough for direct
  review, and imports no executable legacy qualification module.
- Historical U8B evidence and all prior protocols, grants, journals, closures, manifests, and
  reports remain unchanged and readable.
- `lift.pairwise2_118house` has a complete canonical witness population executed through the
  same composition root used by Inspect.
- Every pairwise gold is independently recomputed from the frozen source without consuming
  the stored gold or task scorer; the full population passes provenance, answerability,
  ambiguity, uniqueness, split/exposure, and tool-reachability checks.
- The feasibility report shows zero intended-positive witness failures and proves every
  declared trial gate attainable before provider eligibility.
- Stable member identity, not exact name spelling, determines pairwise coverage; required
  payload completeness is still enforced.
- `answer_verdict`, `evidence_qualification`, and `corpus_admission` are separately stored,
  scored, aggregated, and reported.
- Negative evidence distinguishes complete emptiness from unavailable, unqueried, truncated,
  and error states.
- Strict boolean mapping eliminates silent model/evaluator seam coercion.
- The real Inspect task completes with fake Claude and Tinker models, real tools, bounded
  multi-turn behavior, stable sample IDs, and complete evaluation logs.
- Offline rescoring reproduces the Inspect results in a fresh process with zero model and tool
  calls.
- Preserved U8B pairwise trajectories can be decoded and compared without importing the old
  runtime or retroactively changing their status.
- The Claude and Tinker integrations contain only the Inspect `ModelAPI` translation surface;
  Inspect owns execution, limits, logging, error handling, and scoring, and Claude remains on
  the existing Max/Agent SDK route unless the user later authorizes a different one.
- Credentials and unknown provider metadata cannot enter task data, logs, reports, smoke
  specifications, or serialized exceptions.
- The active system contains no whole-checkout hashes, dependency-file inventories,
  hash-chain journals, successor authorities, or duplicated runtime state machine.
- All implementation and verification activity records zero credentials, provider calls,
  Tinker control-plane calls, training calls, and billable spend.
- A local review report says either `NOT_READY` with concrete failed gates or
  `READY_FOR_AUTHORIZED_SMOKE`; it cannot claim certification.
- The future smoke's operational predicate does not require answer correctness or an exact
  number of tool calls; any preserved and scored model outcome completes the route.
- If ready, a two-route smoke handoff runs the same answerable instance once on each provider,
  but no authorization or provider call has been created or executed.
- Reserve execution, U8C, Round 6, training, corpus materialization, and a full paid matrix
  remain blocked pending the separately authorized smoke, independent review, and a new
  expansion plan.

---

## Appendix: Keep, Rewrite, Archive

| Category | Treatment | Examples |
|---|---|---|
| Historical scientific evidence | Keep unchanged | Raw trajectories, frozen prompts/gold, source snapshots, manifests, run reports, exposure/split records |
| Pure domain logic | Characterize, then selectively port | Pairwise gold behavior, answer parsing, stable entity identity, deterministic grading |
| Scientific analysis | Rewrite around typed outcomes | Answer/evidence/admission rates, feasibility maxima, fixed-denominator reporting |
| Generic evaluation runtime | Adopt from Inspect | Task execution, multi-turn tools, limits, logs, errors, offline rescoring |
| Provider integration | Thin adapter only | Existing Claude Max/Agent SDK and Tinker sampling routes translated to Inspect `ModelAPI`; use a native route only when it is actually equivalent |
| Legacy compatibility | Data-only reader | Historical JSON/JSONL decoding and comparison |
| Qualification control plane | Freeze and later archive | Proposals, grants, successors, registries, readiness graphs, incident-specific runners |
| Attestation machinery | Do not reproduce | Whole-checkout hashes, dependency inventories, hash-chain journals, per-file authority |
| Training qualification | Defer | Corpus construction, SFT admission, interleaved training, Round 6 matrix |
| Static standard benchmarks | Optional later sidecar | `lm-evaluation-harness` tasks that do not require the legislative tool loop |
