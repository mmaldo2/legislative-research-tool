# U8B Gate 2 active operational-smoke closure

Status: **CLOSED / COMPLETED_DIAGNOSTIC / NON-CERTIFYING / PRIMARY NOT YET AUTHORIZED**

Date: 2026-07-22

Implementation commit: `b12e569bd9937975c025c8e68d248e08c37ea52d`

Authorization: `lab/qualification/specs/u8b_gate2_active_operational_smoke_authorization.json`

Run evidence: `lab/qualification/runs/u8b_gate2_active_operational_smoke_v1/`

## Scope and relationship to earlier smoke work

This record closes the two-route smoke executed through the simplified active runtime. It is not
the unexecuted, pre-simplification diagnostic described in
`docs/plans/2026-07-21-u8b-gate2-operational-smoke-proposal-v1.md`. That historical proposal is
left unchanged. The active smoke instead exercised two real frozen evaluation candidates through
the same provider adapters, tool surface, allowlisted raw persistence, deterministic replay, and
grading path intended for the primary.

The user authorized exactly one Claude trajectory and one Tinker trajectory, an incremental
new-run cap of `$1.15018560`, the six recorded transmission categories, and no retry,
substitution, fallback, training, primary execution, Round 6, or U8C execution.

## Observed result

Both positions completed and the finalized manifest contains no apparatus-unknown outcome.

| Smoke position | Primary position exposed | Route | Result | Scientific use |
|---:|---:|---|---|---|
| 0 | 0 | `claude-sonnet-4-6` | `error_max_budget`; no submitted answer; model-owned failure | Excluded |
| 1 | 128 | `Qwen/Qwen3.5-4B` with `r4sft0-ep2` | Correct and fully grounded | Excluded |

Claude completed four valid tool exchanges before controlled budget exhaustion. Tinker completed
two sampled turns, called `get_vote_event` and `submit_answer`, and produced the grounded answer.
The Tinker receipt reports 20,908 input tokens, 73 output tokens, and `$0.006973`. Claude supplied
no usage receipt, so actual total provider billing is not reconstructible from the run evidence.
The conservative debit remains the full authorized `$1.15018560`.

The finalized manifest identity is
`e4f32923b5e159558eeb692cca0b3836f4d4155989e3075e3eeed62e3fded4b5`.

## Operability verdict and decision rule

The smoke passes its operability gate because both provider routes returned durable allowlisted
evidence, replay and grading completed, spend reservations stayed within scope, and the manifest
contains zero apparatus-unknown positions. Model correctness is not part of this gate. In
particular, the Claude failure does not block the primary and the Tinker success does not support
any scientific claim.

This decision rule is recorded after observing the diagnostic smoke but before any primary
authorization or execution. The scientific protocol and 162-position schedule were already
committed before the smoke and remain unchanged. The primary go/no-go decision may use only the
apparatus criterion above; neither observed answer may be used to change tasks, prompts, gold,
models, adapters, budgets, graders, exclusions, analysis, or the decision to retain an individual
primary row.

## Pilot exposure and primary treatment

The smoke exposed the exact candidates assigned to primary positions 0 and 128. These diagnostic
episodes are permanently excluded from the primary denominator, any corpus, training,
candidate/model selection, and every scientific claim. They must not be copied or promoted into
the primary evidence bundle.

The primary, if separately authorized, must execute the complete frozen 162-position schedule as
162 new episodes, including new executions of positions 0 and 128. The smoke results must be
disclosed as non-certifying pilot exposure. Removing those positions, folding in the smoke
records, or changing their treatment after seeing these outcomes would be post-hoc selection and
is prohibited.

## Launch correction for the primary

The smoke process finalized its evidence, but the Codex shell wrapper timed out at approximately
64 seconds before it captured the runner's stdout. That wrapper is not an acceptable host for the
multi-hour primary.

The primary must be launched directly, in the foreground, from a user-owned PowerShell terminal
whose working directory is exactly `C:\Users\marcu\legislative-research-tool`. It must not be
launched through a Codex/agent shell-command wrapper, a fixed short timeout, the older
`C:\Users\marcu\work\legislative-research-tool` checkout, or an unmonitored background process.
The terminal and computer must remain awake until the command exits.

Before launch, the operator must verify the branch, committed implementation, clean tracked
runtime paths, Docker readiness, exact authorization, and absent primary run directory. The
execution command must run once and remain attached to the terminal. If the process stops, the
operator must inspect durable position state before taking any action; an immediate second
invocation is forbidden.

The future primary authorization should explicitly permit continuation of the same run from the
next unstarted position within the frozen 72-hour window. Such continuation may replay saved raw
output and may dispatch only never-started positions. It may never redispatch a completed,
apparatus-unknown, or dispatch-uncertain position. This is process recovery under the same frozen
experiment, not a retry of an observed trajectory.

## Remaining step

No primary provider call is authorized by this closure. The next step is a separate scoped
primary authorization followed by one direct-terminal execution under the launch rule above.
