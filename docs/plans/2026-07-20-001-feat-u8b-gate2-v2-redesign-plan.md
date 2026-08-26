---
title: U8B Gate 2 V2 Prospective Redesign - Plan
type: feat
date: 2026-07-20
topic: u8b-gate2-v2-redesign
artifact_contract: ce-unified-plan/v1
artifact_readiness: implementation-ready
deepened: 2026-07-20
execution: code
product_contract_source: existing-plan-addendum
parent_plan: docs/plans/2026-07-10-001-feat-lab-measurement-qualification-plan.md
---

# U8B Gate 2 V2 Prospective Redesign - Plan

## Goal Capsule

- **Objective:** Replace the terminal Gate 2 protocol with an append-only V2 design that preserves a fixed scientific denominator, derives training data separately, and makes the complete cost exposure visible before authorization.
- **Authority hierarchy:** The parent qualification Product Contract remains authoritative; the terminal original and successor authorities, journals, failure closure, and exposed identities remain immutable evidence; this plan governs only a new V2 implementation and its later execution proposal and grant.
- **Execution profile:** Implement, verify, and commit the V2 protocol locally; commit its generated execution proposal and freezes afterward; make zero provider, model, training, Round 6, or U8C calls.
- **Stop conditions:** Stop before execution-proposal materialization if the cost evidence, replacement universe, SDK fixture boundary, or fixed-population rules do not reproduce exactly. Stop before every provider boundary until the user authorizes the exact committed schedule, transmission scope, and cumulative experiment-debit cap in a separate committed execution grant.
- **Tail ownership:** The coordinating implementer owns shared solver, proposal/grant, runtime, journal, and closure seams. Historical Gate 2 files and user-owned untracked artifacts are preservation boundaries, not cleanup targets.

---

## Product Contract

### Summary

Build a new Gate 2 protocol whose primary result covers all 162 preregistered evaluation positions, including ordinary model failures, while training-corpus admission and any later reserve-pool production remain separate derived processes. Bind family-specific teacher budgets to pinned historical distributions, expose every accounting basis, and require an append-only execution proposal plus a separately committed user grant before any external call.

### Problem Frame

The terminal successor run exposed two coupled design defects. First, the protocol required all 162 scheduled episodes to be corpus-admissible, so an ordinary model-owned failure could prevent both corpus production and a coherent fixed-schedule result. Second, every teacher episode received the same `$0.40000000` ceiling even though 383 of 774 pinned comparable successful rows exceeded it.

The evaluator seam is repaired, but the stopped episode remains failed evidence and cannot be revived. A prospective protocol must preserve model failures in the scientific denominator, stop on apparatus failures, prevent outcome-dependent evaluation replacement, and treat corpus production as a separate provenance claim.

### Actors

- A1. **Research operator:** prepares local artifacts, inspects the complete cost implication, and requests exact execution authorization.
- A2. **Proposal/grant writer:** binds committed implementation, identities, cost policies, transmission scope, authorization provenance, and stop rules without contacting a provider.
- A3. **One-shot runner:** executes only an authorized schedule and stops permanently on an apparatus incident.
- A4. **Independent verifier:** reconstructs schedules, outcomes, accounting, corpus admission, and closures without trusting runtime summaries.
- A5. **Downstream trainer:** may consume only a complete, authenticated corpus manifest; partial or evaluation-only artifacts remain ineligible.

### Requirements

**Historical preservation and identity containment**

- R1. The original and successor authorities, journals, closure record, and provider-native episode remain byte-preserved and excluded from all V2 publication paths.
- R2. Candidate `458e89a202d162ebd1c641c6f8f8497d3c4e4a965b2d247f71b433193d60ac5a` and candidate `aa4b3729e6aa76b28649b74962b043561ceb72a7d613f63ba674fae6c414411e` are permanently ineligible for the V2 primary schedule and every corpus reserve pool.
- R3. The fresh position-0 identity is the strict deterministic minimum from the already frozen eligible universe after all existing overlap exclusions and the two retired identities are applied; no model outcome may enter selection.

**Fixed-schedule result and typed terminal ownership**

- R4. The primary V2 schedule contains exactly 162 frozen positions with the original stratum counts and policy assignments unless a separately reviewed design amendment changes the estimand before execution-proposal creation.
- R5. Every scheduled model-owned terminal outcome remains in the intention-to-treat denominator; wrong answers, refusals, malformation, timeouts, turn exhaustion, context exhaustion, and budget exhaustion count as failures rather than exclusions.
- R6. Tool, evaluator, mapper, persistence, identity, receipt, provider-infrastructure, model-drift, unknown-outcome, and other apparatus failures durably record an incident and terminate the run before the next provider boundary.
- R7. A primary result is claimable only when all 162 positions have durable raw episodes, receipts, typed outcomes, and deterministic regrades with no apparatus incident; corpus-admissibility count does not control primary-result completeness.
- R8. The only licensed primary claim reports the complete fixed-schedule counts and typed outcomes under the frozen resource policy; it may not generalize from the admitted-corpus subset.

**Corpus derivation and reserve production**

- R9. Corpus admission is a derived per-row predicate over the completed primary run and cannot change its denominator, outcomes, or claim.
- R10. A partial admitted corpus and shortfall manifest may be published as diagnostic production evidence but remain training-ineligible until exactly 162 authenticated rows are present.
- R11. A deterministic reserve order is frozen before primary outcomes exist, but reserve calls remain dormant during the primary run and require a separate append-only corpus-production proposal and user grant after the primary closure establishes the shortfall.
- R12. A reserve proposal and matching grant bind an exact maximum prefix, transmissions, per-family budgets, and cumulative cap; execution may stop early when 162 admitted rows are reached, and every attempted or unused reserve identity remains visible.
- R13. Reserve outcomes cannot enter the primary result or support a certification claim about evaluation performance, and reserve failures cannot trigger retries, seed search, or candidate reordering.
- R14. If the authorized reserve prefix is exhausted before 162 admissions, the corpus closes as a visible shortfall and no final training corpus is emitted.

**Prospective cost and accounting policy**

- R15. Teacher cost evidence is source-hash pinned separately for covoting and pairwise families and uses successful historical rows produced by the same teacher policy and tool surface.
- R16. The teacher episode budget is the nearest-rank historical P99 successful cost multiplied by `1.10` and rounded upward to the next cent: `$0.69` for covoting and `$0.80` for pairwise.
- R17. The 80 covoting and 48 pairwise positions therefore reserve `$93.60` for the primary teacher schedule; this amount is not compressed to fit the failed `$60` cap.
- R18. Tinker reservation is derived independently from the frozen 65,536-token context limit, 2,048 maximum sampled tokens, 20 maximum turns, and `$0.22000000` prefill / `$0.67000000` sample tariffs per million tokens. The 63,488-token maximum prefill makes the per-turn maximum `$0.01533952`; across 34 positions and at most 20 turns, the primary Tinker maximum is `$10.43087360`.
- R19. The primary cumulative experiment-debit cap is exactly `$104.83087360`: the retained `$0.80000000` historical liability plus `$93.60000000` of primary teacher reservations plus `$10.43087360` of maximum Tinker reservations. A reserve proposal adds the completed primary debit and every call in its maximum reserve prefix. This is an authorization ceiling for conservative experiment debit, not a guarantee about provider-billed cash.
- R20. Provider-billed cash, conservative experiment debit, and diagnostic token-priced model usage are distinct typed fields with separate totals and provenance.
- R21. A Claude subscription episode with valid usage but no aggregate billed cost records billed cash as unavailable under the credential mode, records diagnostic usage from frozen tariffs, and consumes its full conservative family reservation.
- R22. Unknown billing or usage retains the full reservation and terminates the run; a receipt may never substitute one accounting basis for another.
- R23. Execution-proposal construction fails before writing when pinned evidence changes, the P99 calculation or rounding differs, the proposed cap cannot cover every possible authorized reservation, or any cost field is ambiguous.

**Terminal execution and authorization**

- R24. V2 uses new module, proposal, grant, freeze, run, journal, corpus, manifest, and closure identities; no V2 writer may overwrite a historical path.
- R25. Each V2 execution grant is one-shot: any provider-touching apparatus incident, unresolved reservation, or incomplete durable episode makes the run terminal and non-resumable.
- R26. Saved SDK-valid fixtures exercise string, null, and list-of-text-block tool results through capture, canonicalization, replay, and SFT export before execution-proposal construction; unknown or lossy shapes fail locally.
- R27. Implementation and tests are committed before the protocol record, schedule freeze, or execution proposal is materialized; the proposal and freeze are committed in append-only order afterward.
- R28. Immediately before a provider boundary, the runner reauthenticates commit ancestry, proposal and grant bytes, runtime closure, provider distributions, tokenizer/renderer identity, and a clean tracked worktree.
- R29. Provider, model, training, Round 6, and U8C access remain forbidden until the user authorizes the exact committed primary or reserve schedule, transmission scope, and cumulative experiment-debit cap and that authorization is captured in a separate append-only execution grant bound to the committed proposal.
- R30. Provider credentials and authorization headers are resolved only after the provider guard succeeds, remain process-environment or SDK-managed values, and are never accepted by or serialized into proposals, grants, journals, episodes, receipts, logs, closures, manifests, or portable archives. Persisted exception text uses the bounded `_safe_err` redaction pattern from `lab/solvers.py`, and local tests seed exact sentinel credentials through every failure path and prove that no emitted byte contains them.

### Key Flows

- F1. **Build and authenticate the V2 protocol**
  - **Trigger:** The V2 implementation is ready for local verification.
  - **Actors:** A1, A2, A4.
  - **Steps:** Recompute pinned family distributions; derive budgets; validate denominator, outcome, accounting, and terminal contracts; exercise saved SDK fixtures.
  - **Outcome:** A deterministic protocol record is reproducible locally or execution-proposal construction remains blocked.
- F2. **Freeze the primary schedule and dormant reserve order**
  - **Trigger:** The protocol record and identity universe authenticate.
  - **Actors:** A2, A4.
  - **Steps:** Exclude retired identities; choose the fresh deterministic replacement; freeze 162 primary positions; freeze an outcome-blind reserve order without authorizing reserve calls.
  - **Outcome:** Primary and reserve identities are content-addressed before any V2 outcome exists.
- F3. **Execute the primary schedule**
  - **Trigger:** The user authorizes the committed primary proposal and cap in a future session and the matching execution grant is committed.
  - **Actors:** A1, A3.
  - **Steps:** Reserve before dispatch; persist raw episodes and receipts; classify and regrade each model outcome; continue after model failures; stop on apparatus incidents.
  - **Outcome:** Either all 162 positions close under the fixed denominator or the entire run closes terminally as an apparatus failure.
- F4. **Derive the corpus and shortfall**
  - **Trigger:** The primary run has a valid complete closure.
  - **Actors:** A3, A4, A5.
  - **Steps:** Apply corpus admission without changing primary outcomes; publish admitted-row and rejected-row manifests; calculate the exact shortfall.
  - **Outcome:** A complete 162-row corpus becomes eligible for final assembly, or a partial diagnostic corpus remains training-ineligible.
- F5. **Fill a corpus shortfall under a separate proposal and grant**
  - **Trigger:** A valid primary closure has fewer than 162 admitted rows and the user later authorizes a committed reserve proposal and cap and the matching reserve grant is committed.
  - **Actors:** A1, A2, A3, A4.
  - **Steps:** Consume the frozen reserve order sequentially; stop at 162 admissions, prefix exhaustion, or an apparatus incident; record every disposition.
  - **Outcome:** Corpus production closes complete or visibly short without altering the primary result.

### Acceptance Examples

- AE1. **Covers R5, R7, R9.** Given a primary episode ends with `error_max_budget`, when closure runs, then that position counts as an intention-to-treat failure, is rejected from the corpus, and does not stop the next primary position.
- AE2. **Covers R6, R25.** Given a provider response is durable but replay finds a malformed tool-result shape, when the incident is recorded, then no later provider call occurs and the run cannot resume.
- AE3. **Covers R9-R13.** Given 159 primary rows are corpus-admissible, when the primary closure is built, then it reports all 162 primary outcomes and a three-row corpus shortfall without replacing any primary position.
- AE4. **Covers R11-R14.** Given a separately authorized reserve prefix admits three rows after five attempts, when corpus production closes, then all five attempts remain visible, the unused suffix remains unused, and none of the reserve outcomes enter the primary denominator.
- AE5. **Covers R14.** Given the maximum reserve prefix ends with only 161 admitted rows, when closure runs, then it publishes a corpus-shortfall record and emits no final training corpus.
- AE6. **Covers R15-R17.** Given the pinned historical files, when the budget policy is rebuilt, then covoting yields `$0.69`, pairwise yields `$0.80`, and the primary teacher reservation is exactly `$93.60`.
- AE7. **Covers R20-R22.** Given a valid subscription response has usage receipts but no billed-cash total, when accounting closes, then billed cash is unavailable, diagnostic cost is tariff-derived, and conservative debit equals the full family reservation.
- AE8. **Covers R19, R23.** Given a proposed primary cap below `$104.83087360`, when execution-proposal construction starts, then it refuses before writing any proposal.
- AE9. **Covers R2-R3.** Given either retired candidate appears in the primary schedule or reserve order, when the freeze is validated, then construction fails even if every overlap predicate otherwise passes.
- AE10. **Covers R26.** Given a saved SDK tool result contains an exact list of text blocks, when the fixture traverses capture, replay, and SFT export, then all boundaries produce the same canonical string while retaining the native payload separately.
- AE11. **Covers R24-R25.** Given a V2 journal already contains provider activity and an incident, when execution is invoked again, then it refuses before reservation or provider access.
- AE12. **Covers R27-R29.** Given implementation is uncommitted, proposal/grant ancestry is wrong, tracked runtime bytes are dirty, or fresh user authorization is absent, when the provider guard runs, then external-call counters remain zero.
- AE13. **Covers R30.** Given sentinel credentials exist in the process environment and a local fake raises an exception containing a bearer token, when every proposal, grant, runtime-failure, closure, and portable-output path is exercised, then provider construction still occurs only after the guard, persisted errors contain bounded redaction markers, and no emitted byte contains either sentinel value.

### Success Criteria

- The V2 protocol produces a complete 162-position result whenever every position has a typed model outcome, even when fewer than 162 rows are corpus-admissible.
- Historical budget evidence deterministically reproduces `$0.69`, `$0.80`, and `$93.60` from the pinned source hashes; frozen Tinker bounds reproduce `$10.43087360` and the exact `$104.83087360` primary experiment-debit cap.
- Every possible primary or reserve call is covered by the corresponding proposal/grant's cumulative experiment-debit cap before provider access is possible.
- The two exposed identities cannot enter any V2 schedule, reserve pool, corpus, or claim.
- Saved live-shaped SDK fixtures pass capture-to-export verification without an external probe.
- Implementation, proposal, freeze, and execution-grant ordering are mechanically verified, while external-call and paid-cost counters remain zero through implementation and proposal materialization.
- Exact sentinel scans prove that provider credentials and authorization headers cannot enter any durable V2 artifact or log.

### Scope Boundaries

**In scope**

- A new V2 protocol, schedule/reserve freeze, proposal/grant writer, one-shot runtime, typed accounting, independent closure verification, corpus-shortfall handling, and local regression fixtures.
- Minimal shared-solver changes required to construct the new family-specific teacher policy under a private V2 guard.
- Append-only protocol, execution-proposal, freeze, and portable verification artifacts after implementation is committed; execution-grant materialization remains outside the local-only implementation boundary.

**Outside this plan**

- Any provider or model call, paid probe, training run, checkpoint inference, Round 6 evaluation, U8C action, or certification claim.
- Salvage, regrade publication, retry, replacement, or corpus use of either terminal position-0 episode.
- Editing the historical authorities, journals, failure record, or terminal run artifacts.
- Changing the parent qualification Product Contract, task semantics, graders, tools, model identities, or primary stratum counts.

#### Deferred to Follow-Up Work

- Creation of the primary execution grant and execution of the committed primary proposal after fresh user authorization.
- Creation of a corpus reserve proposal and grant, followed by execution, if the valid primary closure reports a shortfall.
- Gate 3 training authorization after an authenticated 162-row corpus exists.

### Sources and Research

- `docs/plans/2026-07-10-001-feat-lab-measurement-qualification-plan.md` defines fixed populations, typed outcomes, spend controls, post-data invalidation, and claim binding.
- `docs/plans/2026-07-19-u8b-gate2-successor-incident-closure.md` and `lab/qualification/specs/u8b_gate2_successor_failure_v1.json` are the terminal incident and budget-feasibility evidence.
- `lab/runs/teacher_r5teach0_covoting_118house.jsonl` is pinned by SHA-256 `81970d0bfdf1d55a0f155f208b16bde19fe7bf88bfa072116f570fb689d0669b`; its nearest-rank P99 successful cost is `$0.6196241`, and 2 of 448 successful rows exceed the proposed `$0.69` budget.
- `lab/runs/teacher_r5teach3_pairwise2_118house.jsonl` is pinned by SHA-256 `c3d12ee17ce75bbfce4ac161f180516815239ae9da08f333db2a2dd76a8e8f6e`; its nearest-rank P99 successful cost is `$0.7215163`, and 3 of 326 successful rows exceed the proposed `$0.80` budget.
- `lab/qualification/u8b_gate2_execution.py` pins the Tinker tariffs at `$0.22000000` prefill and `$0.67000000` sample per million tokens; `lab/openmodel_driver.py` rejects a sample when prompt length plus 2,048 sampled tokens would exceed the 65,536-token context limit, establishing the 63,488-token maximum prefill used in the cap.
- `lab/qualification/u8b_gate2_successor_runtime.py`, `lab/qualification/u8b_gate2_successor.py`, `lab/qualification/outcomes.py`, and `lab/trace.py` provide the existing journal, selection, typed-outcome, and strict-normalization patterns.

---

## Planning Contract

### Product Contract preservation

The parent Product Contract is unchanged. This append-only plan replaces only the terminal Gate 2 execution/corpus protocol and preserves its fixed-population, typed-outcome, fail-closed, and exact-claim requirements.

### Key Technical Decisions

- KTD1. **Separate the primary estimand from corpus admission.** All 162 primary positions define the intention-to-treat result; corpus admission is a derived predicate and never an evaluation exclusion. (session-settled: user-approved — chosen over conditioning the entire result on all 162 rows being corpus-admissible: ordinary model failures must remain visible without conflating evaluation and training-data quality)
- KTD2. **Use family-specific P99 budgets plus a 10% margin.** Nearest-rank P99, decimal multiplication, and upward cent rounding yield `$0.69` for covoting and `$0.80` for pairwise; 5 of 774 pinned comparable successes exceed those budgets, so the residual tail is an explicit part of the controlled-exhaustion estimand. (session-settled: user-approved — chosen over the universal `$0.40000000` teacher cap: pinned evidence shows the universal cap changes ordinary successful episodes into budget failures at an unacceptable rate)
- KTD3. **Freeze reserves prospectively but authorize them separately.** The primary freeze binds the reserve order, while any outcome-dependent corpus-fill calls require a later reserve proposal and matching grant and cannot support the primary claim. (session-settled: user-approved — chosen over replacing failed rows inside the primary run: adaptive production may repair corpus quantity but may not rewrite a scientific denominator)
- KTD4. **Make every provider-touching apparatus incident terminal.** No journal resume, hidden retry, or same-grant restart is permitted after provider activity. (session-settled: user-approved — chosen over prefix resumption after an apparatus repair: a second dispatch could duplicate spend or selectively expose replacements)
- KTD5. **Build V2 beside the historical protocol.** New modules and artifact paths own V2 behavior; historical modules remain readable evidence and are not retrofitted into a new authority. (session-settled: user-approved — chosen over editing the failed authority and journal in place: append-only lineage is required for auditability)
- KTD6. **Maintain three accounting ledgers.** Raw billed cash, conservative experiment debit, and diagnostic token-priced usage have independent provenance and totals; only the proposal/grant-defined conservative debit controls the experiment cap. (session-settled: user-approved — chosen over substituting token-priced diagnostics for cash or budget accounting: the three quantities answer different questions)
- KTD7. **Retire every exposed position-0 identity.** Both the original and successor candidates are barred from the primary and reserve universes, and the new replacement is selected without outcomes. (session-settled: user-approved — chosen over reusing the diagnostically reconstructed successor episode: observed identities cannot become fresh evaluation evidence)
- KTD8. **Permit completion claims, not admitted-subset performance claims.** The primary closure may state schedule completion and full typed-outcome counts; the corpus closure may state provenance and row count; neither may treat admitted rows as a representative evaluation subset.
- KTD9. **Debit full Claude reservations when billed cash is unavailable.** A valid subscription receipt releases accounting uncertainty but does not manufacture a cash price; the full family reservation remains the conservative experiment debit while token-based usage stays diagnostic.
- KTD10. **Reject underfunded proposals instead of relying on mid-schedule stopping.** The global cap covers every call the proposal could dispatch, so spend exhaustion cannot create unexecuted primary positions.
- KTD11. **Separate the committed execution proposal from the user grant.** The proposal freezes schedule, transmissions, and cap with execution disabled; a later append-only grant quotes its digest and records the user's exact authorization, so the protocol can be reviewed before permission exists.
- KTD12. **Cap Tinker at its frozen structural maximum.** Each of 34 self-distill positions reserves at most 20 turns, each turn reserves at most 63,488 prefill tokens and 2,048 sampled tokens at the pinned tariffs, yielding `$10.43087360` total and an exact `$104.83087360` primary experiment-debit cap. This intentionally bounds conservative debit rather than predicting realized usage or provider-billed cash.

### High-Level Technical Design

#### Primary result and corpus data flow

```mermaid
flowchart TB
  A["Committed V2 protocol"] --> B["Frozen 162-position primary schedule"]
  A --> C["Frozen dormant reserve order"]
  B --> D["Typed primary episodes"]
  D --> E["Complete intention-to-treat closure"]
  D --> F["Corpus admission predicate"]
  F --> G{"162 admitted rows?"}
  G -->|yes| H["Authenticated final corpus"]
  G -->|no| I["Partial diagnostic corpus and shortfall"]
  C --> J["Separately authorized reserve prefix"]
  I --> J
  J --> K["Reserve attempt ledger"]
  K --> L{"Target reached within prefix?"}
  L -->|yes| H
  L -->|no| M["Visible corpus shortfall; no training corpus"]
```

The primary closure is complete only across its fixed schedule. Corpus production may consume a precommitted reserve order later, but the reserve branch never feeds back into primary outcomes or denominators.

#### One-shot execution state machine

```mermaid
stateDiagram-v2
  [*] --> Draft
  Draft --> Preflighted: local evidence and fixtures authenticate
  Preflighted --> ProposalFrozen: implementation, proposal, and freeze commits ordered
  ProposalFrozen --> GrantFrozen: fresh user authorization is bound append-only
  GrantFrozen --> Running: provider guard authenticates proposal and grant
  Running --> Complete: all authorized positions close
  Running --> TerminalIncident: apparatus failure or unresolved provider disposition
  Complete --> [*]
  TerminalIncident --> [*]
```

There is no transition from `TerminalIncident` to `Running`. A later attempt requires a new run identity, a new proposal and grant, fresh containment of every newly exposed identity, and fresh authorization.

#### Accounting and cap gate

```mermaid
flowchart TB
  A["Pinned historical cost distributions"] --> B["Family episode budgets"]
  C["Frozen Tinker token bounds and tariffs"] --> D["Per-position Tinker maxima"]
  E["Retained historical liabilities"] --> F["Cumulative proposal requirement"]
  B --> F
  D --> F
  F --> G{"Proposed hard cap covers every authorized reservation?"}
  G -->|no| H["Refuse proposal creation"]
  G -->|yes| I["Allow proposal to be frozen"]
  I --> J["Reserve before each provider boundary"]
  J --> K["Durable raw receipt"]
  K --> L["Provider-billed cash ledger"]
  K --> M["Conservative experiment-debit ledger"]
  K --> N["Diagnostic token-priced ledger"]
```

The proposal/grant cap governs conservative experiment debit. For the primary schedule it is exactly `$104.83087360`. Billed cash and diagnostic usage remain separately reportable and cannot silently change the cap semantics after execution begins; the cap is not represented as a provider-billed-cash guarantee.

### Dependency and sequencing model

```mermaid
flowchart TB
  U1["U1 Protocol and cost evidence"] --> U2["U2 Identity and reserve freeze"]
  U1 --> U3["U3 One-shot runtime and accounting"]
  U2 --> U3
  U3 --> U4["U4 Closure and corpus derivation"]
  U2 --> U4
  U1 --> U5["U5 Proposal, grant, and provider guard"]
  U2 --> U5
  U3 --> U5
  U4 --> U6["U6 Portable verification and append-only materialization"]
  U5 --> U6
```

U1-U5 plus U6's portable reconstruction test harness are implementation work and must be committed with their tests before U6 writes any canonical protocol, proposal, or freeze artifact. U6 remains local and stops after proving the clean authorization boundary.

### System-Wide Impact

- **Qualification governance:** The parent rule that expected populations and exclusions come from one committed specification becomes concrete for corpus-producing runs.
- **Accounting:** Existing Gate 2 summaries that expose one `actual_cost_usd` value are insufficient for V2; downstream verifiers must require the three-field accounting contract.
- **Training admission:** A complete primary run no longer implies a complete corpus. Training entrypoints must require the final corpus manifest rather than infer readiness from run completion.
- **Historical auditability:** V2 changes may add a solver factory in `lab/solvers.py`, but historical authority loaders and artifacts remain unchanged; historical verification continues through committed bytes and terminal closure records.
- **External systems:** Anthropic and Tinker integrations are affected only after a later execution proposal is explicitly approved and its matching grant is committed. Implementation and tests use saved fixtures and local fakes.

### Risks and Mitigations

- **Historical distribution drift:** P99 budgets define the V2 resource-policy estimand rather than promising future success. Pin source bytes, record the exceedance count, and require a new protocol version if evidence or policy changes.
- **Subscription accounting ambiguity:** The SDK may omit billed cash while providing usage. Preserve raw receipts, mark cash unavailable, debit the full reservation, and retain diagnostic tariff calculations separately.
- **Opaque SDK transport behavior:** Application retries remain zero, SDK bytes are proposal-bound, and any provider-touching ambiguity closes the run terminally.
- **Credential leakage into durable evidence:** Resolve credentials only after the provider guard, prohibit credential-shaped schema fields and environment snapshots, reuse bounded `_safe_err` redaction for persisted exceptions, and scan every generated artifact and captured log for exact sentinel values.
- **Outcome-conditioned corpus production:** Freeze the reserve order before outcomes, isolate reserve proposals, grants, and claims, and report every attempt and unused suffix.
- **Primary cap magnitude:** The exact `$104.83087360` primary experiment-debit cap necessarily exceeds the failed `$60` ceiling. Proposal creation exposes the full amount and stops if the user declines it; schedule truncation is not an alternative, and provider-billed cash remains a separate accounting basis rather than an implied cash guarantee.
- **Shared-solver regression:** Add the new factory without changing existing Gate 2 factory semantics and rerun historical factory, SDK-shape, trace, and SFT-export tests.
- **Artifact publication after failed verification:** Build closures and corpus outputs in memory or temporary paths, verify independently, then publish atomically only after exact reconstruction succeeds.

### Documentation and Operational Notes

- The V2 design document must state the primary and corpus claim text, the three accounting bases, the P99 calculation, and the one-shot terminal rule in plain language.
- The primary proposal and grant must list every transmitted field category and the exact cumulative cap. A reserve proposal and grant must separately list its maximum prefix and incremental cap.
- Proposal/grant writers never accept provider credentials, runtime logs never dump the process environment, and persisted provider exceptions use the existing bounded redaction pattern.
- The operator output must make `COMPLETE/PRIMARY`, `COMPLETE/CORPUS`, `COMPLETE/CORPUS_SHORTFALL`, and `TERMINAL/APPARATUS_FAILURE` visibly distinct.
- Unrelated untracked artifacts under `.review-artifacts/`, `docs/reviews/`, `lab/qualification/artifacts/`, `lab/qualification/portable/u8b_checkpoint_selection_v1.zip`, and `lab/qualification/specs/u8b_checkpoint_selection_finalized.json` remain user-owned and outside staging scope.

---

## Implementation Units

### U1. Freeze the V2 protocol and cost-feasibility contract

- **Goal:** Define one canonical local protocol for denominator ownership, corpus admission, cost derivation, accounting, claims, and terminal states.
- **Requirements:** R4-R10, R15-R23, R26; F1; AE1, AE3, AE6-AE8, AE10; KTD1, KTD2, KTD6, KTD8-KTD10, KTD12.
- **Dependencies:** None.
- **Files:** Create `lab/qualification/u8b_gate2_v2_protocol.py` and `tests/test_lab/test_qualification_u8b_gate2_v2_protocol.py`; reuse evidence readers from `lab/qualification/u8b_gate2_feasibility.py`; extend `tests/test_lab/test_qualification_u8b_gate2_feasibility.py` only for compatibility guards.
- **Approach:** Add canonical models for the fixed-schedule estimand, corpus-admission contract, licensed claims, family resource policies, three-basis accounting, and terminal run states. Recompute nearest-rank P99 from the two source-hash-pinned historical files, apply a decimal `1.10` margin, round upward to cents, and validate the exact `$0.69`, `$0.80`, and `$93.60` results. Recompute the 63,488-token maximum prefill and `$10.43087360` primary Tinker maximum from the frozen context, sample, turn, position, and tariff values, then validate the exact `$104.83087360` cumulative cap. Make the protocol builder accept no execution proposal, grant, or provider credentials.
- **Patterns to follow:** `TeacherBudgetFeasibility` in `lab/qualification/u8b_gate2_feasibility.py`, canonical digest validation in `lab/qualification/models.py`, and typed outcome ownership in `lab/qualification/outcomes.py`.
- **Test scenarios:** Reproduce both source hashes and exact quantiles; reject changed bytes, empty or non-success evidence, non-finite cost, wrong quantile rule, binary-float rounding, margin drift, and family collapse; reproduce 63,488 maximum prefill, `$0.01533952` per-turn Tinker reservation, `$10.43087360` primary Tinker maximum, and `$104.83087360` cumulative cap; reject context/sample/turn/position/tariff drift; prove budget exhaustion maps to model-owned controlled exhaustion; prove apparatus kinds cannot become intention-to-treat rows; prove claim text rejects admitted-subset generalization; prove accounting bases cannot alias or substitute one another.
- **Verification:** Two independent builds produce byte-identical protocol records, and every mutation of evidence, formula, rounding, outcome ownership, or accounting basis fails closed.

### U2. Freeze fresh primary and reserve identities without outcomes

- **Goal:** Produce a 162-position primary schedule and dormant reserve order that exclude both exposed identities and preserve all prospective overlap rules.
- **Requirements:** R1-R4, R11-R13, R24; F2; AE3, AE4, AE9; KTD3, KTD5, KTD7.
- **Dependencies:** U1 protocol identities and resource-policy fields.
- **Files:** Create `lab/qualification/u8b_gate2_v2_selection.py` and `tests/test_lab/test_qualification_u8b_gate2_v2_selection.py`; reuse `lab/qualification/u8b_selection_algorithm.py` and the frozen candidate evidence inside the existing Gate 1 archives; use `lab/qualification/u8b_gate2_successor.py` as a pattern without modifying it.
- **Approach:** Rebuild the complete eligible universe from committed evidence; construct exposure indexes from all retained primary identities; hard-exclude both exposed candidate IDs; choose the strict deterministic minimum for the fresh position-0 replacement; then order every remaining eligible reserve candidate deterministically while applying candidate, member, normalized-prompt, semantic-tuple, pair-bound-gold, ambiguity, fictional-component, task-event, and refusal-target exclusions. Bind primary and reserve digests separately so freezing a reserve order does not authorize it.
- **Patterns to follow:** `build_successor_selection` and `ExposureIndex`, with the stricter two-identity retirement set and separate primary/reserve roles.
- **Test scenarios:** Exact primary length and stratum counts; both retired identities rejected from each role; deterministic fresh replacement and reserve order; outcome fields absent from selection inputs; reordered source bytes with canonical-equivalent candidates; duplicate identity; each overlap dimension mutated individually; reserve candidate overlapping primary or earlier reserve exposure; schedule and reserve digest sensitivity.
- **Verification:** Independent reconstruction yields the same primary and reserve bytes, every identity has one role, and no observed outcome or terminal-run artifact is reachable from the selection dependency closure.

### U3. Implement the one-shot V2 runtime and three-basis accounting

- **Goal:** Execute a future authorized primary or reserve schedule with durable reservations, complete model-outcome recording, and terminal apparatus handling.
- **Requirements:** R5-R8, R18-R22, R24-R26, R28-R30; F3, F5; AE1, AE2, AE7, AE10-AE13; KTD1, KTD2, KTD4-KTD6, KTD9-KTD10.
- **Dependencies:** U1 protocol and U2 schedule roles.
- **Files:** Create `lab/qualification/u8b_gate2_v2_runtime.py` and `tests/test_lab/test_qualification_u8b_gate2_v2_runtime.py`; modify `lab/solvers.py` and `tests/test_lab/test_agent_sdk_backend.py` for a private V2 teacher factory; extend `tests/test_lab/test_trace.py` and `tests/test_lab/test_sft_exporter.py` with the saved provider-native fixture.
- **Approach:** Add a new run namespace and hash-chained journal whose reservation, dispatch, raw episode, billed-cash receipt, conservative debit, diagnostic usage, typed outcome, regrade, incident, and completion events are independently replayable. Continue the primary loop after model-owned failures, but stop on every apparatus owner. A primary run may start only once; a reserve run consumes only its proposal/grant's deterministic prefix and stops early at the corpus target. Resolve provider credentials only inside post-guard provider construction, forbid environment snapshots and credential fields in durable models, and route persisted exception text through `_safe_err`. Reuse strict `normalize_tool_result_content` and retain provider-native payloads separately without retaining transport credentials or authorization headers.
- **Execution note:** Begin with characterization tests for the existing spend/journal and saved SDK-shape behavior before adding V2 event types.
- **Patterns to follow:** `Gate2Journal`, `Gate2SpendController`, `_persist_teacher_episode_before_receipt`, the Tinker receipt replay path, `classify_episode_outcome`, the repaired solver capture boundary, `_safe_err`, and the Claude subscription credential-isolation checks in `lab/solvers.py`.
- **Test scenarios:** Primary model success, wrong answer, refusal, malformation, timeout, max turns, max budget, and context exhaustion all produce durable denominator rows; tool, evaluator, mapper, persistence, model-drift, provider-infrastructure, receipt, and unknown subtype produce terminal incidents; crash after each journal event; unresolved dispatch; duplicate invocation; subscription response with no cash total; known cash total; missing usage; reservation overrun; diagnostic cost above or below debit; exact string/null/list-of-text-block fixture; malformed/mixed-media fixture; reserve target reached early; reserve prefix exhausted; credentials absent before a denied provider construction; sentinel API key and bearer token injected into environment and exception paths; bounded redaction in persisted errors; exact-sentinel absence across journals, receipts, captured logs, closures, manifests, and portable bytes; provider-call counters remain zero under every local test.
- **Verification:** Journal replay reconstructs all three accounting totals and every typed outcome exactly, model failures never stop the primary loop, apparatus failures always stop it, and a terminal journal cannot dispatch again.

### U4. Separate primary closure, corpus admission, and reserve closure

- **Goal:** Publish a complete primary result independently of corpus quantity and emit a training corpus only after 162 rows satisfy the frozen admission contract.
- **Requirements:** R7-R14, R20, R22, R24; F3-F5; AE1-AE5, AE7; KTD1, KTD3, KTD6, KTD8.
- **Dependencies:** U2 identity roles and U3 durable episodes, receipts, outcomes, and regrades.
- **Files:** Create `lab/qualification/u8b_gate2_v2_closure.py` and `tests/test_lab/test_qualification_u8b_gate2_v2_closure.py`; reuse rendering and leak scans from `lab/experiments/sft_corpus.py`; use `lab/qualification/u8b_gate2_successor_runtime.py` closure verification as a historical pattern without publishing to its paths.
- **Approach:** Build separate content-addressed primary-result, corpus-admission, and optional reserve-run records. Primary verification requires 162 exact positions and reports the full outcome distribution. Corpus derivation emits admitted and rejected manifests plus shortfall, with partial corpus bytes marked diagnostic and training-ineligible. Final assembly concatenates exactly 162 authenticated admitted rows in primary-then-reserve admission order only after independent closure verification succeeds.
- **Patterns to follow:** In-memory closure construction, independent `verify_gate2_closure`, input-side gold-leak scanning, canonical corpus rendering, and publish-after-verify atomic writes.
- **Test scenarios:** Complete primary with 162 admissions; complete primary with one or many model failures; apparatus incident prevents primary closure; partial corpus cannot be opened by the trainer; reserve attempts reach target; reserve prefix exhausts; duplicate or reordered admission; reserve row enters primary claim; admission predicate mutation; leaked gold; malformed message stream; token headroom breach; closure or artifact tampering; publication failure leaves no canonical partial outputs.
- **Verification:** The same primary closure is produced regardless of whether reserve production later occurs, partial artifacts cannot satisfy training admission, and final corpus bytes reconstruct solely from authenticated admitted rows.

### U5. Bind implementation, budgets, schedules, and transmission in proposals and grants

- **Goal:** Make underfunding, stale code, unauthorized reserve use, and provider access before an exact append-only user grant mechanically impossible.
- **Requirements:** R15-R30; F1-F3, F5; AE6-AE13; KTD2-KTD7, KTD9-KTD12.
- **Dependencies:** U1 protocol, U2 freezes, U3 runtime dependency closure, and U4 closure schemas.
- **Files:** Create `lab/qualification/u8b_gate2_v2_execution.py` and `tests/test_lab/test_qualification_u8b_gate2_v2_execution.py`; add future canonical destinations under `lab/qualification/specs/` and `lab/qualification/portable/`; reuse ancestry and runtime-distribution guards from `lab/qualification/u8b_gate2_successor_execution.py` without altering its loader.
- **Approach:** Define distinct primary and reserve execution-proposal schemas plus a shared append-only execution-grant schema. The primary proposal binds the 162-position schedule, dormant reserve-order digest, family budgets, exact 63,488-token maximum prefill, `$10.43087360` Tinker maximum, retained `$0.80000000` liability, exact `$104.83087360` primary cap, implementation commit, installed runtime bytes, and transmission categories. A reserve proposal additionally binds the completed primary closure, exact maximum reserve prefix, already consumed debit, incremental cap, and corpus-only claim. Proposal/grant schemas reject provider-credential and authorization-header fields; writers require committed inputs and carry no provider secret. The provider guard requires a later committed grant whose proposal digest, schedule digest, transmission scope, cap, and proposal kind match exactly, and only then may the provider constructor resolve process-environment or SDK-managed credentials.
- **Patterns to follow:** Implementation-commit discovery, strict ancestor checks, canonical authority validation, clean tracked-worktree enforcement, and `Gate2ProviderGuard` revalidation.
- **Test scenarios:** Cap one cent below `$104.83087360`; wrong family budget; Tinker context, sample, turn, position, tariff, or maximum omitted; retained liability omitted; reserve prefix outside frozen order; reserve proposal without valid primary closure; implementation and proposal on the same commit; proposal-grant commit inversion; grant quoting a different proposal, schedule, transmission scope, cap, or proposal kind; credential-shaped proposal or grant field; credential resolution attempted before the guard; exact sentinel present in serialized bytes or captured logs; uncommitted or modified runtime path; wrong provider distribution; untracked runtime injection; unrelated untracked data; absent grant; historical authority loader remains unchanged.
- **Verification:** Every denial occurs before provider construction or spend mutation, proposal builds are deterministic without permission-bearing fields, and only an exact later grant can open the provider boundary.

### U6. Prove portable reconstruction and materialize append-only proposal artifacts

- **Goal:** Complete the local design boundary by proving clean reconstruction, committing implementation first, and only then producing the exact proposal package to present for authorization.
- **Requirements:** R1-R3, R19, R23-R30; F1-F2; AE6, AE8-AE13; KTD4-KTD7, KTD10-KTD12.
- **Dependencies:** U1-U5 complete and committed.
- **Files:** Create `tests/test_lab/test_qualification_u8b_gate2_v2_portable.py`; after the implementation commit, materialize `lab/qualification/specs/u8b_gate2_v2_protocol.json`, `lab/qualification/specs/u8b_gate2_v2_primary_identity_freeze.json`, `lab/qualification/specs/u8b_gate2_v2_primary_execution_proposal.json`, and `lab/qualification/portable/u8b_gate2_v2_primary_identity_freeze.zip`; reserve `lab/qualification/specs/u8b_gate2_v2_primary_execution_grant.json` for the later post-authorization record; write the matching append-only design/proposal narrative under `docs/plans/`.
- **Approach:** First add, run, and commit the portable reconstruction test harness as the final implementation commit. Only then rebuild the protocol, primary schedule, reserve order, cost arithmetic, proposal, and portable archive twice from that clean committed boundary and compare canonical bytes. Commit the protocol, proposal, and freeze artifacts after the implementation commit, verify strict ancestry and current tracked cleanliness, then stop with the exact schedule counts, transmission scope, family budgets, `$10.43087360` Tinker maximum, retained liability, and `$104.83087360` cumulative experiment-debit cap ready for user review. Do not create the execution grant during this unit.
- **Execution note:** This unit is local-only release preparation; it must end before an execution grant exists.
- **Patterns to follow:** Append-only proposal/freeze ordering adapted from `lab/qualification/u8b_gate2_successor.py`, portable archive verification, and zero-provider-call status records.
- **Test scenarios:** Two clean rebuilds; changed source, cost, selection, policy, proposal, archive, runtime, or ancestry byte; missing retired-identity proof; dirty tracked file; implementation-proposal commit inversion; grant path present prematurely; divergent existing destination; exact credential sentinel in any generated file or captured output; provider/model/training monkeypatch counters; accidental staging of user-owned untracked artifacts.
- **Verification:** The committed package independently reproduces every bound identity and amount, reports zero provider calls and zero new external cost, and leaves fresh exact user authorization as the only remaining execution gate.

---

## Verification Contract

### Focused behavioral gates

| Gate | Applies to | Required evidence |
|---|---|---|
| Protocol and cost arithmetic | U1 | Exact P99, margin, cent rounding, source hashes, family budgets, and primary teacher total |
| Identity containment | U2 | Both exposed IDs absent, deterministic fresh replacement, stable reserve order, complete overlap mutation coverage |
| Typed runtime and accounting | U3 | Model failures continue, apparatus incidents stop, three totals replay exactly, terminal journals never resume |
| Closure and corpus separation | U4 | Primary bytes independent of reserve activity, partial corpus training-denied, final corpus exact and tamper-evident |
| Proposal, grant, and provider guard | U5 | Underfunded or stale proposals and mismatched or absent grants fail before provider construction |
| Portable clean-boundary rebuild | U6 | Two byte-identical builds, strict commit ancestry, zero external-call counters, no unrelated staged artifacts |

### Required commands

```powershell
.venv\Scripts\python.exe -m pytest tests/test_lab/test_qualification_u8b_gate2_v2_protocol.py tests/test_lab/test_qualification_u8b_gate2_v2_selection.py tests/test_lab/test_qualification_u8b_gate2_v2_runtime.py tests/test_lab/test_qualification_u8b_gate2_v2_closure.py tests/test_lab/test_qualification_u8b_gate2_v2_execution.py tests/test_lab/test_qualification_u8b_gate2_v2_portable.py -q
.venv\Scripts\python.exe -m pytest tests/test_lab/test_trace.py tests/test_lab/test_agent_sdk_backend.py tests/test_lab/test_sft_exporter.py tests/test_lab/test_qualification_outcomes.py -q
.venv\Scripts\python.exe -m pytest tests/test_lab/test_qualification_u8b_gate2_runtime.py tests/test_lab/test_qualification_u8b_gate2_successor_runtime.py tests/test_lab/test_qualification_u8b_gate2_execution.py tests/test_lab/test_qualification_u8b_gate2_successor_execution.py tests/test_lab/test_qualification_u8b_gate2_incident_closure.py tests/test_lab/test_qualification_u8b_gate2_feasibility.py -q
.venv\Scripts\ruff.exe check lab/qualification/u8b_gate2_v2_protocol.py lab/qualification/u8b_gate2_v2_selection.py lab/qualification/u8b_gate2_v2_runtime.py lab/qualification/u8b_gate2_v2_closure.py lab/qualification/u8b_gate2_v2_execution.py tests/test_lab/test_qualification_u8b_gate2_v2_*.py
.venv\Scripts\ruff.exe format --check lab/qualification/u8b_gate2_v2_protocol.py lab/qualification/u8b_gate2_v2_selection.py lab/qualification/u8b_gate2_v2_runtime.py lab/qualification/u8b_gate2_v2_closure.py lab/qualification/u8b_gate2_v2_execution.py tests/test_lab/test_qualification_u8b_gate2_v2_*.py
```

### Review gates

- Inspect every outcome code and prove it has exactly one model-owned or apparatus-owned disposition.
- Recompute the quantiles and global-cap arithmetic independently from the implementation path.
- Compare primary-result and corpus manifests to prove no admitted-subset statistic is licensed as a primary claim.
- Review every restart edge after reservation, dispatch, raw episode, receipt, regrade, closure, and publication.
- Verify historical authority, journal, and failure-record bytes are unchanged and still attributable to their original commits.
- Confirm the final diff contains no provider credentials, provider calls, generated runtime data, or user-owned untracked artifacts.
- Seed exact credential and bearer-token sentinels into local environment and fake exception paths, then scan every durable artifact and captured log to prove neither value survives.

---

## Definition of Done

- The complete Product Contract requirements and acceptance examples are implemented with stable, canonical V2 schemas and tests.
- Pinned historical evidence reproduces `$0.69` covoting, `$0.80` pairwise, and `$93.60` primary teacher reservation using exact decimal arithmetic; frozen Tinker bounds reproduce `$10.43087360` and the exact `$104.83087360` primary experiment-debit cap.
- The primary result always covers exactly 162 typed model outcomes or closes terminally on an apparatus incident; corpus admission never changes that denominator.
- The dormant reserve order is outcome-blind, excludes both exposed identities, and cannot execute without a separate committed corpus-production proposal and matching grant.
- Provider-billed cash, conservative experiment debit, and diagnostic token-priced usage replay independently from raw journal evidence.
- Saved SDK-valid tool-result fixtures traverse capture, canonicalization, replay, and SFT export exactly; malformed or lossy shapes fail locally.
- Primary, partial-corpus, reserve, and final-corpus closures verify independently and publish only after exact reconstruction succeeds.
- All focused, adjacent-regression, historical Gate 2, lint, formatting, and portable-rebuild gates pass.
- Implementation is committed before append-only protocol, execution-proposal, and freeze artifacts; a later execution grant must strictly descend from and exactly bind that proposal.
- Provider credentials resolve only after the guard and remain absent from proposals, grants, journals, episodes, receipts, logs, closures, manifests, and portable archives; persisted exception text is bounded and redacted.
- No Anthropic, Tinker, model, training, Round 6, or U8C call occurs, and no new external cost is incurred.
- The final proposal package exposes the exact primary schedule, dormant reserve digest, transmission scope, family budgets, Tinker maxima, retained liability, and cumulative cap, then stops before creating the fresh user-authorization grant.
- Experimental, superseded, or dead-end V2 code is removed before the implementation commit, and unrelated user-owned files remain untouched and unstaged.
