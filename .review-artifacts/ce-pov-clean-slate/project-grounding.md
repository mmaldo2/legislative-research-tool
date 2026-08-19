# Project grounding: bespoke evaluation/qualification stack vs. lm-evaluation-harness

## Incumbent

- The incumbent is explicitly named “Condorcet Lab — Family 1 harness (`lab/`)”; it is “A frozen, training-grade benchmark harness” that generates tasks, computes SQL gold, grades to a `Verdict`, and appends JSONL traces. `lab/README.md:1-5`
- The repository describes traces as the purpose of the system: live-agent rollouts are perishable, and the frozen trace shape feeds “the live agent + GEPA + RL/SFT.” `lab/README.md:7-11`
- The public run surface is `uv run python -m lab.run`; the hermetic validation surface is `uv run python -m pytest tests/test_lab/`. `lab/README.md:13-18`
- The core execution touchpoint is `solve_grade_write`: “The frozen per-instance chokepoint: solve -> grade -> write_trace, in this exact order,” and “the SINGLE producer of trace records.” `lab/harness.py:168-184`
- That chokepoint directly dispatches `grade(...)`, converts grader exceptions to typed evaluation incidents, computes post-verdict grounding from retrieved records, and writes the resulting record. `lab/harness.py:369-423`
- The scoring contract is not generic accuracy alone: `Verdict` carries scalar reward, all-pass gate, feedback, and decomposed format/decision/answer/grounding subscores. `lab/scoring.py:1-25`
- Qualification is wired into the runner itself: `solve_grade_write` enforces run admission and imports `AdmissionPurpose`, runtime component checks, and typed component kinds. `lab/harness.py:185-205`

## Compatibility

- Project package metadata requires Python `>=3.12`; Ruff also targets `py312`. `pyproject.toml:5`, `pyproject.toml:55-57`
- Runtime dependencies already include Anthropic, OpenAI, OpenAI Agents, Pydantic 2, Click, and `psycopg2-binary` specifically for the lab harness. `pyproject.toml:6-30`
- Evaluation/test dependencies currently include pytest, pytest-asyncio, DeepEval, Ruff, and DuckDB; no `lm-eval`/`lm_eval` dependency is declared. `pyproject.toml:32-39`
- Repository-wide search found no source or documentation reference to `lm-evaluation-harness`, `lm_eval`, or EleutherAI. The only declared third-party evaluation framework is DeepEval; an older plan called for “DeepEval + custom legal metrics.” `docs/plans/2026-02-28-feat-ai-native-legislative-research-tool-mvp-plan.md:141`
- The current bespoke harness depends on the live federal Postgres for gold generation and uses DuckDB to read JSONL traces. `lab/README.md:3-5`, `lab/README.md:20-25`
- No root `LICENSE`, `LICENSE.*`, or `COPYING*` file and no `[project].license` field were found. Project-side license compatibility is therefore not established by repository metadata. `pyproject.toml:1-6`

## Migration cost

- Search-count footprint (2026-07-23, Python files under `lab/` and `tests/`): 169 `lab` modules total, including 120 under `lab/qualification`; 164 test modules import `lab`; 168 source/test files import from `lab.qualification`; 81 import from `lab.harness`; 63 import from `lab.graders`; 26 import from `lab.grounding`. These are content-search file counts, not line counts.
- The frozen-core contract spans `scoring.py`, `graders.py`, the `harness.py` run loop, gold SQL, `grounding.py`, resolved vocab, templates, generation, precompute, plus unhashed-but-load-bearing lift SQL, solvers, frame, and mechanisms. `lab/README.md:27-48`
- The training pipeline also consumes the same reward and trace semantics: `scoring.training_reward`, `experiments/sft_corpus.py`, `openmodel_driver.py`, `train_split.py`, teacher-corpus export, Tinker SFT, and gate runs. `lab/README.md:81-98`
- The qualification architecture’s prior plan deliberately centralizes every production generation/export/paid-evaluation/analysis/reporting path through one admission API. `docs/plans/2026-07-10-001-feat-lab-measurement-qualification-plan.md:373-400`
- The same plan preserves `RunManifest` as crash-safe index, `TraceRecord` as the only persisted row schema, and `write_trace` as the only writer; typed outcome migration must remain additive until all consumers migrate. `docs/plans/2026-07-10-001-feat-lab-measurement-qualification-plan.md:338-343`
- The latest refactor decision says V1-V6 artifacts must remain immutable and readable through compatibility code while a smaller active schema is introduced. `docs/plans/2026-07-22-001-refactor-verification-simplification-plan.md:67`, `docs/plans/2026-07-22-001-refactor-verification-simplification-plan.md:137`, `docs/plans/2026-07-22-001-refactor-verification-simplification-plan.md:178-180`

## Convention fit

- The project treats grader semantics as a scientific contract: “never weaken a grader,” and fix the task or solver rather than altering the grader to improve results. `lab/graders.py:1-11`
- The harness run loop, gold validation, and grading dispatch are frozen; solvers and graders must not touch the database after load. `lab/harness.py:1-8`
- Schema evolution is compatibility-first: readers tolerate older trace versions, post-freeze data is never deleted on bump, and mixed-version runs are rejected by analysis. `lab/README.md:65-73`
- Non-negotiable domain rules include trusted-SQL gold, graded “not in the data” answers, point-in-time discipline, engine-portable SQL, and stop-on-missing-definition behavior. `lab/README.md:75-79`
- Prior local architecture research says generic structured-QA grading methodology should be transplanted rather than reinvented, because the factual layer is “domain-specific text-to-SQL-plus-compute with answerability and penalty scoring.” `docs/condorcet/lab-prior-art-and-landscape.md:12`, `docs/condorcet/lab-prior-art-and-landscape.md:48-52`
- That same record says the factual layer is “table stakes, not moat” and directs the project to lift established grading schemes, replacing about a third of from-scratch grader design. `docs/condorcet/lab-prior-art-and-landscape.md:100-109`
- The current simplification decision preserves scientific semantics while replacing incident-driven active-path machinery with “stable concept names with ordinary schema-version evolution.” `docs/plans/2026-07-22-001-refactor-verification-simplification-plan.md:132-137`

## Incumbent pain

- The latest refactor problem frame says controls “repeatedly authenticate the same checkout and treat recoverable execution problems as irreversible scientific failures.” `docs/plans/2026-07-22-001-refactor-verification-simplification-plan.md:30-36`
- It records a concrete failure: V5 saved 80 episode outputs and receipts, then made all non-certifying after an apparatus/replay incident at position 80 because the journal was one-shot and any apparatus failure terminated the run. `docs/plans/2026-07-22-001-refactor-verification-simplification-plan.md:32-36`
- The accepted direction is to remove per-file hashes for 337 sources, hash-chained journals as authority, one-command authority consumption, duplicate repository-state layers, non-resumable journals, full-claim aborts on apparatus incidents, and fresh run IDs for partial batches. `docs/plans/2026-07-22-001-refactor-verification-simplification-plan.md:75-84`
- The plan requires outcomes, grades, grounding, and analysis to be derived from preserved raw responses; stored verdicts are caches that replay verifies, not primary evidence. `docs/plans/2026-07-22-001-refactor-verification-simplification-plan.md:60`
- A recorded evaluator-seam incident made substantive answers structurally invisible for `refusal_correct`; the document calls it the sixth round-5 incident and the first not caught by the project’s own guards. `docs/plans/2026-07-10-rev5.3-evaluator-seam-correction.md:26-40`
- The resulting workaround added a forensic regrader while retaining unchanged contract-hashed graders, plus 59 and later 62 must-fire seam tests. `docs/plans/2026-07-10-rev5.3-evaluator-seam-correction.md:103-111`, `docs/plans/2026-07-10-rev5.3-evaluator-seam-correction.md:142-147`, `docs/plans/2026-07-10-rev5.3-evaluator-seam-correction.md:218-219`
