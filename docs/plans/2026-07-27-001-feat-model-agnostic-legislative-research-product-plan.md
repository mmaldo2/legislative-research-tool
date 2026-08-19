---
title: Model-Agnostic Legislative Research Product - Plan
type: feat
date: 2026-07-27
topic: model-agnostic-legislative-research-product
artifact_contract: ce-unified-plan/v1
artifact_readiness: requirements-only
product_contract_source: ce-brainstorm
execution: code
---

# Model-Agnostic Legislative Research Product - Plan

## Goal Capsule

- **Objective:** Define a managed legislative-research product that improves the usefulness of an organization's approved language model while producing trustworthy, auditable research and defensible evaluation results.
- **Product authority:** The confirmed product direction in this contract supersedes the model- and route-specific assumptions in the July 23 evaluation-core plan; earlier artifacts remain historical evidence rather than current product authority.
- **Open blockers:** None block planning. Pilot task selection, initial provider coverage, and numerical release thresholds remain planning inputs that must be resolved before implementation claims readiness.

---

## Product Contract

### Summary

Build a managed browser workspace where policy organizations connect an approved model and conduct evidence-backed legislative research through domain-specific workflows.
A shared model-agnostic runtime serves customer work, while an Inspect-based evaluation plane validates the same runtime and gates releases.

### Problem Frame

The project accumulated paid model runs, a large verification layer, and a partial Inspect migration before the product objective was stable.
Those efforts mixed several distinct questions: whether a model could complete a task, whether a harness improved it, whether an open model could learn from trajectories, and whether the resulting evidence was valid.
Historical routes were not consistently comparable, failures were sometimes obscured by adapters or reported as successful processes, and some evaluations reused task or data assumptions that weakened causal claims.

The product opportunity is broader than repairing those routes.
A policy organization should be able to use its approved model inside a trustworthy legislative-research environment without adopting a specific model vendor.
The evaluation system must demonstrate what that environment adds, detect regressions before customers see them, and produce evidence strong enough for an external capstone.

### Key Decisions

| Decision | Provenance and rationale | Governs |
|---|---|---|
| Start a successor product strategy rather than revise the July 23 plan. | (session-settled: user-directed — chosen over revising the existing plan: the model, comparator, serving, and product assumptions changed.) | R1-R23 |
| Make harness lift the immediate objective and post-training a downstream consumer. | (session-settled: user-directed — chosen over a training-first program: the environment must become valid before it becomes a training substrate.) | R7-R18, R22 |
| Use full-system lift as the product claim and component attribution as its explanation. | (session-settled: user-directed — chosen over selecting only one level: the product needs both demonstrated value and causal understanding.) | R13-R18 |
| Optimize the trust-cost-latency frontier above a trustworthy-completion floor. | (session-settled: user-directed — chosen over raw accuracy alone: operability and economics are part of the customer outcome.) | R5, R6, R15-R18 |
| Operate a living evaluation lab and periodically freeze benchmark releases. | (session-settled: user-directed — chosen over a permanently static suite: rapid iteration and defensible reporting need separate lanes.) | R12-R18 |
| Develop internally first while designing an externally defensible capstone from the start. | (session-settled: user-directed — chosen over internal-only or publication-first delivery: usefulness should precede external claims without compromising them.) | R16-R18, R23 |
| Structure tasks as control, harness-sensitive, and frontier difficulty bands. | (session-settled: user-directed — chosen over one undifferentiated pool: the bands answer different experimental questions.) | R12, R16, R17 |
| Cover frontier, fast or inexpensive, and open-weight model tiers. | (session-settled: user-directed — chosen over anchoring the program to Claude: model-family coverage is part of the claim.) | R7, R11, R16, R17 |
| Separate portable benchmark mode from model-optimized product mode. | (session-settled: user-directed — chosen over pooling all results: optimization is allowed without sacrificing comparability.) | R8-R10, R16 |
| Treat the customer-facing runtime as the product and Inspect as its evaluation plane. | (session-settled: user-approved — chosen over treating the benchmark as the product: customers buy completed research work, while evaluation protects its quality.) | R1-R6, R13-R18 |
| Launch as a managed browser workspace with customer-configured model access. | (session-settled: user-directed — chosen over self-hosted or API-first launch: the first pilot should minimize adoption and integration friction.) | R1-R4, R19-R21, R23 |

### Product System

```mermaid
flowchart TB
  Researcher["Policy researcher"] --> Workspace["Managed research workspace"]
  Admin["Organization administrator"] --> Workspace
  Workspace --> Runtime["Shared legislative-research runtime"]
  Runtime --> Model["Approved model endpoint"]
  Runtime --> Sources["Legislative data and research tools"]
  Runtime --> Result["Sourced artifact and audit trail"]
  Runtime --> Trace["Structured execution record"]
  Trace --> Eval["Inspect evaluation plane"]
  Eval --> Gate["Certified configuration and release gate"]
  Gate --> Runtime
```

The browser workspace is the initial customer surface.
The shared runtime is the behavioral authority for both serving and evaluation.
Inspect exercises that runtime under controlled conditions and cannot substitute a separate evaluator-only implementation.

### Actors

- A1. **Policy researcher:** Conducts investigations, reviews evidence, and produces policy-research deliverables without operating model infrastructure.
- A2. **Research reviewer or lead:** Reviews conclusions, provenance, and unresolved uncertainty before work is relied upon or shared.
- A3. **Organization administrator:** Configures approved model access, user permissions, budget policy, retention policy, and organization-level research settings.
- A4. **Product and evaluation engineer:** Develops the runtime, maintains the task suite, investigates failures, and promotes validated releases.
- A5. **Approved model endpoint:** Supplies model inference under a declared provider, model, capability, and configuration identity.
- A6. **Legislative source system:** Supplies primary records, structured legislative data, and other authorized research material.
- A7. **Inspect evaluation plane:** Runs controlled tasks against the serving runtime, preserves evaluation evidence, and reports release-gate outcomes.

### Requirements

**Customer research workspace**

- R1. The product must provide a managed browser workspace in which A1 can initiate, resume, inspect, and organize legislative-research work without using a CLI.
- R2. A3 must be able to configure an approved model endpoint and organization policies without altering the research workflow or evaluation definitions.
- R3. The workspace must organize work around legislative-research projects, source material, evidence, conclusions, review state, and exportable deliverables rather than expose a generic agent chat alone.
- R4. A1 and A2 must be able to inspect the sources, intermediate evidence, material uncertainty, and execution identity behind a result before accepting it.
- R5. Every material factual claim in a completed research artifact must be traceable to supporting evidence or marked as unsupported, uncertain, or not established.
- R6. The runtime must distinguish a trustworthy completion from an incorrect answer, an evidence failure, a model refusal, and an apparatus failure.

**Model portability and execution**

- R7. The runtime must define a provider-neutral task, tool, evidence, budget, telemetry, and result contract that can be implemented across frontier, fast or inexpensive, and open-weight model tiers.
- R8. Portable benchmark mode must hold the behavioral contract and permitted compatibility policy constant across compared model configurations.
- R9. Model-optimized product mode may use declared model-specific instructions, tools, or orchestration, but its results must be labeled and reported separately from portable benchmark results.
- R10. No aggregate, leaderboard, or product claim may pool results across R8 and R9 or across materially different task samples without an explicit stratified analysis.
- R11. Each model integration must declare its capabilities and pass a preflight check; unsupported tools, unavailable endpoints, invalid credentials, and incompatible response behavior must fail visibly before scored work proceeds where detectable.

**Evaluation validity and release control**

- R12. The living task suite must classify tasks as control, harness-sensitive, or frontier and maintain development tasks separately from frozen release tasks.
- R13. Inspect must evaluate the same runtime contract used for customer serving and preserve the configuration, task, outputs, evidence, scores, costs, timing, and failure classifications needed to reproduce a run.
- R14. Evaluation must use independently defined references or validation procedures that do not merely restate the same retrieval path, database assumption, or model-produced answer being evaluated.
- R15. The primary product metric must evaluate trustworthy task utility subject to a non-negotiable completion-quality floor, with cost, latency, and reliability reported alongside quality.
- R16. A model-agnostic lift claim requires preregistered evidence of improvement over an appropriate minimal or unscaffolded baseline within every represented model tier; aggregate improvement alone is insufficient.
- R17. Component-attribution experiments must isolate major harness contributions through controlled ablations without substituting for the full-system comparison in R16.
- R18. Apparatus failures must be excluded from task-performance denominators, retain their underlying cause, and make the affected evaluation run visibly non-successful rather than silently producing a successful process status.

**Product operations and learning**

- R19. Customer-facing releases must be promoted only after their exact runtime and model-configuration class passes the applicable regression and quality gates.
- R20. The managed workspace must enforce tenant isolation, role-appropriate access, protected model credentials, and declared retention and trace-use policies.
- R21. The initial CLI must support engineering, evaluation, batch, and advanced-user workflows but must not become a prerequisite for normal customer use.
- R22. Serving traces must be captured in a form that can support error analysis and later training-data curation, while customer policy, consent, provenance, and evaluation validity govern any reuse.
- R23. Historical paid runs and trajectories must be preserved with their original provenance and audited against the current admissibility contract before they inform baselines, comparisons, demonstrations, or training.

### Key Flows

- F1. Organization and model onboarding
  - **Trigger:** A3 begins a pilot or changes the organization's approved model configuration.
  - **Actors:** A3, A4, A5, A7
  - **Steps:** The organization supplies model access and policies; the integration declares capabilities; preflight and applicable evaluations run; the configuration is either certified for a stated mode and scope or rejected with a visible reason.
  - **Outcome:** A1 sees only configurations whose identity, capabilities, policy, and certification state are known.
  - **Covers:** R2, R7-R11, R13, R19, R20

- F2. Evidence-backed legislative research
  - **Trigger:** A1 starts or resumes a legislative-research project.
  - **Actors:** A1, A2, A5, A6
  - **Steps:** A1 defines the research objective; the runtime uses authorized tools and sources; the workspace preserves evidence and uncertainty; A1 or A2 reviews the result and exports or revises the deliverable.
  - **Outcome:** The organization receives a usable artifact whose claims and execution identity remain inspectable.
  - **Covers:** R1-R7, R20

- F3. Runtime or model release
  - **Trigger:** A4 changes the runtime, tools, prompts, task definitions, or supported model configuration.
  - **Actors:** A4, A5, A7
  - **Steps:** Development tasks provide rapid feedback; the applicable frozen suite runs against the serving runtime; quality, cost, latency, reliability, and failure evidence are reviewed; the candidate is promoted or blocked.
  - **Outcome:** Customer-visible behavior changes only through a reproducible release decision.
  - **Covers:** R12-R19

- F4. Failure becomes evaluation coverage
  - **Trigger:** Customer use or evaluation exposes an incorrect result, evidence gap, incompatibility, or apparatus failure.
  - **Actors:** A1, A2, A4, A7
  - **Steps:** The failure and cause are preserved; A4 determines whether it reveals a product, data, model, or evaluation defect; an eligible case is converted into a development task; a later frozen release may incorporate a non-leaking variant.
  - **Outcome:** Product failures improve the evaluation system without silently contaminating held-out evidence.
  - **Covers:** R6, R12-R14, R18, R22

- F5. Historical artifact salvage
  - **Trigger:** A4 proposes using a prior paid run, trajectory, or derived result.
  - **Actors:** A4, A7
  - **Steps:** The artifact retains its original identity; its task comparability, runtime provenance, evidence completeness, failure status, and leakage risk are audited; it is admitted only for the purposes the audit supports.
  - **Outcome:** Prior spending can yield evidence or learning without anchoring the new system to invalid comparisons.
  - **Covers:** R10, R14-R18, R23

### Acceptance Examples

- AE1. **Covers R1-R6.** Given a policy researcher asks for a comparison of two legislators' voting behavior, when the runtime completes the work, then the workspace presents the conclusion, supporting votes and sources, material limitations, configuration identity, and an exportable artifact for review.
- AE2. **Covers R7-R11.** Given an open-weight endpoint lacks a required tool-calling capability, when an administrator attempts to certify it, then preflight rejects or constrains the configuration before scored tasks run and identifies the unsupported capability.
- AE3. **Covers R8-R10.** Given the same model has a portable configuration and a model-optimized configuration, when results are reported, then each mode is labeled and analyzed separately even if both use the same tasks.
- AE4. **Covers R6, R13, R18.** Given a provider connection fails during a smoke run, when the run ends, then the sample is classified as an apparatus failure, the underlying connection cause remains available, and the run does not report a successful process outcome.
- AE5. **Covers R12, R16, R17.** Given the harness improves the aggregate score but does not improve the open-weight tier over its preregistered baseline, when a release report is written, then it cannot claim model-agnostic lift.
- AE6. **Covers R12-R19.** Given a frozen benchmark release has begun, when development tasks or scoring logic subsequently change, then the frozen release remains reproducible and the changes apply only to a new version.
- AE7. **Covers R22, R23.** Given a historical Claude trajectory contains a plausible answer but lacks sufficient provenance for comparison, when it is audited, then it may be retained for qualitative error analysis but not admitted as baseline evidence or training data without separate qualification.
- AE8. **Covers R19-R21.** Given a Cato pilot administrator has connected an approved model configuration, when a researcher begins work, then the researcher can complete the supported workflow in the browser without installing the CLI or handling provider credentials.

### Success Criteria

- A first external pilot can configure an approved model and complete representative supported research workflows through the managed workspace without CLI dependency.
- At least one preregistered frozen release evaluates representative frontier, fast or inexpensive, and open-weight configurations against tier-appropriate baselines.
- Every published lift claim meets R16 and reports quality, cost, latency, reliability, sample composition, and uncertainty.
- Re-running a frozen release from its preserved inputs and configuration yields materially equivalent task and failure classifications.
- Provider, adapter, source, and scoring failures remain distinguishable from model task performance throughout customer telemetry and evaluation artifacts.
- A reviewer can trace each accepted material claim in a representative output to evidence without reconstructing the agent's hidden reasoning.

### Scope Boundaries

**Deferred for later**

- Customer-hosted, VPC, and offline deployment options.
- A public SDK or integration API offered as a separate platform product.
- Native desktop and mobile applications.
- Open-model post-training, online reinforcement learning, and production-driven model deployment.
- Additional jurisdictions, research domains, and task families beyond the initial representative ladder.
- Automated promotion based on production traces without human evaluation governance.

**Outside this product's identity**

- A provider-specific agent whose value depends on Claude, GPT, Qwen, or another single model family.
- A generic-purpose personal agent or unrestricted computer-use shell.
- A leaderboard that ranks models without delivering a customer research workflow.
- A public-affairs CRM, lobbying campaign manager, or stakeholder-engagement suite.
- A promise that different models receive byte-identical prompts or orchestration despite material capability differences.

### Dependencies and Assumptions

- The legislative source substrate exposes enough authoritative and stable evidence to support independent validation for the initial task ladder.
- Pilot organizations can provide secure programmatic access to at least one approved model endpoint.
- Representative model tiers can be exercised under comparable budgets and sampling rules even when provider mechanics differ.
- Frozen evaluations can isolate held-out tasks and validation assets from routine product development.
- Numeric quality floors and release thresholds will be preregistered after baseline measurement and before confirmatory paid runs.
- Customer trace use will be governed separately for service operation, evaluation improvement, and future training eligibility.

<!-- ce-section: work-relationships -->
### How This Work Fits Together

This plan owns the product requirements for the first managed serving experience and the evaluation system that protects it.
The following areas are contextual candidates for later planning, not a committed roadmap:

- **Implementation planning**
  - Depends on this contract to divide the serving runtime, workspace, provider compatibility, evaluation, and migration work into buildable units.
- **Initial pilot and security design**
  - Shares the managed workspace and organization-administration requirements.
  - Still needs to decide the first provider connectivity patterns, tenant controls, and operational support boundary.
- **Benchmark release design**
  - Depends on the evaluation-validity requirements and task ladder.
  - Can proceed partly independently of workspace interaction design.
- **Historical artifact audit**
  - Can proceed independently of new customer-interface work.
  - Enables evidence salvage but cannot redefine the current admissibility contract.
- **Training flywheel**
  - Depends on valid traces, customer governance, stable task measurement, and evidence that cheaper open configurations have plateaued under the serving harness.

### Outstanding Questions

**Resolve Before Planning**

- None.

**Deferred to Planning**

- Which policy organization and research workflows define the first pilot slice?
- Which approved-model connectivity patterns receive first-class support in the first managed release?
- What baseline measurements set the numerical trustworthy-completion, reliability, cost, and latency gates?
- Which existing workspace capabilities can serve as the first-party client without importing unrelated legacy scope?
- What audit categories determine the permitted uses of each historical run family?

### Sources and Research

- `.tmp/ce-handoff/legislative-research-tool-d5c516f/eval-v2-two-route-smoke-failure.md` — observed live-route failures and misleading successful process status.
- `docs/plans/2026-07-23-001-refactor-clean-evaluation-core-inspect-trial-plan.md` — prior Inspect pivot and artifact contract to preserve or supersede deliberately.
- `docs/reviews/2026-07-23-u8b-gate2-zero-spend-analysis.md` — historical trajectory coverage and comparability limitations.
- `docs/condorcet/statehouse-intel-roadmap.md` — benchmark, outcome data, and relationship intelligence as the durable moat; model training remains conditional.
- `docs/condorcet/condorcet-brief.md` — outcome-coupled, traceable policy-intelligence direction.
- `lab/eval_v2/` — current Inspect task, scorer, replay, provider, and agent-bridge experiment.
- `lab/templates.py` and `lab/experiments/lift_instances.py` — current legislative task and harness-lift substrate.
- [Inspect model support](https://inspect.aisi.org.uk/models.html), [custom model APIs](https://inspect.aisi.org.uk/extensions-model-api.html), [evaluation logs](https://inspect.aisi.org.uk/eval-logs.html), and [scoring](https://inspect.aisi.org.uk/scoring.html) — evaluation framework capabilities and extension boundaries.
- [Hermes Agent providers](https://hermes-agent.nousresearch.com/docs/integrations/providers), [desktop](https://hermes-agent.nousresearch.com/docs/user-guide/desktop), and [API server](https://hermes-agent.nousresearch.com/docs/user-guide/features/api-server/) — model-pluggable runtime with multiple delivery surfaces.
- [Cursor CLI](https://cursor.com/en-US/cli), [enterprise product](https://www.cursor.com/enterprise), and [Composer 2 technical report](https://cursor.com/resources/Composer2.pdf) — vertically integrated product, extended agent surfaces, and a later harness-to-training loop.
- [Lexis+ with Protege](https://www.lexisnexis.com/en-us/products/lexis-plus-protege/legal-research.page) and [Quorum](https://www.quorum.us/solutions/) — domain workspaces organized around trusted sources, verification, and policy workflows.
