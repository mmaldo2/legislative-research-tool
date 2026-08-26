# U8B Gate 2 successor repair

Status: **REPAIRED / FROZEN ONLY AFTER COMMIT / FRESH USER REAUTHORIZATION REQUIRED**.

The original Gate 2 authority and its five-record incident journal are immutable evidence.
The sole dispatched identity is permanently retired. It is not retried, scored, salvaged, or
silently excluded. The successor replaces only schedule position 0 using the strict
hash-minimum candidate among the already-committed complete support universe that:

- was eligible under the original prospective exposure predicates;
- belongs to the same `covoting_answerable` stratum;
- was not in the original 162 identities; and
- has no member, prompt, semantic tuple, pair-bound gold, ambiguity, fictional-component,
  task-event, or refusal-target overlap with any of the 161 retained identities.

The algorithm yields 110 eligible replacements and selects
`aa4b3729e6aa76b28649b74962b043561ceb72a7d613f63ba674fae6c414411e`.
No model outcome participates in that selection.

## Evaluator repair

Claude Agent SDK per-turn usage is captured from each assistant message and deduplicated by
message ID. Conflicting duplicate receipts abort. The raw answer, trajectory, message stream,
served model, and usage receipts are fsync'd as an episode record before receipt validation.
A valid subscription-mode result with per-turn usage but no aggregate cost consumes the full
$0.40 episode allowance. This is labeled a conservative experiment-budget debit, not a claim
about provider-billed cash cost.

The failed parent call retains its full $0.40 liability. Therefore the successor run may use
at most $59.60 under the user's cumulative $60 cap.

## Ordering and authorization

Implementation, this document, and tests must be committed after the incident commit. The
canonical successor authority is generated from that implementation commit and committed
before the successor identity freeze is materialized. The freeze is then deterministically
rebuilt and committed. All three stages remain local-only.

The prior authorization named the exact original 162 identities. Because one identity changes,
it does not authorize the successor schedule. No Anthropic, Tinker, model, training, Round 6,
or U8C call may occur until the user explicitly authorizes the new committed schedule and
transmission scope. Any later execution authority must preserve zero external retries, forbid
further replacement, and count the parent's $0.40 liability against the cumulative cap.
