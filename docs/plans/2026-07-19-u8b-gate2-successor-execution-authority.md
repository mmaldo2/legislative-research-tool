# U8B Gate 2 successor paid-execution authority

Status: **AUTHORIZED BY USER / IMPLEMENTATION MUST PRECEDE AUTHORITY / NO SUCCESSOR PROVIDER CALLS**.

The user replied "Okay go ahead" after being told that the remaining step was fresh
execution activation and authorization for the changed 162-case schedule. This authority
binds that authorization to one execution of the committed successor freeze, transmitting
its prompts, frozen legislative context, tool observations, model interactions, and outputs
to Anthropic and Thinking Machines' Tinker service. The cumulative hard cap remains $60:
the failed parent call retains $0.40, so this successor run is capped at $59.60.

The parent exposed identity is never retried. The sole deterministic replacement is
`aa4b3729e6aa76b28649b74962b043561ceb72a7d613f63ba674fae6c414411e`.
No further replacement, seed search, application retry, training, Round 6, or U8C action is
authorized.

## Separate executable and closure

The successor uses a separate run directory, journal, corpus names, run record, and portable
closure. Its verifier embeds both the successor identity freeze and the parent source freeze:
candidate order comes from the former while legislative source reconstruction comes from the
latter. It replays the full journal, spend ledger, provider receipts, frozen tool observations,
corrected mapper, grounding, refusal raw-safety check, regrades, corpus rendering, and final
corpus concatenation.

Claude assistant-message usage receipts are deduplicated by message ID. Raw Claude episodes
are fsync'd before receipt validation. A valid subscription response with no aggregate cost
debits the full $0.40 episode allowance and is labeled as conservative budget accounting, not
provider-billed cash cost. Tinker retains exact token receipts and one-send guards.

Implementation and tests are committed first. The canonical execution authority is generated
from that commit and committed before any provider call. Immediately before every provider
boundary the guard reauthenticates the authority commit, complete runtime dependency closure,
installed provider distributions, tokenizer/renderer binding, and clean tracked worktree.
