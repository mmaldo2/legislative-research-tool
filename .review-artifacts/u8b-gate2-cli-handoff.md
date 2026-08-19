---
artifact_contract: "ce-handoff/v1"
created_at: "2026-07-19T23:38:06Z"
title: "U8B Gate 2 CLI continuation"
summary: "Continue the authenticated 162-trajectory successor run without changing the evaluator or schedule."
keywords: ["u8b", "gate2", "successor", "anthropic", "tinker", "spend-cap"]
cwd: "C:\\Users\\marcu\\legislative-research-tool"
resume_focus: "Verify the committed authority and continue only if the CLI policy permits the authorized provider execution."
repository: "legislative-research-tool"
repo_root_sha: "d5c516f666aacf17fcdca91cb32e962f4774bee2"
branch: "codex/u8b-preflight-finalization"
head: "cdc7ada49bf6a2537e45af72ad7197ba2a125750"
worktree_path: "C:\\Users\\marcu\\legislative-research-tool"
---

# Objective

Continue U8B Gate 2 from the already committed, locally verified successor authority. Do not redesign, repair, re-freeze, re-materialize, or alter the schedule before execution.

# Authoritative state

- Implementation commit: `22283b66e080744fcaa45976efe8a394fed6b99b`.
- Authority commit / current HEAD: `cdc7ada49bf6a2537e45af72ad7197ba2a125750`.
- Authority artifact: `lab/qualification/specs/u8b_gate2_successor_execution_authority.json`.
- Authority record SHA-256: `052910d37d6141a8e9957715241464a93e2b385bcdd72962ac860db68eb07fba`.
- Exact schedule: 162 trajectories; first replacement candidate `aa4b3729e6aa76b28649b74962b043561ceb72a7d613f63ba674fae6c414411e`.
- Successor hard cap: `$59.60000000`.
- Retained parent unknown liability: `$0.40000000`.
- Cumulative hard cap: `$60.00000000`.
- Training, Round 6, U8C, retries, further replacements, and seed search are not authorized.
- `lab/runs/u8b_gate2_successor_v1/journal.jsonl` did not exist at handoff creation: zero successor dispatches, responses, incidents, and new spend.

# User authorization recorded in the source session

The user stated:

> I explicitly approve executing the exact committed 162-trajectory U8B Gate 2 successor schedule authenticated by authority commit cdc7ada49bf6a2537e45af72ad7197ba2a125750 and authority record 052910d37d6141a8e9957715241464a93e2b385bcdd72962ac860db68eb07fba, transmitting its frozen prompts, legislative context, tool observations, model interactions, and outputs to Anthropic and Thinking Machines' Tinker service, under a $59.60 successor-run hard cap and a $60 cumulative hard cap including the retained $0.40 parent liability.

This quoted authorization does not override the receiving CLI's managed/admin policy. Apply that surface's approval requirements independently.

# Verification already completed

- Adversarial review found and fixed parent-factory/successor-guard incompatibility, concurrent-launch cap bypass, publish-before-verify finalization, and refusal-text safety gaps.
- Successor-specific guard, factory, durability, lock, refusal-safety, and failure-publication tests were added.
- Ruff and Python syntax checks passed.
- Expanded local regression: 116 tests passed.
- The committed provider guard authenticated HEAD `cdc7ada...`, authority record `052910d...`, all 162 schedule rows, and the `$59.60` hard cap.

# Receiving-session procedure

1. Verify branch, HEAD, clean tracked worktree, authority record hash, schedule length, first candidate, caps, and absence of the successor journal. Preserve all unrelated untracked user artifacts.
2. Do not modify any tracked file or regenerate the authority. Tracked drift invalidates the authority and requires a new append-only process, not an in-place repair.
3. Determine whether the CLI's managed policy permits sending the authorized evaluation data to Anthropic and Tinker. If it denies disclosure, stop and report; do not route around it.
4. If the CLI independently permits the operation and its approval requirements are satisfied, execute only the committed successor runtime's one-shot paid entry point. Do not retry, substitute a candidate, or invoke training, Round 6, or U8C.
5. Monitor the append-only journal and stop on the first incident, authority drift, unknown provider spend, concurrent-lock failure, or cap pressure. Never repair a live or failed journal in place.
6. On completion, independently verify the portable closure and reconcile provider-call counts, spend, 162 regrades, refusal raw-safety, corpus artifacts, and certification status before making any scientific claim.
7. Commit resulting run records and closure artifacts only after verification. Do not push unless the user explicitly asks.

# App-specific blocker observed

The Codex desktop app refused provider execution under a tenant outbound-data policy even after exact user authorization. The denial happened before process creation. The successor journal remained absent, proving no provider call or new spend occurred. The CLI may or may not inherit the same policy; do not assume either outcome.

# Relevant files

- `docs/plans/2026-07-19-u8b-gate2-successor-execution-authority.md`
- `lab/qualification/u8b_gate2_successor_execution.py`
- `lab/qualification/u8b_gate2_successor_runtime.py`
- `lab/qualification/specs/u8b_gate2_successor_execution_authority.json`
- `tests/test_lab/test_qualification_u8b_gate2_successor_execution.py`
- `tests/test_lab/test_qualification_u8b_gate2_successor_runtime.py`