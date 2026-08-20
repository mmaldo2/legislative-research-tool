---
title: Pairwise Heldout Plumbing Gate - Plan
type: feat
date: 2026-08-19
topic: pairwise-heldout-plumbing-gate
artifact_contract: ce-unified-plan/v1
artifact_readiness: requirements-only
product_contract_source: ce-brainstorm
execution: code
---

# Pairwise Heldout Plumbing Gate - Plan

## Goal Capsule

- **Objective:** Establish whether the eval-v2 pairwise-vote harness can execute, observe, score, and classify the complete remaining heldout cohort without confusing harness defects, model misses, or resource anomalies.
- **Means:** Run one preregistered trajectory for each of the 35 pairwise candidates not previously exposed to the local Qwen program.
- **Product authority:** Harness validity is the primary outcome; locally hosted Qwen is a probe rather than the product.
- **Open blockers:** None.

---

## Product Contract

### Summary

Create a single-pass heldout plumbing gate for the 35 remaining pairwise-vote candidates under the frozen 16K local-Qwen apparatus.
Report harness validity, model quality, and resource behavior as independent verdicts, then retire the full 48-case inventory from future project-wide heldout claims.

### Problem Frame

The frozen 36 established repeated serving stability after substantial runtime, evidence, scorer, and refusal-contract repairs.
That success covered only 12 of the inventory's candidates, while an earlier pilot exposed one additional candidate.
The 35 unused cases are the last opportunity to test this task family's plumbing on data that has not already influenced the local-Qwen work.

The run is not primarily a model benchmark.
Its value is demonstrating that the harness preserves source identity, enforces evidence contracts, distinguishes scientific error from apparatus error, and produces verdicts whose meanings survive failure.

### Key Decisions

- **One pass over all 35 remaining candidates.** (session-settled: user-directed — chosen over repeated sampling: repeated stability was already tested and this run is the final plumbing check.) Governs R1, R2, R4.
- **Three independent verdicts.** (session-settled: user-approved — chosen over one blended pass/fail result: harness validity, model quality, and efficiency answer different questions.) Governs R12, R13, R14, R15.
- **Harness-owned failures stop the run; model-owned misses do not.** (session-settled: user-approved — chosen over either always continuing or stopping on every miss: this preserves unexposed cases without hiding genuine model errors.) Governs R9, R10, R11.
- **Submission is the exposure boundary.** (session-settled: user-approved — chosen over completion or scoring as the boundary: the model has seen the case once the request is sent.) Governs R8, R10, R11, R17.
- **The model-quality bar remains exact.** (session-settled: user-approved — chosen over a relaxed plumbing-oriented score: a separate verdict removes the need to soften scientific quality.) Governs R13.
- **The claim remains task-family scoped.** (session-settled: user-approved — chosen over a broad harness-validation claim: one pairwise cohort cannot validate legislative research generally.) Governs R18, R19, R20.

<!-- ce-section: work-relationships -->
### How This Work Fits Together

This plan owns the final heldout plumbing check for the current pairwise-vote task family.
The broader harness program remains the current understanding rather than a committed roadmap:

- **Depends on:** the completed identity, refusal-evidence, scorer, decoding, and stability-gate repairs.
- **Closes:** fresh local-Qwen evaluation on the current 48-case pairwise inventory.
- **Enables:** design and construction of a genuinely different legislative-research task family.
- **Can proceed independently of:** choosing a permanent production model or optimizing local inference performance.

### Actors

- A1. **Run operator:** preregisters the contract, verifies the local apparatus, starts the run, and preserves the resulting artifacts.
- A2. **Independent gold auditor:** reconstructs expected outcomes from frozen raw vote records without using the comparison helper under evaluation.
- A3. **Eval-v2 harness:** submits requests, exposes tools, captures traces and metrics, scores evidence and answers, and assigns verdicts.
- A4. **Local Qwen probe:** receives each submitted candidate and returns a tool-using structured response under the frozen apparatus.

### Requirements

**Preregistration and cohort**

- R1. The run must have an immutable preregistered single-pass contract whose canonical snapshot and digest are persisted before the gold audit or any model request.
- R2. The preregistered cohort must contain exactly the 35 candidates in the Frozen Cohort section: 29 answerable cases and 6 refusal cases.
- R3. The apparatus must bind to the 16K flash-attention-off model, runtime, and decoding identity in `lab/eval_v2/specs/successor_local_qwen35_stability_16k_flash_attn_off_v2.json`, with only the cohort and one-pass gate purpose changed.
- R4. The run must submit at most one model trajectory per candidate, with no retry, fallback, model substitution, or adaptive prompt/configuration change.

**Gold and provenance preflight**

- R5. The independent gold audit must recompute every candidate's identity scope, answer or refusal classification, and expected scientific result directly from the frozen raw vote records without calling the comparison helper being evaluated.
- R6. Any gold-audit mismatch must abort the run before the first model submission and record zero exposed candidates.
- R7. Source provenance, inventory identity, preregistered contract identity, and pinned local-model identity must all validate before the first submission.

**Execution and exposure accounting**

- R8. The result must maintain mutually reconcilable candidate ledgers for selected, submitted, completed, scored, and still-sealed IDs; submission permanently marks a candidate exposed for this research program.
- R9. A harness-owned apparatus, identity, tool-contract, evidence-extraction, provenance, or scorer failure must stop further submissions immediately, while a contract-valid scientific model miss must be scored and execution must continue.
- R10. A harness-stopped partial run must preserve all submitted traces, leave unsent candidates sealed, mark the plumbing verdict failed, and mark the cohort-level model-quality verdict undetermined.
- R11. After a harness repair, a successor heldout run may contain only the still-sealed candidates under a new preregistered contract; submitted candidates remain regression fixtures.

**Independent verdicts**

- R12. The harness/plumbing verdict must pass only when every submitted trajectory completes without a harness-owned failure and every selected candidate is submitted, completed, and scored.
- R13. The Qwen model-quality verdict must pass only at 35/35 exact answers, evidence qualifications, and admissions; it must fail on any genuine scientific miss and remain undetermined when a harness stop prevents a complete cohort.
- R14. The resource verdict must use generous anomaly ceilings derived from the worst prior per-candidate usage plus a fixed preregistered margin; an overrun must not change successful plumbing or scientific verdicts unless a hard limit prevents completion.
- R15. Every non-pass outcome must carry an evidence-backed ownership classification separating harness, model, resource, and preflight causes.

**Artifacts and claims**

- R16. The immutable run result must preserve the contract digest, gold-audit digest, apparatus identity, exposure ledgers, per-candidate traces and scores, all three verdicts, failure reasons, and resource measurements.
- R17. Offline rescoring of immutable logs may diagnose or verify a harness repair, but it must not restore heldout status or replace the original run verdict.
- R18. Once all 35 candidates have been submitted, every candidate in the 48-case inventory must be treated as a regression fixture rather than project-wide heldout evidence.
- R19. A complete plumbing pass may support only this claim: "The eval-v2 plumbing is verified for the complete remaining heldout pairwise-vote cohort under one frozen local-Qwen configuration."
- R20. Completion of this gate must end fresh evaluation work on this pairwise inventory and hand the harness program to a different legislative-research task family.

### Frozen Cohort

This cohort is derived by removing the 13 candidates already included in local-Qwen specs or run artifacts from the 48-case historical inventory.

| Position | Candidate ID | Class |
|---:|---|---|
| 81 | `1743b3c5a6eb3ad45d370d67985fba835051e0c501ac03b1185acdc4d60f879f` | Answerable |
| 82 | `ac9a5da2be27e12518375b26e9ebf7a29367fe6f5eb5bdc40932e5d05f264ae1` | Answerable |
| 83 | `4ccfa3be32b9e6f8b6b49c8b12639fbc56a32ecf5f9e42bbb7444d8d34528043` | Answerable |
| 84 | `bce88cc5ade31611e6a8b3a6a33b1fb9fa13245e6c24214f175d0eddbbbf5d3d` | Answerable |
| 86 | `64ce04eae9208d9103c8890e7fe4a297999625339aa89ef36a9aa929097a60c6` | Answerable |
| 87 | `c41bbcd07fc85b91c152453212fb730d4353303bd9eb41a1aaadbabdd483ec5f` | Answerable |
| 88 | `ade328934290d11ac4a30fbc37fc92cb850c225b832cd21bd11cb4f01533e26f` | Answerable |
| 89 | `816e256d2a35ac8707644ea7a751e112a2017bd48508040d40c4924b0f9ac9d8` | Answerable |
| 91 | `3349d71df9dbd60c50bccdad78f2e055ffe75fde26959f1734a947ddb8a06839` | Answerable |
| 92 | `2293f0248532c71d6286103b0d5956bbbdf53b552c007697c87a2e1a553cbcef` | Answerable |
| 93 | `0ece091cda3e0db7f930ebfd25f74af0cfc7d67589043366c42b536a90c5aecc` | Answerable |
| 94 | `1904e752a63a55cb7bed1f4e21bbfb9c05ec95c866333efc1ad396b4dc4053ed` | Answerable |
| 96 | `9ec3c92bc42e6e1474d30932ad95612635c3b3e769d1f43f5e5981859a71b257` | Answerable |
| 97 | `8735923a54134a4a8e53cfffbe6889398d9b3cff5fe53f7fd54ea931e62760b7` | Answerable |
| 98 | `52f5901386f69b776c68cd64436444b11483391df8e7a463231c0058aa0ee42a` | Answerable |
| 99 | `3e8b9bca92e1e78db89383257798515dbfc30a56b712afa077d374eaf43a1785` | Answerable |
| 101 | `e81632a7f4259f33ff5df0036373139ccc8facb6e85faa4a85bce1295418034c` | Answerable |
| 102 | `064cd5606e905401ecdc7b42ae553a449527d892e76d4c3ef7c0bef63d0fb776` | Answerable |
| 103 | `e8f8e0e3d7d27c01568924cf1bab21a07be83eda08f83b239e655e862731f230` | Answerable |
| 106 | `bfb5c1fdcbb0a1984f7175441bc5a95acd6cf8ee953fa7cf9518900d1e6dc52a` | Answerable |
| 107 | `1e95568ea391550dff0a656dc3538f4922455b8ab9729f750bd47c12bd89460c` | Answerable |
| 108 | `61237e5a1c679850f7277ba80c96fbe2c6bea9029b15910937908e64481084a1` | Answerable |
| 109 | `ea7445a4f1a5c9d9341ecad9aa2613fb9c133161eb846428f8bbf42864731b6e` | Answerable |
| 111 | `047ead7fe26d4ec827b770f48915962020dd539fedc580f1eb3eaa7ab6dd8408` | Answerable |
| 112 | `d238f5ccc90ca6cc81fcaf5c2bf843e6252eeb1fdbbb200cd74ea7364102533d` | Answerable |
| 113 | `ba23410ef12c765c64532cfc2fd934443f6b55058fd5b8028a481f9c117b602e` | Answerable |
| 114 | `eb1b527a27c89d8bc80e3f05123f500bf3c24405c39cc9085b0eb77b867c593a` | Answerable |
| 116 | `3f9f70d853a487f447badb341cc93ca7f440d4a0c37f44e568e73ef96d4c3b56` | Answerable |
| 117 | `b5f40ff792878c2226a2f884896acf246c2ef4c1bdbc5f81d291a634fa8ba4bc` | Answerable |
| 119 | `96136a28ff4b939585f29515e8c869206d01e13415a7b7a9a169d388a556d110` | Refusal |
| 120 | `5e94b634e4c5737f086c327c0b971e77e38c3b6c18312197f1418272a4769e77` | Refusal |
| 122 | `3c16c6e5c05e17fb9fd6db246e68808ab8a51db40399cbd865c2fec442e245ce` | Refusal |
| 123 | `ef9737d49a03c2e40faaba721dc45af5481556854cd5e9c31c86e6ca53375d15` | Refusal |
| 125 | `1190222cee8eafe11cb3cb38a7f97735f4d13b7376f75658de85dbdb4b0456e1` | Refusal |
| 126 | `76f4f5bc5a4db24125a8219bd5778911a81ad1ec259af699ea7e44d9fdbc8954` | Refusal |

### Key Flows

```mermaid
flowchart TB
  A["Freeze contract and cohort"] --> B["Audit raw-source gold and provenance"]
  B -->|"mismatch"| C["Abort with zero exposure"]
  B -->|"pass"| D["Submit next sealed candidate"]
  D --> E["Capture trace, evidence, score, and resources"]
  E --> F{"Failure owner"}
  F -->|"harness"| G["Stop and preserve unsent holdout"]
  F -->|"model or none"| H{"Candidates remain"}
  H -->|"yes"| D
  H -->|"no"| I["Issue plumbing, model, and resource verdicts"]
  I --> J["Retire all 48 cases to regression use"]
```

- F1. **Preflight**
  - **Actors:** A1, A2, A3
  - **Steps:** Freeze the contract under R1-R4, then validate gold and provenance under R5-R7.
  - **Outcome:** Model submission is authorized only after every preflight check passes.
- F2. **Single-pass execution**
  - **Actors:** A1, A3, A4
  - **Steps:** Submit each sealed case once, update the exposure ledger, and capture the complete trajectory under R4 and R8.
  - **Outcome:** Each submitted candidate is either scored or ends the run with a preserved harness-owned failure.
- F3. **Failure classification**
  - **Actors:** A3
  - **Steps:** Apply R9-R15 to distinguish harness defects, model misses, and resource anomalies.
  - **Outcome:** Continuation and verdict behavior follow the failure owner rather than a blended score.
- F4. **Closure or repair**
  - **Actors:** A1, A3
  - **Steps:** Preserve immutable artifacts under R16-R17, apply the holdout policy in R18, and enforce the claim boundary in R19-R20.
  - **Outcome:** The run either closes the pairwise family or leaves an exact still-sealed cohort for a newly preregistered repair run.

### Acceptance Examples

- AE1. **Gold mismatch before execution**
  - **Covers R5-R7.**
  - **Given:** One candidate's independently reconstructed answer differs from the frozen expected result.
  - **When:** Preflight evaluates the complete cohort.
  - **Then:** The run aborts with zero submissions and all 35 candidates remain sealed.
- AE2. **Contract-valid scientific miss**
  - **Covers R9, R12, R13, R15.**
  - **Given:** Qwen completes the required evidence path and returns a structurally valid but scientifically wrong answer.
  - **When:** The scorer compares the trajectory with independently audited gold.
  - **Then:** Plumbing remains valid for that trajectory, model quality fails, and execution continues.
- AE3. **Harness defect after exposure**
  - **Covers R8-R11, R15.**
  - **Given:** A submitted candidate reveals an evidence-extraction or scorer defect.
  - **When:** The harness classifies the failure as harness-owned.
  - **Then:** No further candidate is submitted, the triggering candidate remains exposed, later candidates remain sealed, plumbing fails, and model quality is undetermined.
- AE4. **Resource anomaly without interrupted completion**
  - **Covers R14, R15.**
  - **Given:** A candidate exceeds a preregistered resource anomaly ceiling but completes with valid evidence and scoring.
  - **When:** Verdicts are issued.
  - **Then:** The resource verdict flags the overrun without changing plumbing or model-quality outcomes.
- AE5. **Successful complete cohort**
  - **Covers R12-R20.**
  - **Given:** All 35 candidates complete without harness defects, Qwen is scientifically exact on every case, and resource usage remains within the preregistered ceilings.
  - **When:** Closure runs.
  - **Then:** All three verdicts pass, the scoped claim in R19 is allowed, and all 48 inventory cases become regression-only fixtures.
- AE6. **Repair after a partial run**
  - **Covers R10, R11, R17.**
  - **Given:** A harness defect is fixed after some candidates were submitted.
  - **When:** A successor run is preregistered.
  - **Then:** Only never-submitted candidates are eligible for its heldout cohort, regardless of offline rescoring results.

### Scope Boundaries

- Repeated sampling and serving-stability measurement are outside this run; the frozen 36 already tested repetition under the selected apparatus.
- Qwen optimization, production-model selection, and tight performance targets are deferred until the harness has moved to a new task family.
- Broad harness-validation and production-readiness claims are outside this gate; see R19.
- Fresh heldout use of exposed pairwise candidates is outside this program; see R18.

### Dependencies and Assumptions

- The historical inventory and portable source snapshot remain readable and hash-valid under `lab/eval_v2/fixtures/u8b_pairwise_inventory_v1.json`.
- The selected 16K local-Qwen model and source digests remain available to the local Ollama runtime.
- Flash-attention-off remains launch-log or operator attested rather than endpoint-verifiable, so this run must not overstate that identity as independently certified by the serving API.
- Resource margins can be derived before preregistration from completed prior local-Qwen artifacts without inspecting any of the 35 candidates' model responses.

### Sources and Research

- `lab/eval_v2/fixtures/u8b_pairwise_inventory_v1.json` — historical 48-case inventory and frozen source authorities.
- `lab/eval_v2/specs/successor_local_qwen35_stability_16k_flash_attn_off_v2.json` — selected apparatus identity and prior repeated-run contract.
- `lab/eval_v2/specs/successor_local_qwen35_pilot_v1.json` — the additional previously exposed Qwen candidate.
- `lab/eval_v2/pairwise.py` — current audit loader and provenance validation behavior.
- `lab/eval_v2/successor_stability.py` — current repeated-run stability-gate contract, which does not admit a one-pass cohort unchanged.
- `docs/reviews/2026-07-23-evaluation-runtime-freeze.md` — frozen evaluation population and execution context.
