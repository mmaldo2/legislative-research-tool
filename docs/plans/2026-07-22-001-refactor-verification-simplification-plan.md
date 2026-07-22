---
title: Verification Simplification - Plan
type: refactor
date: 2026-07-22
deepened: 2026-07-22
artifact_contract: ce-unified-plan/v1
artifact_readiness: implementation-ready
product_contract_source: ce-plan-bootstrap
execution: code
---

# Verification Simplification - Plan

## Goal Capsule

- **Objective:** Replace deployment-attestation machinery with the smallest verification system that protects scientific validity, raw evidence, spending limits, and reproducibility without making ordinary infrastructure failures invalidate an evaluation.
- **Authority hierarchy:** Frozen scientific protocol and user spending authorization outrank operational logs, repository cleanliness, and implementation convenience.
- **Execution profile:** Characterization-first refactor with zero provider calls, zero training calls, and no mutation of historical V1-V6 evidence.
- **Stop conditions:** Stop if simplification would change a frozen task, candidate schedule, model configuration, grader, statistical predicate, exposure rule, or already-recorded raw output without an explicit new scientific protocol.
- **Tail ownership:** The implementer owns compatibility, focused tests, migration documentation, and proof that the simplified path can recover from pre-dispatch and post-output apparatus failures. Legacy dead-code removal is a post-run cleanup milestone and must not block return to experimentation.

---

## Product Contract

### Summary

The current verification stack should be reduced to a scientific-evaluation kernel. Repository and environment attestation should become one bounded check per distinct risk, operational attempts should become resumable, and raw outputs should remain the durable source for replay and grading. Historical records stay readable, but new work stops extending the proposal/grant/successor chain. The cleanup reaches run-readiness before optional legacy deletion begins.

### Problem Frame

The system was intended to prevent training/evaluation leakage, broken tasks, grader exploitation, asymmetric grading, incorrect statistics, and loss or alteration of raw outputs. It instead accumulated controls that repeatedly authenticate the same checkout and treat recoverable execution problems as irreversible scientific failures.

The active V6 proposal contains 337 individual repository-file pins while also binding a Git commit, Git tree, and aggregate dependency digest. Runtime environment checks additionally inventory 2,803 installed files across the provider packages recorded in the proposal. The provider guard rechecks committed proposal bytes, ancestry, Git objects, worktree bytes, installed distributions, schedule identities, tracked cleanliness, and untracked runtime code before provider construction.

This redundancy has not protected the evaluation from its dominant failure mode. V5 durably saved 80 episode outputs and receipts, then declared all of them non-certifying after an apparatus/replay incident at position 80 because the journal was one-shot and any apparatus failure terminated the entire run. The cleanup must therefore remove both the listed attestation mechanisms and the fatal one-shot/no-resume policies that make successful observations disposable.

### Requirements

**Scientific identity**

- R1. Freeze one semantic scientific protocol containing the evaluated instances, prompts and gold, candidate schedule, model and adapter identities, provider parameters, tool surface, grader behavior, contamination rules, statistical unit, analysis predicates, exclusions, stopping rules, a 72-hour maximum elapsed window measured from first provider dispatch, and claim limits.
- R2. Create a new scientific protocol identity only when a field in R1 materially changes; infrastructure repairs and pre-provider startup failures must not create proposal successors.
- R3. Replace the 337-file runtime dependency population with one Git revision identity and a bounded set of scientific artifact identities.
- R4. Replace full installed-package file inventories with bounded required package versions and the interpreter version. Record the lockfile for reproduction without making unrelated lockfile drift an independent blocker. When execution depends on a container, require its local Docker image ID or registry digest; omit container identity otherwise.
- R5. Compare structured scientific artifacts by validated canonical meaning rather than checkout-specific newline representation.

**Authorization and execution lifecycle**

- R6. Represent user authorization as an immutable scoped record over run identity, provider/model routes, transmission categories, spend cap, and expiry rather than a one-command token. Represent revocation separately so the authorization record itself never mutates. State explicitly whether a cap governs new-run spend or includes separately reported historical liability.
- R7. Consume authorization by durably reserving spend immediately before a provider dispatch, not at command invocation or local preflight.
- R8. Permit repeated local preflight attempts under the same authorization while zero provider dispatches have occurred and the authorized scope remains unchanged.
- R9. Make execution resumable from durable per-position state within the 72-hour window measured from first provider dispatch. Before any network send, atomically persist the position's reservation, unique call identity, and `dispatch_intent`; after that boundary, absence of a durable raw output is an unknown intention-to-treat outcome unless provider-side status can establish that no send occurred. Use an OS-released cross-process run lock so process death cannot leave a stale authority-bearing lock that bricks recovery.
- R10. Classify failures by scientific consequence: pre-dispatch infrastructure failures retry safely; uncertain dispatches become visible intention-to-treat outcomes; post-output apparatus failures reuse the preserved output after repair; semantic changes require a new scientific protocol.
- R11. Pause rather than invalidate the run when an apparatus failure does not alter the frozen scientific protocol or select observations based on outcome.

**Evidence and analysis**

- R12. Preserve each allowlisted provider-evidence record atomically and without overwrite before derived grading or admission is recorded. Build the durable record from an explicit allowlist of model messages, tool calls and observations, model/adapter metadata, usage/receipt fields, stop reason, and timestamps; never serialize an arbitrary SDK object and then recursively secret-scan it.
- R13. Derive answers, outcomes, grades, grounding, and analysis from preserved raw responses; stored verdicts are caches that replay must verify, not primary evidence.
- R14. Replace the hash-chained operational journal with a simple durable event/state record whose purpose is recovery and accounting, then bind the finalized run with one archive or manifest digest.
- R15. Retain the existing protections for leakage, task answerability, grader seams, grading symmetry, intention-to-treat accounting, paired statistical units, multiplicity, missingness, and prohibited generalizations.
- R16. Keep provider-call, transmission-scope, and spend accounting fail-closed even as repository and journal attestation are simplified; live price changes matter only when the next conservative reservation no longer fits the authorized remaining cap.

**Migration and compatibility**

- R17. Preserve V1-V6 proposals, grants, journals, closures, raw captures, and their readers as historical evidence; do not rewrite or silently reinterpret them.
- R18. Establish one non-successor active evaluation path and stop adding V7/V8-style modules for ordinary execution failures. Reach a locally proven run-readiness checkpoint before deleting legacy construction code.
- R19. Perform the cleanup with local fixtures only; it must not contact Anthropic, Tinker, or any other provider and must not authorize training or evaluation spend.

### Removal and Replacement Matrix

| Current mechanism | Decision | Why it should be removed | Small replacement |
|---|---|---|---|
| Per-file hashes for all 337 repository sources | Remove | Git already provides commit identity, while the proposal also carries an aggregate dependency digest. Rehashing every source repeats the same state claim and makes unrelated files part of execution authority. | Record the implementation commit and individually identify only the frozen protocol, schedule, prompts/gold, grader, analyzer, and required data snapshots. Use one semantic dirty-path check over an explicit short list of active runtime paths. |
| Raw-byte source comparisons | Remove for source and structured scientific records | CRLF/LF checkout conversion has already moved hashes with zero content change. Byte equality is the wrong identity for text whose semantics are unchanged. | Validate and canonicalize structured artifacts; rely on Git revision identity for source. Continue exact-byte preservation only for raw provider evidence and opaque binary artifacts. |
| Hash-chained operational journals | Remove the chain and the journal as an authority source | A local chain is not an independent provenance guarantee because a writer capable of rewriting the journal can recompute the chain. Chain validation also turns a torn tail or formatting difference into a global failure. | Use atomic per-position state, atomic raw files, a run lock, and one final manifest/archive digest. A plain diagnostic log may remain, but it is not evidence or recovery state. |
| New proposal versions for pre-provider failures | Remove | Startup and environment failures reveal apparatus defects, not a change in the scientific question or user authorization. Proposal successors obscure which changes are scientifically material. | Record attempts under the same protocol and authorization. Revise only when the scientific protocol, authorized transmission scope, provider/model route, or cap changes. |
| One command invocation consumes authority | Remove | A denied preflight or local crash spends no money, transmits no data, and should not exhaust permission. Invocation-based authority encourages fragile ceremony rather than enforcing the actual boundary. | Atomically persist reservation plus `dispatch_intent` immediately before each provider send and decrement the authorized cap durably. Keep authorization valid until completion, expiry, separate revocation, or scope change. |
| Full installed-package file inventories | Remove | Hashing thousands of package files is sensitive to installer layout and metadata and does not establish remote provider provenance. | Gate on Python and a bounded list of required package versions. Record `uv.lock` for reproduction. For container-dependent execution, gate on a local Docker image ID or registry digest, whichever actually exists. |
| Duplicate repository-state layers | Collapse | Commit ancestry, tree identity, per-file Git-object hashes, worktree byte hashes, tracked cleanliness, index population, and untracked scans all answer overlapping questions. | One provider-boundary verifier checks the frozen protocol identity, implementation revision, a semantic dirty check over explicit active runtime paths, environment compatibility, run lock, and remaining authorization. Other recorded metadata is diagnostic and cannot independently block dispatch. |
| One-shot non-resumable journals | Remove | They convert process restart, provider outage, or local apparatus repair into a new experiment even when frozen scientific inputs have not changed. | Resume by schedule position from durable dispatch/output state with explicit unknown-dispatch handling. |
| Any apparatus incident aborts the full claim | Remove | Apparatus failure is not evidence about model quality and should not discard completed paired observations unless it introduces selection or semantic drift. | Pause, classify, repair, replay preserved outputs, and resume. Invalidate only the affected observation or protocol when the failure can bias inference. |
| Partial batch requires a fresh run ID | Remove as a default | Run identity should identify one frozen scientific evaluation across operational sessions, not one OS process. | Keep the run ID stable across resumes; create a new run only for a new scientific protocol or a consciously independent replication. |

### Safeguards That Remain

- Prospective exposure and overlap audits for training/evaluation leakage.
- Independent item-level checks for answerability, ambiguity, gold uniqueness, source sufficiency, and tool feasibility.
- One submission-mapping and grading path shared by all compared arms.
- Mutation, seam, canary, and blinded-challenge tests for grader and analyzer loopholes.
- Frozen intention-to-treat denominator and explicit model-owned versus apparatus-owned outcomes.
- Paired instance-majority analysis, exact preregistered tests, accuracy floors, multiplicity policy, and claim restrictions.
- Atomic raw-response retention, deterministic replay, and final run archive verification.
- Provider route, model, adapter, decoding, transmission scope, concurrency lock, and cumulative spend enforcement.
- An allowlisted raw-evidence schema that excludes credentials, headers, environment state, and unrecognized SDK fields by construction rather than attempting to sanitize arbitrary provider objects after serialization.

### Scope Boundaries

**In scope**

- Gate 2 execution identity, environment identity, authorization, journaling, resume behavior, failure classification, raw-output preservation, closure, and compatibility tests.
- A run-readiness milestone with a fully local fake-provider execution across all 162 frozen positions.
- Documentation that distinguishes scientific protocol changes from operational repairs.

**Outside this cleanup**

- Changing task semantics, prompts, gold answers, candidate identities, schedules, models, adapters, tool schemas, graders, analysis thresholds, or claim text.
- Regrading historical outputs under newly changed grader semantics.
- Executing the currently committed V6 grant, creating provider calls, training a model, or spending authorized funds.
- Turning local artifacts into cryptographic proof of provider provenance; that would require provider-signed receipts or an independent external anchor.
- Deleting dead V3-V6 construction code before the simplified path reaches run-readiness. That cleanup is post-run work and cannot block the next experiment.

### Acceptance Examples

- AE1. Given an authorized run whose Docker preflight fails before provider construction, when the operator repairs Docker and reruns the command, then the same run and authorization continue with zero consumed provider debit and no new proposal.
- AE2. Given a crash after a raw response is atomically saved but before grading completes, when the run resumes, then the existing raw response is replayed and graded without another provider call.
- AE3. Given a crash after durable reservation and `dispatch_intent` but before a provider-evidence record is saved, when the run resumes, then the position is recorded as an explicit unknown/missing intention-to-treat outcome and is not dispatched again unless provider-side status proves the original send never occurred.
- AE4. Given a source checkout with semantically identical LF and CRLF structured artifacts, when preflight validates them, then the scientific identity remains unchanged.
- AE5. Given an unrelated tracked documentation change outside the bounded runtime paths, when preflight runs, then it does not invalidate the scientific protocol or authorization.
- AE6. Given a changed prompt, grader, statistical predicate, model route, transmission scope, or spend cap, when preflight runs, then it stops and requires the corresponding new protocol or authorization identity.
- AE7. Given V5's 80 saved outputs and terminal position-80 incident, when historical verification runs after the refactor, then the original V5 records remain readable and unchanged without being promoted into new evidence.
- AE8. Given a provider SDK object containing headers, environment metadata, or unknown fields, when raw evidence is persisted, then only the allowlisted evidence schema is written and no generic SDK serialization or recursive secret scan can reject an otherwise valid model output.

---

## Planning Contract

### Key Technical Decisions

- KTD1. **Include resumability and apparatus-failure isolation in the cleanup.** (session-settled: user-directed — chosen over limiting the plan to the seven listed mechanisms: the one-shot and abort policies are the direct cause of preserved outputs becoming unusable.)
- KTD2. **Use scientific identity, not whole-checkout attestation.** A single revision identity plus bounded scientific artifact identities is sufficient to detect result-changing drift without binding unrelated repository state. Runtime dirtiness is checked semantically over an explicit short path list; recorded diagnostic metadata does not become additional authority.
- KTD3. **Keep exact bytes only where exact bytes are evidence.** Raw provider captures and opaque binary artifacts retain exact-byte identities; source text and structured contracts use revision or canonical semantic identities.
- KTD4. **Treat authorization as a scoped spending and transmission record.** The immutable authorization is enforced at provider dispatch, revocation is a separate record, and permission remains usable across local preflight attempts and resumable operational sessions.
- KTD5. **Make `dispatch_intent` and durable raw output the recovery boundaries.** Reservation, unique call identity, and `dispatch_intent` are atomically durable before network send. An interruption after that point without durable output is an unknown intention-to-treat outcome unless provider-side status proves no send occurred; after output persistence, all downstream work is replayable without another provider call.
- KTD6. **Separate apparatus repair from scientific revision.** Repairs that preserve protocol semantics resume the same run, while changes to frozen scientific meaning require a new protocol and independent run.
- KTD7. **Preserve history without extending its architecture.** V1-V6 artifacts remain immutable and readable through compatibility code, but the new active path uses stable concept names with ordinary schema-version evolution rather than incident-driven proposal-successor modules.
- KTD8. **Authorize a cap, not an exact tariff snapshot.** Live pricing is re-evaluated before reservation; price drift blocks only when the next conservative reservation would exceed the remaining authorized cap.
- KTD9. **Use atomic per-position state, not a replacement journal abstraction.** Each schedule position durably records reservation plus `dispatch_intent`, raw-output, and completion state under one OS-released cross-process run lock. Process death releases ownership automatically; a stale diagnostic marker cannot block recovery. An optional human-readable diagnostic log is non-authoritative and may be discarded after a torn write without changing scientific evidence.
- KTD10. **Persist an allowlisted provider-evidence record.** Provider adapters emit a strict evidence schema; headers, credentials, environment state, arbitrary SDK objects, and unknown field values never enter the persistence surface. Unknown field names and types may be noted diagnostically without their values.
- KTD11. **Measure the execution window from first dispatch.** The scientific protocol freezes a 72-hour maximum elapsed duration. Local preparation time before first provider dispatch does not age or invalidate the run.

### High-Level Technical Design

The simplified trust boundary has one check for each distinct risk rather than several checks for the same repository state.

```mermaid
flowchart TB
  P[Frozen scientific protocol] --> G[Provider-boundary guard]
  C[Implementation revision] --> G
  E[Lockfile and environment identity] --> G
  A[Authorization record, revocation record, and remaining cap] --> G
  L[Exclusive run lock and durable position state] --> G
  G --> D[Provider dispatch]
  D --> R[Atomic raw response]
  R --> Q[Replay, grade, and analyze]
  Q --> F[Final manifest and archive digest]
```

The execution lifecycle distinguishes recoverable operations from scientific invalidation.

```mermaid
stateDiagram-v2
  [*] --> Preflight
  Preflight --> Preflight: local failure and repair
  Preflight --> IntentSaved: reservation, call identity, and dispatch_intent are atomic
  IntentSaved --> Unknown: interruption without durable output
  IntentSaved --> RawSaved: allowlisted provider evidence is durable
  RawSaved --> Paused: downstream apparatus failure
  Paused --> RawSaved: apparatus repaired
  RawSaved --> Completed: replay and grading succeed
  Unknown --> Completed: record missing ITT outcome
  Completed --> [*]
```

### Compatibility Strategy

Historical artifacts remain immutable inputs. The cleanup first creates characterization fixtures that prove the current readers can still load V1-V6 records. The new active path then writes a smaller schema. Compatibility readers may translate historical records into a neutral read model, but they must not regenerate historical hashes, rewrite journals, or imply that failed historical runs became certifying.

The committed V6 proposal and grant must be treated as historical and unexecuted once cleanup implementation begins because changing the runtime necessarily invalidates their current whole-worktree guard. This plan is the decision record for that transition. The simplified runtime receives one new scientific protocol identity because its resume and failure semantics materially change inference, but the local-only refactor must not create a provider execution authorization. Any later authorization must distinguish its incremental new-run cap from separately reported historical debit or liability.

### Sequencing

1. Characterize the historical read/replay behavior and scientific invariants before removing controls.
2. Introduce the minimal identity and authorization contracts behind local-only tests.
3. Add resumable state and failure classification while keeping raw-output replay authoritative.
4. Move the active execution path to the simplified contracts.
5. Reach run-readiness with one entirely local fake-provider execution of the exact 162-position schedule and return control for separate execution authorization.
6. Only after run-readiness—and preferably after the first successful real evaluation—reduce compatibility code and remove superseded successor-only implementation.

### System-Wide Impact

- **Evaluation operators:** Local setup and repair can repeat without proposal churn or loss of authorization.
- **Scientific reviewers:** The evidence surface becomes smaller: one protocol, raw responses, replayed grades, and one analysis result rather than several repository attestations.
- **Historical reproducibility:** Old artifacts remain readable, but new code no longer promises byte-for-byte recreation of checkout-specific or installer-specific state.
- **Security and privacy:** Credential redaction, secret-field rejection, transmission-scope approval, and provider-boundary checks remain mandatory.
- **Cost control:** Durable pre-dispatch reservation, cumulative debit replay, and a cross-process execution lock remain fail-closed.

### Risks and Mitigations

| Risk | Mitigation |
|---|---|
| Simplification accidentally weakens a real scientific safeguard | Map every removed check to the risk it formerly claimed to cover and retain one direct replacement for leakage, task quality, grading, analysis, raw evidence, spend, or transmission scope. |
| Resume selectively retries hard observations | Persist reservation, unique call identity, and `dispatch_intent` atomically before network send; never retry an uncertain intent or model-owned failure; replay saved raw responses instead of recalling providers. |
| Operational repair changes scientific behavior | Compare the frozen protocol identity before resume and require a new protocol when prompts, models, tools, graders, schedules, or analysis semantics change. |
| Historical readers depend on deleted schemas | Add immutable historical fixtures and a compatibility read model before deleting successor-only code. |
| Authorization allows unintended repeated spend | Keep authorization immutable, represent revocation separately, reserve each position durably under a cross-process lock, reject duplicate call identities, and enforce the authorized cap before dispatch. |
| A crashed process leaves execution permanently locked | Use an OS-released cross-process lock whose ownership ends with the process; derive recovery exclusively from durable per-position state, not a persistent authority-bearing lockfile. |
| Final archive digest is mistaken for provider provenance | Document that it proves local artifact consistency only; provider provenance requires independent signed evidence. |
| Raw-output sanitization rejects evidence before persistence | Persist only a strict allowlist produced by provider adapters; never serialize headers, environment state, arbitrary SDK objects, or unknown field values. |
| Simplification becomes another long cleanup gate | Treat local 162-position fake-provider execution as the run-readiness endpoint; defer successor-code deletion and broad cleanup until after experimentation resumes. |

---

## Implementation Units

### U1. Characterize historical evidence and scientific invariants

- **Goal:** Establish tests that distinguish scientific safeguards from attestation mechanics before refactoring.
- **Requirements:** R1, R15, R17, R19; KTD6, KTD7.
- **Dependencies:** None.
- **Files:** `tests/test_lab/test_qualification_u8b_gate2_v2_execution.py`, `tests/test_lab/test_qualification_u8b_gate2_v2_runtime.py`, `tests/test_lab/test_qualification_u8b_gate2_v2_closure.py`, `tests/test_lab/test_qualification_u8b_gate2_v5_successor.py`, `tests/test_lab/test_qualification_u8b_gate2_v6_successor.py`.
- **Approach:** Add characterization fixtures for proposal/grant loading, V5 journal replay, preserved raw captures, debit reconstruction, scientific protocol identity, and the distinction between model-owned and apparatus-owned outcomes. Record which existing assertions are intentionally removed because they only prove whole-checkout or installer identity.
- **Execution note:** Add characterization coverage before changing any legacy loader or execution guard.
- **Patterns to follow:** Existing raw capture fixtures in `tests/test_lab/test_qualification_u8b_gate2_v2_closure.py` and replay-derived assertions in `tests/test_lab/test_qualification_replay.py`.
- **Test scenarios:**
  - Load representative V1-V6 proposal, grant, journal, and raw-capture fixtures without modifying their bytes.
  - Replay V5's durable prefix and reproduce its historical debit and terminal status without treating it as certifying.
  - Prove the task, schedule, grader, analysis, and exposure identities change when their scientific meaning changes.
  - Prove no characterization test constructs a provider or resolves provider credentials.
- **Verification:** Historical fixtures remain readable, scientific invariants have direct tests, and purely attestation-oriented assertions are explicitly identified for removal in later units.

### U2. Collapse repository and environment identity

- **Goal:** Replace per-file source pins, newline-sensitive comparisons, package inventories, and duplicate repository checks with one bounded execution identity.
- **Requirements:** R1-R5, R15, R19; KTD2, KTD3.
- **Dependencies:** U1.
- **Files:** `lab/qualification/experiment_spec.py`, `lab/qualification/u8b_candidate_readiness_v2.py`, `lab/qualification/u8b_gate2_v2_execution.py`, `lab/qualification/canonical.py`, `tests/test_lab/test_qualification_experiment_spec.py`, `tests/test_lab/test_qualification_u8b_gate2_v2_execution.py`.
- **Approach:** Add the minimal active identity alongside the legacy `RuntimeDependencyContract`, then migrate active Gate 2 consumers before reducing legacy code. The active identity contains the implementation revision, an explicit short list of active runtime paths for semantic dirty checks, interpreter version, bounded required package versions, and a local Docker image ID or registry digest when execution depends on a container. Record the lockfile and other environment metadata for reproduction without turning them into duplicate authority predicates. Keep individual artifact identities only for scientific inputs whose meaning must remain frozen. Remove redundant Git-object, tree, index, worktree-byte, and full-distribution scans from the active provider boundary without rewriting historical contracts.
- **Patterns to follow:** Canonical model validation in `lab/qualification/canonical.py`; bounded scientific identities already used for protocol, schedule, source snapshots, adapter lineage, and prompt inventories.
- **Test scenarios:**
  - Equivalent LF and CRLF structured inputs validate to the same semantic identity.
  - An unrelated documentation edit does not invalidate execution identity.
  - A changed prompt, grader, analyzer predicate, schedule, required package version, or bounded runtime source rejects preflight; unrelated lockfile drift is recorded diagnostically but does not independently reject when the bounded runtime environment remains identical.
  - A package installation with identical required versions but different metadata layout does not reject preflight.
  - A container-dependent run rejects a missing or changed local image ID or registry digest, while a non-container run carries no placeholder image field and a locally built image does not require a nonexistent registry digest.
  - A dirty bounded runtime file or untracked runtime module rejects before provider construction.
- **Verification:** The active proposal no longer embeds hundreds of source pins or thousands of installed-file identities, and exactly one provider-boundary repository/environment check remains.

### U3. Replace one-shot authority and journal semantics

- **Goal:** Make authorization reusable across local attempts and replace the hash chain with minimal durable accounting and recovery state.
- **Requirements:** R6-R9, R14, R16, R19; KTD4, KTD9.
- **Dependencies:** U1, U2.
- **Files:** `lab/qualification/u8b_gate2_v2_execution.py`, `lab/qualification/u8b_gate2_v2_runtime.py`, `lab/qualification/store.py`, `tests/test_lab/test_qualification_u8b_gate2_v2_execution.py`, `tests/test_lab/test_qualification_u8b_gate2_v2_runtime.py`.
- **Approach:** Define authorization as an immutable scoped record, represent revocation separately, and enforce both at the dispatch boundary. Replace the authoritative operational journal with atomic schedule-position state and one cross-process run lock. Before a network send, atomically persist reservation, unique call identity, and `dispatch_intent`; after that point, missing durable output is unknown unless provider-side status proves no send occurred. Any human-readable diagnostic log is best-effort and non-authoritative. Preserve debit replay, allowlisted evidence validation, and cap enforcement. Keep historical liability separate from the authorization's incremental new-run cap unless the user explicitly authorizes a combined cumulative cap.
- **Patterns to follow:** Atomic writes in `lab/qualification/store.py`, existing exclusive execution lock tests, and the current spend-reservation ledger's conservative accounting.
- **Test scenarios:**
  - Repeated failing local preflights consume zero debit and keep the same authorization usable.
  - A successful preflight followed by one dispatch atomically records reservation, unique call identity, and `dispatch_intent` before a provider sentinel can run.
  - Two concurrent processes cannot reserve or dispatch the same position.
  - A process killed while holding the run lock releases ownership automatically, and the next process resumes from durable position state rather than a stale lock marker.
  - Resume rejects a duplicate call identity and a reservation that would exceed the authorization's remaining cap under its explicit incremental-or-combined cap basis.
  - A live price change that still fits the remaining cap updates the conservative reservation without replacing authorization; a price change that no longer fits rejects before dispatch.
  - An expired authorization or matching separate revocation record rejects before credential resolution or provider construction without mutating the original authorization.
  - A torn or missing diagnostic-log tail is ignored; atomic raw files and committed position state still reconstruct the run without invalidating earlier evidence.
  - Secret-shaped keys, values, headers, and exception text remain absent from durable state.
- **Verification:** Command invocation alone never consumes authority, no operational log is required for recovery or evidence, and dispatch/accounting controls remain fail-closed.

### U4. Add resumable execution and consequence-based failure handling

- **Goal:** Continue one frozen evaluation across operational sessions without selective retry or global invalidation from recoverable apparatus failures.
- **Requirements:** R8-R11, R13, R15-R16, R19; KTD5, KTD6.
- **Dependencies:** U3.
- **Files:** `lab/qualification/u8b_gate2_v2_runtime.py`, `lab/qualification/u8b_gate2_v2_production.py`, `lab/qualification/experiment_spec.py`, `tests/test_lab/test_qualification_u8b_gate2_v2_runtime.py`, `tests/test_lab/test_qualification_u8b_gate2_smoke.py`, `tests/test_lab/test_qualification_experiment_spec.py`.
- **Approach:** Replace `resume_permitted=False`, one-shot journal rejection, `abort_and_fresh_run_id`, and unconditional apparatus-abort rules with an explicit position lifecycle. Resume skips completed positions, replays saved raw outputs, retries only failures that occurred before durable `dispatch_intent`, and records any intent without durable output as a missing intention-to-treat outcome unless provider-side status proves no send occurred. A semantic-protocol mismatch or a maximum elapsed window exceeded after first dispatch remains a hard stop; local preparation before first dispatch does not age the window.
- **Patterns to follow:** Typed outcome ownership in `lab/qualification/u8b_gate2_v2_protocol.py` and replay-from-message-stream behavior in `lab/qualification/replay.py`.
- **Test scenarios:**
  - Covers AE1. Docker or sandbox preflight failure repairs and resumes under the same authorization with zero provider calls before repair.
  - Covers AE2. Crash after raw persistence resumes by replaying the saved response without calling the provider.
  - Covers AE3. Crash after durable `dispatch_intent` but before durable output records an unknown/missing outcome and does not retry selectively unless provider-side status proves no send occurred.
  - A model refusal, wrong answer, malformation, timeout, context exhaustion, or turn exhaustion remains an intention-to-treat failure and does not stop later positions.
  - A grader or protocol semantic change blocks resume and requires a new scientific protocol.
  - A resume more than 72 hours after first dispatch cannot extend the original confirmatory run and must become a separately identified replication; delay before first dispatch has no effect.
  - A downstream parser or persistence repair that leaves raw output and protocol unchanged resumes the same run.
- **Verification:** A fixture run can cross multiple process invocations, preserve a fixed denominator, avoid duplicate calls, and complete after recoverable apparatus failures.

### U5. Simplify evidence closure around raw-output replay

- **Goal:** Make raw responses and the frozen protocol sufficient to reproduce grades and analysis without operational-journal attestation.
- **Requirements:** R12-R16, R19; KTD3, KTD5.
- **Dependencies:** U3, U4.
- **Files:** `lab/qualification/u8b_gate2_v2_production.py`, `lab/qualification/u8b_gate2_v2_closure.py`, `lab/qualification/replay.py`, `lab/qualification/reporting.py`, `lab/qualification/claim_reporting.py`, `tests/test_lab/test_qualification_u8b_gate2_v2_closure.py`, `tests/test_lab/test_qualification_replay.py`, `tests/test_lab/test_qualification_reporting.py`.
- **Approach:** Keep atomic non-overwriting raw capture files and derive all classifications from them. Provider adapters construct raw evidence from an explicit allowlist of model messages, tool calls and observations, model/adapter metadata, usage/receipt fields, stop reason, and timestamps. Headers, credentials, environment state, arbitrary SDK objects, and unknown field values never enter serialization; unknown field names and types may be logged diagnostically without values. Build one final manifest listing the frozen protocol, raw artifacts, derived replay outputs, accounting summary, and analysis result, then assign one digest to that manifest or portable archive. Remove closure checks whose only input is the operational hash chain or duplicated repository attestation.
- **Patterns to follow:** `_persist_raw` and `atomic_write` in `lab/qualification/u8b_gate2_v2_production.py`; authoritative submission replay in `lab/qualification/replay.py`.
- **Test scenarios:**
  - Raw capture overwrite is rejected even when the replacement is valid JSON.
  - Covers AE8. Provider objects containing headers, environment metadata, exception internals, or unknown fields persist only the allowlisted evidence record and cannot lose a valid model output to a generic recursive secret scan.
  - A changed raw response changes the final archive identity and replayed result.
  - A changed cached verdict with unchanged raw response is detected and corrected or rejected by replay.
  - Reordered or missing raw positions, duplicate schedule positions, and a protocol mismatch reject closure.
  - A modified operational message that does not affect raw outputs, protocol, accounting, or position state does not change scientific results.
  - A final archive copied to a clean checkout reproduces grades, denominator, debit, and analysis without provider or database access.
- **Verification:** One manifest/archive digest authenticates the scientific evidence bundle, and the bundle reproduces the result without validating a journal hash chain.

### U6. Prove run-readiness without provider calls

- **Goal:** Demonstrate that the simplified active path can execute and close the exact frozen 162-position schedule locally before any legacy cleanup or paid authorization.
- **Requirements:** R1-R19; KTD1-KTD11.
- **Dependencies:** U1-U5.
- **Files:** `lab/qualification/u8b_gate2_v2_execution.py`, `lab/qualification/u8b_gate2_v2_runtime.py`, `lab/qualification/u8b_gate2_v2_production.py`, `lab/qualification/u8b_gate2_v2_closure.py`, focused Gate 2 tests under `tests/test_lab/`, and `docs/plans/2026-07-22-001-refactor-verification-simplification-plan.md`.
- **Approach:** Introduce one active protocol/runtime schema without a numeric successor lifecycle and create no execution authorization during this unit. Run the exact frozen schedule through deterministic fake Claude and Tinker adapters that exercise provider-boundary checks, per-position reservation and intent, allowlisted raw persistence, replay, grading, accounting, resume, and final closure. Inject failures at preflight, post-intent/pre-output, post-output/pre-grade, and closure boundaries. Stop after producing a local readiness report; do not delete legacy writers and do not contact providers.
- **Patterns to follow:** Existing provider sentinels, deterministic local fixtures, and exact schedule compilation checks.
- **Test scenarios:**
  - The exact 162 positions execute once through fake providers with the frozen arm counts, ordering, model/adapter identities, prompts, tools, and grader semantics.
  - Repeated local preflight failures consume no authorization or spend.
  - A post-intent interruption becomes one unknown/missing ITT outcome without duplicate dispatch.
  - A post-output interruption replays the allowlisted raw evidence without another fake-provider call.
  - Scientific identity drift blocks execution; unrelated documentation and newline representation do not.
  - The active runtime cannot materialize V7-style successors for a pre-provider failure.
  - Provider, credential-resolution, network, training, and billable-call sentinels remain zero.
- **Verification:** A local readiness report proves exact schedule coverage, deterministic recovery, fixed denominator, no duplicate calls, replayable grades and analysis, correct cap accounting, and zero external traffic. Completion of U6 is the handoff point for separate user authorization and return to experimentation.

### U7. Retire successor sprawl after run-readiness

- **Goal:** Reduce legacy construction code after the simplified path is proven, without delaying the next experiment.
- **Requirements:** R17-R19; KTD7.
- **Dependencies:** U6 and, preferably, the first successful real evaluation under the simplified path.
- **Files:** `lab/qualification/u8b_gate2_v3_execution.py`, `lab/qualification/u8b_gate2_v4_execution.py`, `lab/qualification/u8b_gate2_v5_execution.py`, `lab/qualification/u8b_gate2_v6_execution.py`, historical compatibility tests, and active imports that still reference successor writers.
- **Approach:** Move V1-V6 parsing into a read-only compatibility boundary only where active imports still require it, remove duplicated successor guard/model construction APIs, and delete dead proposal materializers and incident-closure paths only after historical fixture coverage proves they are no longer required. Preserve all historical artifacts and statuses unchanged.
- **Patterns to follow:** Compatibility parsing that preserves historical schemas without exposing them as active construction APIs; immutable fixture-based verification used by existing portable bundle tests.
- **Test scenarios:**
  - Covers AE7. Historical V1-V6 artifacts load and retain their original status and accounting.
  - All active entrypoints route through the single minimal provider-boundary guard.
  - No cleanup step contacts a provider, resolves credentials, or creates billable work.
- **Verification:** Historical evidence remains readable and successor-only construction code that no longer serves compatibility is removed. U7 is maintenance completion, not a run-readiness gate.

---

## Verification Contract

| Gate | Applies to | Evidence required |
|---|---|---|
| Focused identity tests | U1-U2 | `uv run pytest tests/test_lab/test_qualification_experiment_spec.py tests/test_lab/test_qualification_u8b_gate2_v2_execution.py` passes with semantic newline, unrelated-file, and scientific-drift fixtures. |
| Runtime and resume tests | U3-U4 | `uv run pytest tests/test_lab/test_qualification_u8b_gate2_v2_runtime.py tests/test_lab/test_qualification_u8b_gate2_smoke.py` passes with pre-dispatch retry, concurrency, uncertain-dispatch, raw-saved resume, and cap fixtures. |
| Replay and closure tests | U5 | `uv run pytest tests/test_lab/test_qualification_replay.py tests/test_lab/test_qualification_u8b_gate2_v2_closure.py tests/test_lab/test_qualification_reporting.py` proves raw-output authority and portable reconstruction. |
| Run-readiness simulation | U6 | One deterministic, entirely local fake-provider execution covers the exact 162-position schedule, injected failures at every recovery boundary, final replay/closure, zero duplicate calls, and zero credential/network/provider/training activity. |
| Historical compatibility tests | U1, U7 | V1-V6 execution, successor, and portable fixtures load without rewriting historical artifacts or promoting failed runs. |
| Focused run-readiness gate | U1-U6 | The named identity, runtime/resume, replay/closure, historical-read, and 162-position simulation tests pass. Only this focused set and its scientific/provider-boundary sentinels govern readiness for later paid authorization. |
| Broad qualification regression | U7 maintenance | `uv run pytest tests/test_lab` runs with provider interfaces mocked and zero-call sentinels. Failures outside the active path are triaged as maintenance work and cannot silently become provider-boundary authority predicates. |
| Static quality | U1-U7 | Ruff passes for changed qualification code and tests, and changed Python interfaces retain complete type annotations. Broad untouched-tree lint is maintenance evidence rather than run authority. |
| Artifact audit | U6 | The active protocol/runtime schema contains no per-file repository population, installed-package inventory, journal chain, invocation-consumed authority, or fatal no-resume rule. |
| Scientific invariant audit | U6 | Exposure, answerability, grading symmetry, replay, intention-to-treat, statistical, transmission, and spend safeguards each retain at least one direct test. |

No verification step may use live provider credentials, make network calls, create an execution authorization, or run paid evaluation/training. A broad unrelated test failure may block maintenance completion, but it cannot invalidate a passing focused run-readiness gate unless it is traced to the active scientific or provider-boundary path.

---

## Definition of Done

### Core run-readiness — U1-U6

- R1-R19 are implemented for the active path and traceable to the focused run-readiness tests.
- The active execution path authenticates one bounded scientific identity and one environment compatibility check rather than re-verifying the entire repository through duplicate layers.
- Active artifacts contain neither the 337-file source population nor installed-package file inventories.
- Structured scientific records are immune to checkout newline representation while allowlisted raw provider captures remain immutable exact evidence.
- No active persistence path serializes arbitrary SDK objects, headers, credentials, environment state, or unknown field values.
- Operational state has no hash chain and supports recovery from a torn diagnostic tail or interrupted process without discarding prior raw outputs.
- Authorization is immutable, separately revocable, consumed only by an atomic reservation plus `dispatch_intent` immediately before provider send, and survives zero-call preflight failures.
- An interruption after `dispatch_intent` without durable output becomes an unknown/missing intention-to-treat outcome and is not selectively retried unless provider-side status proves no send occurred.
- One run can resume across process invocations within the maximum elapsed duration measured from first dispatch without duplicate dispatch, selective outcome retry, denominator change, or apparatus-driven global invalidation.
- Historical V1-V6 evidence remains readable and unchanged, including V5's failed/non-certifying status.
- The existing V6 grant is not used with the simplified runtime and no successor grant is created as part of the cleanup.
- The simplified resume and failure semantics receive one new scientific protocol identity but no provider execution authorization during cleanup.
- Raw outputs reproduce mapped answers, grades, accounting, and analysis from a clean checkout using one final manifest/archive identity.
- The exact 162-position schedule completes through deterministic fake providers with injected boundary failures, correct fixed-denominator outcomes, no duplicate calls, and a valid local readiness report.
- All provider interfaces are mocked throughout implementation and verification; credential resolution, network, provider, training, and billable call counts remain zero.
- Completion of this section returns control to the user for separate paid-run authorization; U7 is not a prerequisite.

### Post-run maintenance — U7

- Historical compatibility tests and the broad qualification regression suite pass or have unrelated failures explicitly triaged.
- Superseded successor construction APIs, duplicated active guards, unused schemas, and abandoned experimental paths are removed after the simplified path is proven.
- Historical V1-V6 artifacts and their read-only compatibility behavior remain unchanged.
