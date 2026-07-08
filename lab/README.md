# Condorcet Lab — Family 1 harness (`lab/`)

A frozen, training-grade benchmark harness. It generates roll-call retrieval/aggregation
tasks, computes gold by **trusted, engine-portable SQL** over the live federal Postgres,
grades answers into a `Verdict`, and appends a JSONL trace per `(solver, instance)`.

The traces are the point: every live-agent rollout is a perishable, point-in-time artifact
that cannot be re-run, so the record shape (`lab/trace.py`, `trace_schema_version`) is frozen
to serve the live agent + GEPA + RL/SFT from day one. The deterministic solvers
(oracle / wrong-baseline / over-refuse) exist to validate the graders and exercise the trace
shape — they are **not** training data (`solver_kind="deterministic"`; filter them out).

## Run

```bash
uv run python -m lab.run --n 20 --seed 42      # live harness (needs Docker Postgres)
uv run python -m pytest tests/test_lab/        # hermetic tests (no DB)
```

Reproducibility key is `(seed, dataset_fingerprint)`, never seed alone — gold is computed
against a mutating live DB. Read traces with DuckDB:

```python
duckdb.sql("SELECT * FROM read_json_auto('lab/runs/*.jsonl')")
```

## Frozen core & the anti-cheat hashes

The frozen core (`scoring.py`, `graders.py`, `harness.py` run loop, the gold SQL) must never
be weakened to inflate a pass rate. Freezing is **convention + hash-attestation**, not a hard
runtime gate — every trace records two hashes:

- **`grading_contract_hash`** — `scoring.py` + `graders.py` + `grounding.py` + resolved vocab
  values. **A change here is a PR red flag**: it means someone altered *how answers are scored
  or reconciled*. Justify it (the v2 activation was pre-registered: REV 4.7 @ `ae44511`,
  executed `33a2dd8`).
- **`content_hash`** — `templates.py` + `generate.py` + `precompute.py`. Grows legitimately as
  templates are added each phase; a change here is expected content growth, not a red flag.

All lab hashes read **CRLF-normalized bytes** (Round 3): a Windows `core.autocrlf` checkout
re-smudge must never move a hash with zero content change. The normalized golden values are
pinned in `tests/test_lab/test_hashes.py::TestGoldenValues` — moving those pins without a
declared contract/content event is the exact cheat the tests exist to catch.

`dataset_fingerprint` is **drift-detection, not reproduction** (`vote_events`/`vote_records`
have no `updated_at`, so in-place edits are invisible). Run manifests additionally stamp
`module_hashes` over the unhashed-but-load-bearing modules: lift gold SQL, grounding, solvers,
and (Round 3) `harness_frame.py` + `harness_mechanisms.py`.

## The harness as a versioned artifact (Round 3)

The agent harness is configured by a hashed **`HarnessConfig`** (`harness_frame.py` — WALLED:
the interceptor frame, fail-open containment, and feedback leak-guard live here; the autonomous
loop may only edit `harness_mechanisms.py`, the registry of mechanism/scaffold functions).
Every trace row carries three-key attribution in `policy`: the canonical config, its hash, and
the mechanisms-module bytes hash. Exhaustion is **answer-preserving** (the last submit —
accepted or mechanism-rejected — is salvaged on timeout/turn/budget exits), and
`lift_analysis.graded_correct` is the single shared outcome predicate (subtype-agnostic;
apparatus rows excluded). The promoted default `ours` config is **`scaffold-psgc-v1`**
(method scaffold + grounding verify-retry + budget-aware rejection; REV 4.8 @ `7bd93511`,
confirmed r3conf: haiku all-pass 0.35 → 0.80). The loop's audit trail lives in
`docs/loops/round3-loop-journal.jsonl`; its operating contract is
`docs/plans/2026-07-03-round3-autonomy-envelope.md`.

## Schema versioning

`trace_schema_version` is `"v2"` (Round 2R, REV 4.7): the `grounded` subscore is ACTIVE — a
gold-free reconciliation fraction computed post-verdict in `solve_grade_write` from the agent's
own retrieved records (`grounding.py`, contract-hashed). It is DIAGNOSTIC, not scored:
`_SCORED_SUBSCORES` keeps it out of the score mean, so `score`/`passed` are grounded-invariant
and v1/v2 remain comparable on the `answer_correct` axis (validated: REV 4.7 §8). Forward
strategy: **readers tolerate older versions** — never delete-on-bump for post-freeze data; the
analysis homogeneity check refuses mixed-version runs.

## Hard rules (non-negotiable)

Never fabricate a vote/count; gold only by trusted SQL (never hand-authored — test fixture
literals are expectations, not gold); "not in the data" is a valid, graded answer; engine-portable
SQL (DuckDB-ready); point-in-time discipline; a missing registry definition is a STOP-and-surface.

## Round 4: the reward channel trains a model (SFT pipeline)

The environment + gold-free reward now demonstrably CREATE capability (REV 4.10 §8, all gates):
LoRA SFT (Tinker, Qwen3.5-4B) on a 693-row teacher corpus — sonnet under scaffold-psgc-v1,
curated by `training_reward` (correct ∧ fully grounded) + passed-refusal twins — took unseen
dev-eval members from 0.05 → **1.000** majority all-pass on briefing5 (p=3.6e-12) and 0 → 1.0
on member_summary, exceeding haiku+harness (0.80). Key surfaces:

- `scoring.training_reward` — the training-facing reward predicate (REV 4.9, THE round-4
  contract bump); row adapter + property tie in `experiments/sft_corpus.py`.
- `openmodel_driver.py` — non-Claude policies through the same tool surface (episode-outcome
  totality, spend meter, structural gold-freedom); `experiments/train_split.py` — the
  train/eval salt within dev (fail-closed two-salt audit in lift_analysis).
- `experiments/teacher_corpus_run.py` → `sft_corpus.export_corpus` (two-stage gold wall,
  Datum-level corpus hash) → `tinker_runs.run_sft` (hash-verify gate: re-renders through the
  SAME function or refuses) → `gate_run.py` (paired arms via the adapter cell axis).
- Adapter provenance: `lab/runs/round4_adapter_provenance.json` (PEFT export local under
  lab/adapters/, gitignored; hashes recorded). RLVR declined for round 4 (no post-SFT gradient
  on this portfolio) — round-5 material.
