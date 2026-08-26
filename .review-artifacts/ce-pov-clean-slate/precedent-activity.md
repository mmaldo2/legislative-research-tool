# Precedent and activity dossier

Subject: whether to replace the bespoke evaluation/qualification stack, salvage selected assets, and adopt/integrate EleutherAI `lm-evaluation-harness`  
As of: 2026-07-23  
Read budget: targeted local decision/history pass plus GitHub issue/PR prose; no PR diffs read.

## Precedent

- **No prior `lm-evaluation-harness` decision found.** A repository-wide current-tree search for
  `lm-evaluation-harness`, `lm_eval`, and `lm-eval` returned no matches outside generated/run
  artifacts, and `docs/solutions/` contains no evaluation/qualification decision record. This is
  therefore not a previously accepted or rejected candidate.

- **The project did previously adopt an external evaluation framework for a narrower product-quality
  suite.** The MVP plan chose “DeepEval + custom legal metrics” (`docs/plans/2026-02-28-feat-ai-native-legislative-research-tool-mvp-plan.md:141`,
  2026-02-28); DeepEval remains a dependency (`pyproject.toml:36`) and the opt-in golden-set suite
  documents `pytest tests/eval/ -v --run-eval` (`tests/eval/test_eval_quality.py:1-4`).
  GitHub PR #14 described this as a “DeepEval-based quality” suite with 27 eval tests skipped unless
  explicitly enabled (PR #14, merged 2026-03-02,
  https://github.com/mmaldo2/legislative-research-tool/pull/14). This precedent favors selective
  integration over a categorical “all evaluation must be bespoke” stance.

- **The bespoke Lab was an explicit build/reuse choice, not an accidental pile of scripts.** The
  first plan says “Build a new top-level `lab/` module: a frozen, code-graded benchmark harness”
  and “Mirrors `autoresearch/prepare.py` discipline” (`docs/plans/2026-06-24-feat-family1-benchmark-harness-plan.md:15-17`;
  commit `7e21dfc`, 2026-06-24). The ecosystem decision likewise said to “Generalize
  `autoresearch/` into an agent-eval harness” with domain generators and code-graders
  (`docs/condorcet/condorcet-ecosystem-map.md:107`, 2026-06-24-era design record).

- **The architecture already distinguishes replaceable harness machinery from durable domain
  assets.** The roadmap says: “the benchmark, the outcome-coupled data, and the relationships are
  the moat. The harness and the model are table stakes you ride/refresh”
  (`docs/condorcet/statehouse-intel-roadmap.md:133`, 2026-06-24-era decision). The ecosystem map is
  even more direct: “The moat is not the harness or a trained model”; it is the
  outcome-coupled benchmark, representation data, and relationships
  (`docs/condorcet/condorcet-ecosystem-map.md:120-124`). This is strong precedent for salvaging
  tasks/gold/graders/registry/traces while being willing to replace orchestration.

- **The team deliberately made the harness itself evolvable, but walled off the evaluation
  contract.** Round 3 framed the hand-built frozen harness and artisanal improvement cycles as
  process design flaws (`docs/scopes/2026-07-03-round3-harness-evolution-loop-scope.md:9-14`), then
  approved a versioned `HarnessConfig`, deterministic promotion loop, and journal
  (`:18-34`). It simultaneously rejected free-form solver evolution and prohibited changes to
  graders, gold, tolerances, sampling, and holdout (`:47-59`). The settled boundary was:
  evolve/replace execution mechanisms, preserve scientific semantics.

- **After evaluator failures, the project chose qualification-layer rebuilding, not abandonment of
  the benchmark.** The qualification plan imposed default-deny approval for every task, source,
  gold path, tool surface, evaluator, analyzer, and experiment spec
  (`docs/plans/2026-07-10-001-feat-lab-measurement-qualification-plan.md:15-21`; commits
  `c9e213f`/`a615770`, 2026-07-11). It explicitly said existing registrations and passing component
  tests were insufficient (`:17-18`) and that all but one vertical slice remain DRAFT (`:20`,
  `:41-47`).

- **The latest active architecture decision is simplification around a scientific kernel.** The
  2026-07-22 plan’s objective is to “Replace deployment-attestation machinery with the smallest
  verification system” (`docs/plans/2026-07-22-001-refactor-verification-simplification-plan.md:16`;
  commit `44a1f16`, 2026-07-22). It says the stack “should be reduced to a
  scientific-evaluation kernel,” historical records remain readable, and new work stops extending
  the proposal/grant/successor chain (`:28`). It requires “one non-successor active evaluation
  path” (`:68`) and defers optional legacy deletion until run-readiness (`:189`). This is the closest
  direct precedent: simplify/rebuild the shell, preserve direct scientific safeguards and history.

- **No open GitHub issue or in-flight PR was found for `lm-evaluation-harness`, qualification,
  benchmark Lab, or U8B Gate 2.** Targeted issue searches returned zero results. Recent relevant PR
  prose is merged work (#57–#60), not an open competing migration. Tracker evidence therefore does
  not show a migration already in flight.

## Incumbent pain & exposure

- **The evaluator silently corrupted model outputs and invalidated claims.** The red-team dossier’s
  postscript records “three INVALIDATING defects (submit-seam evaluator bugs)” and says several
  headline claims were refuted or materially corrected
  (`docs/reviews/2026-07-09-round1-5-redteam-dossier.md:13-22`, updated 2026-07-10).
  PR #60’s merged prose details the common defect class: silent type/shape coercion at the
  model/evaluator seam; string `"False"` became truthy, twin answers disappeared to
  `__no_answer__`, and acknowledgments reported “recorded” without validation. The forensic regrade
  changed 793 of 3,125 rows and withdrew certification (PR #60, merged 2026-07-10,
  https://github.com/mmaldo2/legislative-research-tool/pull/60).

- **The failure was enabled by author monoculture and cross-layer coupling.** The program’s own
  dossier says one AI agent authored the harness, graders, preregistrations, gold pipelines,
  training selection, and analyses, so errors were correlated across artifacts
  (`docs/reviews/2026-07-09-round1-5-redteam-dossier.md:202-207`, 2026-07-09). That is direct
  exposure evidence for keeping domain semantics but moving common execution/adapter concerns onto
  a maintained framework boundary.

- **Operational incidents were numerous even before Gate 2.** PR #59 reports an async pool wedge,
  classification gap, inert verify-retry, dispatch fallthrough that burned a run, unsupported
  sampler behavior, and 3 HIGH plus 8 MED/LOW seam findings; all were Lab machinery rather than
  product runtime incidents (PR #59, merged 2026-07-10,
  https://github.com/mmaldo2/legislative-research-tool/pull/59). PR #57 separately lists live fixes
  for steering mode, tool-argument types, stop sequences, accounting, resume collisions, module-hash
  kills, and scan scope (PR #57, merged 2026-07-06,
  https://github.com/mmaldo2/legislative-research-tool/pull/57).

- **Qualification controls became broader than the dominant risk.** The simplification plan says
  protections accumulated around repeated checkout authentication and converted recoverable
  operational problems into irreversible scientific failures
  (`docs/plans/2026-07-22-001-refactor-verification-simplification-plan.md:32`, 2026-07-22).
  Its concrete example: V5 durably saved 80 episode outputs and receipts, then declared all
  non-certifying after an apparatus/replay incident at position 80 because the journal was one-shot
  (`:36`). This is strong evidence that incumbent complexity destroys usable evidence without
  proportionate validity benefit.

- **The project has already accumulated successor sprawl.** The active plan calls for one
  non-successor path (`docs/plans/2026-07-22-001-refactor-verification-simplification-plan.md:68`)
  and names V3–V6 execution modules for later retirement while preserving historical artifacts
  (`:324-336`). The need for a dedicated “retire successor sprawl” unit is itself maintenance-cost
  evidence.

- **Even the recovered primary result exposed semantic naming and identity problems.** The latest
  zero-spend analysis warns that historical `correct` means corpus admission, not answer
  correctness (`docs/reviews/2026-07-23-u8b-gate2-zero-spend-analysis.md:15`, commit `2a48f96`,
  2026-07-23). It qualified the 160/162 primary count but failed the frozen recovery-evaluator
  identity and training gate, leaving reserve and U8 completion blocked (`:40-56`), then required
  future metrics to separate answer correctness, evidence qualification, and corpus admission
  (`:64-68`).

- **Exposure is not confined to orchestration: domain assets still require protection.** The same
  records show that gold semantics, same-tool solvability, evidence completeness, evaluator
  fidelity, replay, split integrity, fixed-denominator analysis, raw-output authority, and spend
  limits are load-bearing. The simplification plan explicitly retains direct safeguards for these
  risks (`docs/plans/2026-07-22-001-refactor-verification-simplification-plan.md:42-68,88-138`).
  A framework replacement that discards those assets would repeat the earlier error in the opposite
  direction.
