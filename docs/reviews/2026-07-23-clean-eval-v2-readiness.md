# Clean eval-v2 readiness review

Status: **READY_FOR_AUTHORIZED_SMOKE**

This status authorizes nothing. It means the clean local slice has passed its
provider-free gates and is ready for one separately authorized, non-certifying
trajectory on each provider route.

## What is now proven

| Gate | Result | Evidence |
|---|---|---|
| Clean boundary | PASS | `lab/eval_v2/` imports no executable `lab.qualification` module; the 48 historical rows remain data-only inputs. |
| Task quality | PASS | All 48 pairwise candidates are unique, source-backed, split-checked, unexposed, answerable as declared, tool-reachable, and independently gold-recomputed. |
| Semantic feasibility | PASS | The exact 48-row canonical witness population passes answer, evidence, and admission: 48/48 for each. The declared 48-row gate is attainable with zero slack. |
| Inspect execution | PASS | All 48 witnesses execute through the real Inspect task, real snapshot-backed tools, production scorer, native logs, and bounded tool loop. |
| Trace completeness | PASS | Inspect logs retain stable sample ID, messages, tool calls, tool observations, output, model identity, stop reason, and usage. No parallel project journal is required. |
| Offline replay | PASS | A fresh Python process with model APIs disabled reproduces saved-log scores and overwrites a deliberately poisoned cached verdict without running a model or tool. |
| Historical comparison | PASS | All 48 effective U8B pairwise raw trajectories decode without importing legacy runtime code or changing historical bytes. |
| Claude boundary | PASS | The Claude Max route is represented honestly as an Inspect Agent over Claude Agent SDK, with SDK messages/tool results copied into Inspect state. It does not silently use `ANTHROPIC_API_KEY`. |
| Tinker boundary | PASS | Pinned Tinker 0.22.7 and cookbook 0.4.3 pass a local SDK, cached-tokenizer, tool-schema, and tool-call round trip. The Inspect `ModelAPI` adapter sends once per turn and declares no retries. |
| Credential and scope hygiene | PASS | Import, qualification, fake execution, replay, and probing resolve no provider credential and make no provider, Tinker control-plane, training, or billable call. |

Focused verification: **64 passed** in `tests/test_eval_v2/`, with the full
48-row Inspect population included. Linting passes for the active package and tests.

## Historical comparison

The old field named `correct` collapsed answer correctness and corpus admission. The
clean comparison retains all three outcomes.

| Effective rows | New answer | New evidence | New admission | Old collapsed `correct` | Interpretation |
|---|---:|---:|---:|---:|---|
| Position 80 | 0/1 | 0/1 | 0/1 | 0/1 | The replacement episode exhausted its budget without submitting an answer. |
| Positions 81-117 | 37/37 | 37/37 | 37/37 | 0/37 | Prospective correction: aliases resolved to the required stable member IDs; exact name-string matching had rejected valid evidence. |
| Positions 118-127 | 10/10 | 10/10 | 10/10 | 10/10 | Agreement on the complete-empty refusal cases. |
| **Total** | **47/48** | **47/48** | **47/48** | **10/48** | All 37 disagreements are explicit stable-identity corrections, not rewrites of history. |

## Provider decision

Inspect's built-in Anthropic provider is not the Claude route used by this project.
It constructs the Anthropic Messages API client and resolves API-key variables; it
does not preserve Claude Max subscription authentication. In this environment it is
also currently incompatible with the installed Anthropic client version. The clean
slice therefore uses Claude Agent SDK through Inspect's native Agent protocol. Calling
that SDK a one-turn `ModelAPI` would be false because the SDK owns its internal tool
loop.

Tinker has the opposite shape: its native sampling API is one model turn, so it maps
cleanly to Inspect `ModelAPI`. The native runtime is lazy. Local probes do not create a
Tinker service client; the future authorized smoke will be the first live construction.

## Exact next action

The prepared specification is
`lab/eval_v2/specs/pairwise_operational_smoke_v1.json`.

It proposes exactly two non-certifying trajectories over the same frozen answerable
position-81 sample:

- one `claude-sonnet-4-6` trajectory through Claude Max/Agent SDK, capped at `$0.80`;
- one `Qwen/Qwen3.5-4B` trajectory using `r4sft0-ep2` through native Tinker, capped at
  `$0.35018560`.

The incremental combined hard cap is `$1.15018560`. There are no retries,
substitutions, fallbacks, training calls, primary runs, reserve runs, U8C actions, or
Round 6 actions. A wrong answer, refusal, zero tool calls, multiple tool calls, or turn
exhaustion remains a completed model outcome if Inspect preserves and scores it. Each
route has a 600-second sample limit. The smoke disables Inspect's unnecessary
user-wide live-log buffer, localizes Inspect's required trace file inside the run
directory, and retains the final native evaluation logs.

The command exists but refuses to execute without the explicit paid-smoke flag:

```text
.venv\Scripts\python.exe -m lab.eval_v2.smoke --execute-paid-smoke
```

Do not run it until the user gives fresh explicit authorization covering the sample,
two routes, transmission categories, expiry, and `$1.15018560` cap.

## What is not proven

- No live Claude or Tinker call has been made through eval-v2.
- The local adapter tests do not establish live credential validity, provider
  availability, or end-to-end provider serialization; that is the smoke's purpose.
- This trial does not validate model quality, training-corpus quality, another task
  family, a Round 6 candidate, U8C, or any comparative headline claim.
- Passing the smoke will prove only that each route can preserve and score one
  operational episode. It will not certify Round 6.

## Complexity boundary

The active code has ordinary task, scorer, replay, and provider adapter modules. It has
no proposal/grant successor graph, whole-checkout attestation, dependency-file
inventory, hash-chain journal, custom scheduler, resume protocol, or training-corpus
writer. Historical qualification artifacts remain preserved but are not active
execution dependencies.

## Post-deploy monitoring and validation

No additional production monitoring is required because this change does not deploy a
service. During the separately authorized smoke, inspect the two native Inspect logs
for a persisted sample, terminal model output, scorer result, usage, and any adapter
exception. Stop after the two authorized trajectories; any rerun requires a new run
root and fresh authorization.
