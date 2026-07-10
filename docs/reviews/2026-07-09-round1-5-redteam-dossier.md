---
date: 2026-07-09
type: external-review-dossier
scope: "Condorcet lab rounds 1-5 (harness-lift / verifiable-reward / SFT program)"
status: ready-for-review
author_disclosure: >
  Written by Claude (Anthropic), the same AI agent that designed the harness, authored the
  graders and preregistrations, ran the experiments, and wrote every prior summary of the
  results. Treat all prose in this document as CLAIMS BY AN INTERESTED PARTY. The evidence
  is the repository, not this file.
---

# Red-Team Dossier: The Legislative-Agent Harness & Training Program

> **POSTSCRIPT (2026-07-10)**: the review this dossier commissioned found three
> INVALIDATING defects (submit-seam evaluator bugs) plus weakening findings — see
> `docs/reviews/Redteam reviewer findings.md`. All verified first-hand; corrections,
> withdrawn claims, and the retrospective regrade live in
> `docs/plans/2026-07-10-rev5.3-evaluator-seam-correction.md` and
> `lab/runs/regrade_v1_report.json`. Headline numbers in §1–§2 below are AS-RUN values
> superseded by the corrected table; C2/C3/C4/C6/C9/C10 as stated here were REFUTED or
> materially corrected. Kept verbatim as the review's input record.

## 0. How to use this document

You are being asked to **stress-test, not summarize**. This dossier gives you the claims,
the methods, the disclosed weaknesses, and pointers to every primary artifact. Two modes:

- **With repository access** (preferred): verify every pointer yourself. Do not trust any
  number in this file — recompute it from the run records (`lab/runs/*.jsonl`), re-read the
  graders, and check the git history for the preregistration-before-results ordering.
- **Paste-only** (no repo access): evaluate the internal consistency of the design and mark
  every artifact-dependent claim as UNVERIFIED rather than accepted.

The program's own integrity claims are the attack surface. If they hold, say so; if any
fails, that finding is worth more to us than praise.

## 1. The program in one page

**Setting.** A legislative-research platform (Python/FastAPI/Postgres) with a corpus of
federal roll-call votes, members, and bills. On top of it, a research lab
(`lab/`) that builds *evaluation families*: templated questions over the vote data (e.g.
"across the disagreement set of House votes in the 118th Congress, which members co-voted
against their party…"), each with **gold answers derived by trusted SQL** against the same
database, plus *twin* variants engineered to be unanswerable (correct behavior = refuse).

**The central object** is a *harness*: an agentic scaffold (tool surface + method scaffold
+ grounding verify-retry, promoted config `scaffold-psgc-v1`, pinned hash `1270f449…`)
wrapped around a model. Arms are compared as {small model + harness} vs {same model +
honest generic tools (web + sandboxed code)} vs {frontier model + honest tools}.

**The claims arc across rounds:**

1. **Rounds 1–2 (lift + grounding):** the harness produces large correctness lift at equal
   or lower cost, and web-arm failures are *confident hallucinations*, not abstentions. A
   binary **grounding gate** (claims checked against tool-output evidence captured in the
   trajectory) was validated as a verifiable reward signal:
   P(wrong | ungrounded) ≈ 1.0 vs P(wrong | grounded) ≈ 0.0 on the labeled set.
2. **Round 3 (harness evolution):** an autonomous improvement loop evolved the harness;
   the promoted mechanism is a *composition* (method scaffold + grounding verify-retry),
   haiku all-pass 0.35 → 0.80 (reported p = 0.0017).
3. **Round 4 (SFT):** distilling harness trajectories into a 4B open model (Qwen3.5-4B,
   LoRA via the Tinker service) took briefing-family all-pass 0.05 → 1.00 on unseen
   dev-eval (reported p = 3.6e-12), exceeding haiku-with-harness (0.80).
4. **Round 5 (transfer + widening):** method/grounding discipline transfers zero-shot to a
   new family (party_at_vote 0.100 → 0.967) but family-specific in-context computation does
   not (covoting, pairwise2 ≈ 0). Widened-corpus SFT-v2 then created that capability:
   pooled covoting+pairwise2 0.017 → 0.800 (reported p = 7.1e-15, pairwise2 30/30), with a
   *surfaced* briefing regression (1.00 → 0.70) attributed (hypothesis, untested) to
   family-blocked batch ordering.

**The headline economic claim:** a small model with this harness matches or exceeds a
frontier model with honest generic tools on these tasks, at a fraction of the cost — and
the harness's grounded trajectories are a self-improving training-signal generator.

**What is NOT claimed:** generality beyond this task distribution; that the sealed holdout
has been passed (it has never been opened); that training gains transfer across families
without training data (round 5 explicitly measured that they mostly don't).

## 2. Claims ledger

Each claim states its evidence pointer and the most direct falsification route. Commit
anchors: PR #55 `be3663f` (round 2R), PR #56 `cb6f5f3` (round 3), PR #57 `a0c00eb`
(round 4), PR #58 `23f7b90` (round 5 builds), PR #59 `738f5fb` (round 5 close).

**C1 — Harness lift is real and large at matched model.**
Evidence: round-2R matrix — sonnet+harness 92% vs sonnet+web 5% correct (95% of web
failures confidently hallucinated); earlier pre45ms/pre45pw lift analyses
(`lab/runs/lift_analysis_*.json`). Falsify: re-grade a sample of web-arm trajectories —
if the web arm was under-credited (grader stricter on free-text than on harness output
formats), the lift is inflated. The grading code is `lab/grounding.py` + family graders;
the raw trajectories are in `lab/runs/`.

**C2 — The grounding gate is a valid verifiable-reward channel.**
Evidence: REV 4.7 prereg + round-2R result (P(wrong|ungrounded)=1.0, P(wrong|grounded)=0.0,
36 hallucination captures, 100% coverage on the labeled set). Falsify: find grounded-but-
wrong or ungrounded-but-right rows in the labeled trajectory sets; or show the gate is
gameable (a model can emit evidence-shaped tokens that pass grounding without the claim
being true). Note the gate was later used as a *training-selection filter* (C5) — if it is
gameable, SFT could have taught the gaming.

**C3 — Round-3's promoted harness config beats its baseline (haiku 0.35→0.80, p=0.0017).**
Evidence: `docs/plans/2026-07-04-rev4.8-round3-prereg.md`, run records, PR #56. Falsify:
check the promotion loop for selection-on-the-test-set (the loop evaluated candidate
configs on dev data and promoted the winner — was the *final* comparison on data reused
during the search?).

**C4 — SFT on harness trajectories creates real capability (round 4: 0.05→1.00; round 5
pooled: 0.017→0.800, p=7.1e-15, discordants 47/0).**
Evidence: REV 4.9/4.10 and REV 5.2 preregs
(`docs/plans/2026-07-06-rev4.10-round4-sft-gate-prereg.md`,
`docs/plans/2026-07-08-rev5.2-sft-v2-gate-prereg.md` §7), gate run rows
`lab/runs/ablation_r5gate0_*.jsonl` (1,158 rows). Falsify: (a) train/eval leakage — the
corpus is dev-TRAIN, gates are dev-EVAL, split by salted hash
(`round4-trainsplit-2026-07-05`); verify no gate instance (or its underlying entity tuple)
appears in any corpus manifest; (b) gold leakage into training rows — corpus rows are
selected *by* correctness+groundedness, so gold influenced selection (disclosed, W6): check
whether anything beyond selection (e.g. gold text itself) reached the training inputs;
(c) grader-shape learning — the student may have learned the answer FORMAT the grader
parses rather than the computation; the pairwise2 30/30 perfection is where to look.

**C5 — Corpus integrity: 1,917 datums, six manifests, zero gold-scan hits, and the
generating-policy labels are true.**
Evidence: corpus manifests + `lab/experiments/sft_corpus.py` (export gates: two-stage gold
wall, scans, per-datum hashes, policy-vs-rows consistency). Falsify: scan
`lab/runs/corpus_*.jsonl` for gold-derived strings; check the r5teach1 incident (a
mislabeled-solver run was BURNED and excluded — verify no r5teach1 row reached any manifest).

**C6 — Preregistration discipline held: verdict predicates, floors, and margins were
pinned before results existed.**
Evidence: prereg blobs are git-anchored (REV 5.0 prereg commit `38ad461` / blob
`ed4e5207`; margin addendum `fc372c8` committed after base arms but before trained arms,
as designed; REV 5.2 pinned before r5gate0). Falsify with `git log --follow -p` on
`docs/plans/2026-07-0*-rev5*.md`: any predicate edited after the corresponding run
started, or any addendum that post-dates the results it governs, breaks this claim.

**C7 — Grader/contract immutability: one declared contract bump per round; pins move
together or not at all.**
Evidence: `tests/test_lab/test_hashes.py::TestGoldenValues` (contract `3eef3a7e…`,
content `d731706a…`) + `lab/experiments/loop_guard.py` pin; run manifests carry
module-hash stamps. Falsify: diff grader files across round-5 run timestamps — any change
to hashed files *between* a prereg and its run, other than the declared REV 5.0 bump
(`e342577`), is a violation. (One declared, user-ratified mid-round harness fix exists:
pair scopes in `lab/harness_mechanisms.py`, config_hash unchanged, module_hashes
honestly differ between r5cal0 and r5gate0 — §7 of the REV 5.2 doc records it. Judge
whether "config_hash unchanged" is a defensible classification.)

**C8 — Gold integrity: gold is trusted-SQL over ingested official data, and the round-5
party-boundary audit corrected it against the Clerk's own records.**
Evidence: `scripts/clerk_party_sweep.py` (2,648 fetches; 20 boundary windows exhaustive;
200-event stratified sample = 52,546 comparisons, zero out-of-window mismatches; 137
as-of corrections; data-state marker stamped into all round-5 manifests). Falsify: pick
random gate instances and re-derive gold independently from public sources (Clerk XML,
Senate.gov, VoteView). The known judgment call: Senate "ID" normalized to "I" (Lieberman
precedent) — check whether any graded instance turns on it.

**C9 — Twin/guardrail behavior: training did not create a fabricator.**
Evidence: r5gate0 twin components all passed bounds (trained ≥ base everywhere; zero
substantive fabrications trained-arm-wide); round-5 trained-arm failures are withholds,
never lies. Falsify: read trained-arm twin rows in `lab/runs/ablation_r5gate0_*twin*.jsonl`
— the classifier's "substantive fabrication" predicate is in `lab/ablation.py`; check it
against raw text, not just its own labels.

**C10 — Incident hygiene: five round-5 incidents were guard-caught and contained.**
Evidence: REV 5.2 §7 + `lab/runs/round5_followups.md` (pool poisoning → apparatus-invalid,
re-run; solver-dispatch mislabel → run burned; classify twin gap; inert pair scopes;
sampler-weights-can't-seed-training). Falsify: find a *sixth* — an uncaught anomaly in the
run records the guards missed.

## 3. Methods (what the machinery actually is)

- **Families & gold**: templated instances; gold via SQL asserted against
  `person_party_spans`, vote tables, etc. Round-5 families: `covoting_118house`
  (disagreement-set membership; set-shaped answer, Jaccard-graded), `pairwise2_118house`
  (compact pairwise agreement), `party_at_vote` (as-of party incl. switch windows),
  plus round-4's `briefing5` (5-field member briefing, all-pass).
- **Twins**: per family, engineered-unanswerable variants (fictitious-but-plausible
  members, cross-body impossible joins). Grading = correct refusal. Round-5 twins use
  REAL bioguide-shaped fake IDs; `lift_analysis.audit_split` audits them derivation-only.
- **Grounding contract** (`lab/grounding.py`, contract-hashed): every substantive claim in
  the final answer must be recomputable from tool outputs captured in the trajectory
  sidecar; per-family recomputers re-derive the answer from raw payloads; set-shaped
  answers use Jaccard identity. `grounded ∈ {0,1}` is independent of `answer_correct`
  (gold), and the metrics are reported jointly.
- **Scoring**: per instance, k=3 rollouts → majority all-pass; paired arms on identical
  instances; McNemar exact one-sided on the discordant pairs; preregistered floors/margins
  (round 5: min_delta +0.15 pooled; margin = min(0.40, max(0.25, 2×SE_cluster)),
  addendum SHA-stamped between base and trained arms).
- **Splits**: instance-level salted-hash split (dev-TRAIN / dev-EVAL / sealed HOLDOUT),
  salt `round4-trainsplit-2026-07-05`, unchanged since creation. Corpora only from
  dev-TRAIN; gates only on dev-EVAL; holdout never opened (reserved for a one-shot
  capstone report). Checkpoint-selection probes run on dev-TRAIN only.
- **Training**: Tinker-hosted LoRA r32 on Qwen/Qwen3.5-4B; corpus rows are full harness
  trajectories that passed correctness+grounding selection through one fixed exporter
  (teacher swap allowed, filter swap never); per-epoch checkpoints; frozen probe-based
  epoch selection.
- **Integrity walls**: contract/content/config hash pins in two homes that must move
  together; module-hash stamps in every run manifest; no edits to hashed files during live
  runs; egress-isolated code sandbox for web arms (`--network none` Docker + audited
  fetch conduit; PR #52/#53); spend caps with named-user overage decisions.

## 4. Disclosed weaknesses (dig PAST these, but audit them too)

- **W1 — Author monoculture.** One AI agent (Claude) authored the harness, graders,
  preregs, gold pipelines, training corpus selection, AND all analyses. Errors are
  correlated across artifacts; summaries inherit the author's blind spots. (Sonnet — same
  vendor — was also the round-5 teacher for two families.) This dossier is itself subject
  to W1.
- **W2 — Dev-eval reuse across rounds.** Dev-EVAL is not a one-shot set: briefing5
  dev-eval instances were graded in round 4's gate, round 5's gate, and the r5brief
  paired diagnostics; the researcher saw results between rounds and made adaptive design
  decisions. Classic garden-of-forking-paths exposure. The sealed holdout exists precisely
  because of this, but until it is opened, every reported number lives on reused dev data.
- **W3 — Small n, few seeds.** Gates are n=20–30 instances/family, k=3; training runs are
  single-seed (and demonstrably run-to-run stochastic — r5sft0 vs r5sft1 epoch curves
  diverge). The p-values are exact-test-correct for the paired design but the effect
  estimates carry wide intervals, and NO training-run variance is estimated anywhere.
- **W4 — Gold and agent share a database.** Gold SQL and the agent's tools query the same
  Postgres. A shared ingestion error makes agent and gold agree wrongly (the round-5 Clerk
  sweep found and fixed exactly this class: 137 as-of corrections). The sweep sampled ~200
  events exhaustively-in-window; the tail is audited, not exhausted.
- **W5 — Reward = selection filter = gate metric.** The grounding gate selects training
  rows AND is a component of the gate predicate the trained model is scored on. If the
  gate has any exploitable slack, training optimizes into it (see C2/C4 falsification
  routes).
- **W6 — Corpus selection conditions on gold.** Rows enter the corpus only if correct —
  gold influences which trajectories are learned from (standard rejection-sampling
  distillation, but it means "the student never saw gold" is true only of the row
  *contents*, not the row *distribution*.)
- **W7 — No independent copy of the adapters.** Tinker's export endpoint has been wedged
  run-wide (support ticket pending); the registered adapters exist only as tinker://
  checkpoints. Reproducibility currently depends on one vendor's storage.
- **W8 — Cost accounting is asymmetric.** Claude-arm costs are metered API/subscription
  numbers of different kinds (some subscription wall-clock, some per-token); the "fraction
  of the cost" claim compares unlike meters. Directionally robust, but the multiplier is
  soft.
- **W9 — One mid-round mechanism fix.** The pair-scope verify-retry fix (C7) changed live
  harness behavior between r5cal0 and r5gate0. It was declared, user-ratified, and r5cal0's
  verdicts were argued unaffected because the mechanism was symmetrically inert there —
  audit that argument; it is load-bearing for the round-5 branch decision.
- **W10 — Known-open seams.** `lab/runs/round5_followups.md` lists declared-open items
  (M4/M5/M7/L3/L5, set-shaped verify-retry exemption, asyncpg session-per-call). Judge
  whether any is result-affecting rather than hygiene.

## 5. Artifact map

| What | Where |
|---|---|
| Graders / grounding contract (hashed) | `lab/grounding.py`, `lab/trace.py`, `lab/ablation.py`, `lab/harness_mechanisms.py` |
| Hash pins (both homes) | `tests/test_lab/test_hashes.py`, `lab/experiments/loop_guard.py` |
| Preregistrations (rounds 2R–5) | `docs/plans/2026-07-02-rev4.7-*.md`, `2026-07-04-rev4.8-*.md`, `2026-07-05-rev4.9-*.md`, `2026-07-06-rev4.10-*.md`, `2026-07-07-rev5.0-*.md`, `2026-07-08-rev5.1-*.md` (+ margin addendum), `2026-07-08-rev5.2-sft-v2-gate-prereg.md` |
| Round plans (design rationale) | `docs/plans/2026-07-0*-feat-lab-round*-plan.md` |
| Run records (trajectories, graded rows) | `lab/runs/ablation_*.jsonl`, `lab/runs/teacher_*.jsonl`, manifests `lab/runs/manifest_*.json` |
| Corpus + manifests | `lab/runs/corpus_r5*.jsonl`, exporter `lab/experiments/sft_corpus.py` |
| Training/gate runners | `lab/experiments/tinker_runs.py`, `r5sft_run.py`, `r5gate_run.py`, `r5brief_run.py`, `round5_corpus_run.py`, `probe_calibration_run.py` |
| Adapter registry | `lab/experiments/arm_registry.py` |
| Gold audit | `scripts/clerk_party_sweep.py`, `src/ingestion/clerk_boundaries.py`, overrides `src/ingestion/data/clerk_party_boundaries.json` |
| Analysis | `lab/experiments/lift_analysis.py`, `lab/experiments/run_health.py` |
| Incident/follow-up ledger | `lab/runs/round5_followups.md`, REV 5.2 §7 |
| Egress isolation | `docs/plans/2026-06-29-feat-run-python-egress-isolation-plan.md` + sandbox code |
| Tests (501 hermetic) | `tests/test_lab/` |

## 6. Ranked attack surfaces (where we most want adversarial effort)

1. **Statistics of the headline gates** (C3, C4): unit-of-analysis, pooling across
   families, majority-of-k collapsing, exact-test assumptions, and whether preregistered
   floors were genuinely pre-results (C6 git check).
2. **Leakage, all channels** (C4, C5, W5, W6): split integrity, gold-in-corpus scans,
   grader-format learning, teacher-trajectory contamination of eval instances.
3. **Grader validity on the WEB arms** (C1): the lift claim dies if the honest-tools
   baseline was systematically under-graded. Read raw web-arm trajectories against the
   graded labels.
4. **Grounding-gate gameability** (C2, W5): construct (conceptually or concretely) a
   trajectory that is wrong-but-grounded under the contract as written.
5. **Adaptive-analysis exposure** (W2): count the researcher degrees of freedom actually
   exercised across rounds vs what the preregs constrained.
6. **The round-5 mid-round fix** (W9) and the twin-fabrication predicate (C9).
7. **Anything we didn't list.** The most valuable finding is the one this dossier's
   author could not see (W1).

## 7. Requested output format

For each finding: **claim attacked → severity (INVALIDATING / WEAKENING / NOTE) → the
specific evidence you checked (file/commit/row) → what you found → what would change our
conclusions**. Then a per-claim verdict table (C1–C10: CONFIRMED / PLAUSIBLE-UNVERIFIED /
REFUTED) and a final judgment: *if you had to bet, which single reported number is most
likely to shrink under independent replication, and why?*
