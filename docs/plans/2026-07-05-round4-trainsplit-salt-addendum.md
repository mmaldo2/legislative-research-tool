# Round 4 train/eval split-salt addendum (pre-committed)

**Date:** 2026-07-05 · **Plan:** docs/plans/2026-07-05-feat-lab-round4-rlvr-sft-pipeline-plan.md (task 1b)
**Pattern:** docs/plans/2026-07-02-round2r-split-salt-addendum.md, one round deeper.

## The commitment

- **Salt:** `round4-trainsplit-2026-07-05` (pinned in `lab/experiments/train_split.py::TRAIN_SPLIT_SALT`;
  golden-tested in `tests/test_lab/test_train_split.py`).
- **Assignment:** member-keyed within dev only — `sha256(f"{salt}:{person_id}")`, first 8 hex
  digits mod 4; buckets 0–2 → **train** (75% nominal), bucket 3 → **eval** (25%). Non-dev
  members have NO bucket (hard error) — holdout never acquires a train/eval tag.
- **Channel:** ORTHOGONAL to dev/holdout — `params["train_split"]` + manifest
  `train_split_resolved`; `params["split"]` stays `"dev"` untouched.
- **Mixed-pair rule:** two-member instances are corpus-eligible iff both members train,
  gate-eligible iff both eval; otherwise `"mixed"` — excluded from both populations and
  tallied in the corpus manifest.
- **Audit:** `lift_analysis.audit_split` re-derives BOTH salts on every load and **fails
  closed** on unrecognized declarations (the pre-round-4 silent skip is gone).

## Why committed now (before calibration, not merely before training)

Calibration outputs feed the trainee pick, the portfolio, and min_delta; if calibration sampled
all of dev, those decisions would be informed by dev-eval members — selection bias contaminating
the gate (spec-flow finding 2). The salt is therefore the round's FIRST artifact: everything
downstream (calibration = dev-train only; teacher corpus = dev-train only; gate arms =
dev-eval only) reads an already-immutable partition.

## Realized counts (live DB, 2026-07-05 — pathology check)

118-House bill-linked universe (shared by all three portfolio families): **451** members →
dev **369** → train **263** / eval **106** (71/29 realized). Pathology rule (re-salt iff either
side of any portfolio family < 25 members): **PASS** with wide margin. Any future re-salt is a
documented deviation recorded in the REV, replacement salt committed before further screening.
