# U8B Gate 2 two-provider operational smoke proposal V1

Status: **PROPOSED / NOT AUTHORIZED / ZERO PROVIDER CALLS / ZERO SPEND**

Implementation foundation: `4d925181d2c280714f19fe5b16661d0d0e972802`

Failed V4 closure: `lab/qualification/runs/u8b_gate2_v2_primary/failure_closure.json`

## Purpose

This is an operability diagnostic only. It is not an evaluation, calibration,
candidate-selection, corpus-construction, training, certification, or Round 6 run. Its only
question is whether one Claude episode and one Tinker episode can cross the live provider,
frozen-tool, accounting, schema validation, secret scanning, raw persistence, and hash-chained
journal boundaries without an apparatus failure.

The two diagnostic records and all outputs are permanently excluded from every development,
evaluation, training, reserve, candidate-selection, statistical-analysis, and scientific-claim
universe. They have no gold answers, receive no correctness or grounding grade, cannot be corpus
admitted, and cannot be used to select or alter a model, prompt, predicate, or Round 6 design.

## Exact diagnostic schedule

The schedule contains exactly two positions in this order. No retry, resume, replacement,
fallback, or additional position is permitted.

### Position 0 — Claude transport diagnostic

- Diagnostic identity: `u8b-gate2-smoke-v1-claude`
- Provider route: Anthropic Claude Agent SDK
- Model: `claude-sonnet-4-6`; no fallback or substitution
- Maximum turns: 2
- Conservative episode debit: `$0.69000000`
- Frozen legislative tool: exactly one `find_people` call with
  `{"name":"Operational Smoke Nonmember","congress":"118","chamber":"house"}`
- Prompt: `Operational transport diagnostic; not a research or evaluation task. Call
  find_people exactly once with the supplied arguments, observe the result, then finish with
  the literal marker U8B_SMOKE_CLAUDE_COMPLETE. Do not infer or report any legislative fact.`
- Success is operational only: one provider return, the expected frozen-tool observation,
  validated Claude credential-audit fields, durable raw output and accounting evidence, and a
  completed journal record. The marker is not graded.

### Position 1 — Tinker transport diagnostic

- Diagnostic identity: `u8b-gate2-smoke-v1-tinker`
- Provider route: Thinking Machines Tinker sampling
- Base model: `Qwen/Qwen3.5-4B`
- Adapter: `r4sft0-ep2`
- Renderer: `qwen3_5_disable_thinking`
- Decoding: temperature `0.7`, top-p `0.95`, provider seed absent, no fallback or substitution
- Maximum turns: 2; maximum sampled tokens per turn: 2,048
- Conservative per-turn maximum: `$0.02300928`
- Conservative episode debit: `$0.04601856`
- Frozen legislative tool: exactly one `get_vote_event` call with
  `{"vote_event_id":"u8b-operational-smoke-no-such-event"}`
- Prompt: `Operational transport diagnostic; not a research or evaluation task. Call
  get_vote_event exactly once with the supplied argument, observe the result, then finish with
  the literal marker U8B_SMOKE_TINKER_COMPLETE. Do not infer or report any legislative fact.`
- Success is operational only: one completed episode, the expected frozen-tool observation,
  durable raw output and accounting evidence, and a completed journal record. The marker is not
  graded.

## Exact accounting and stop rules

- New diagnostic hard cap: `$0.73601856` (`$0.69000000 + $0.04601856`).
- Previously retained experiment liability: `$1.49000000`, disclosed separately and not charged
  again to the diagnostic cap.
- Cumulative conservative exposure if this smoke is later granted and fully debited:
  `$2.22601856`.
- Any preflight difference, unexpected tool call, unsafe audit value, secret-like payload,
  persistence failure, missing accounting evidence, provider error, or downstream apparatus
  error terminates the smoke immediately. No retry or resume is allowed.
- Position 1 is not dispatched if position 0 terminates abnormally.
- Raw captures and the journal are diagnostic evidence only. No corpus, regrade, scientific
  closure, or certification artifact may be produced.

## Boundary reuse and implementation constraint

The eventual smoke executor must call the same production provider factories, frozen tool
dispatcher, `_V4LiveAccounting`, `RawEpisodeCapture`, path-aware raw secret scanner,
`_persist_raw`, journal-safe receipt conversion, durable-evidence failure path, and
`Gate2V2Journal` used by the repaired Gate 2 production kernel. It may contain only the minimal
two-position diagnostic adapter needed to supply these non-study prompts. It must not fork or
reimplement those boundaries, alter the scientific 162-position schedule, or create a general
smoke framework.

Before any execution grant can be created, that adapter must be implemented locally, tested with
the outer provider transports mocked, committed, and bound by an append-only execution-ready
successor to this proposal. That successor may narrow this proposal but may not enlarge its two
positions, transmission categories, caps, models, tools, or permissions.

## Permissions not granted

This proposal authorizes nothing. In particular, it does not authorize provider contact, spend,
credential resolution, execution, the failed V4 run, the 162-position scientific successor,
training, reserve production, Round 6, U8C, model selection, or publication. No execution grant
exists. Explicit user review is required before implementing and binding the two-position live
adapter, and a later exact grant is required before either provider may be contacted.
