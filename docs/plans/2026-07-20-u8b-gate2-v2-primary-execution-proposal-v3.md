# U8B Gate 2 V2 primary execution proposal V3

Status: **PROPOSED / NOT AUTHORIZED / ZERO PROVIDER CALLS**

Implementation commit: `a06ea2f6ab927b3d1ba94aee175d7ff6171021d0`

Proposal record: `4941fd757780229b7c5f529d4f6f070064b318e4de327cff233b8af90c49ad12`

This append-only V3 supersedes ungranted Proposal V2 `d10efcad925274651fbbc83cf2aa4f07c5fdb1550023f92f39f5dcb259872521`.
V1 and V2 remain immutable and ungranted. No execution grant is present.

## Exact requested execution

- Exactly 162 frozen positions: 80 covoting and 48 pairwise episodes routed through
  Anthropic's Claude Agent SDK using `claude-sonnet-4-6`, plus 34 party-at-vote
  self-distillation episodes routed through Tinker.
- Tinker base model `Qwen/Qwen3.5-4B`, adapter `r4sft0-ep2`, exact path
  `tinker://38b42e5c-9969-54a1-9606-1e341cb5565f:train:0/sampler_weights/r4sft0-ep2`, renderer
  `qwen3_5_disable_thinking`, thinking disabled.
- Tinker decoding: context 65,536; at most 2,048 sampled tokens; at most 20 turns;
  600-second episode timeout; temperature 0.7; top-p 0.95; no provider seed and no
  seed search. External retries are zero; provider, model, and route fallback are prohibited.
- Claude uses subscription credentials while removing `ANTHROPIC_API_KEY` during the
  query. Tinker reads `TINKER_API_KEY` from the environment. Both resolve credentials
  only after a committed matching grant and complete preflight. Provider inference
  geography is undisclosed, provider-managed, and not client-configurable; no alternate
  route is allowed.

## One-shot and financial consequences

Any apparatus incident permanently terminates this one-shot run, including an incident
at the final position. Already-incurred provider charges are not recoverable. A dispatch
without a durable complete receipt retains its full reservation and the run cannot resume.

The conservative experiment debit is `$110.04631040`: `$93.60000000` Claude reservation
+ `$15.64631040` Tinker reservation + `$0.80000000` retained historical liability. It is
an internal conservative experiment debit, **not a guarantee or ceiling on provider-billed
cash**. The Tinker reservation uses the uncached prefill rate `$0.33/M` and sample rate
`$1.005/M` verified on 2026-07-20 at https://tinker-docs.thinkingmachines.ai/tinker/models/; cached prefill
`$0.066/M` is disclosed but not used for the cap. The price must be recertified immediately
before provider construction; any drift requires another append-only proposal.

Historical teacher evidence contains 2/448 covoting and 3/326 pairwise successful rows
above the proposed per-family budgets. Applying those historical rates to 80 and 48 future
episodes gives an expected 0.79886 budget-exhausted rows. Under an approximate independent,
stable-rate assumption, the chance of at least one is about 55.14%. This is sensitivity
analysis, not a forecast. Budget exhaustion counts as a model-owned outcome, execution
continues, and the later corpus may be short of 162 admissible rows.

This proposal does not authorize training, reserve use, Round 6, or U8C.
