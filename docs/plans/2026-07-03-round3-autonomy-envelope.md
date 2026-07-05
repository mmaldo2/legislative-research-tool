# Round 3 Autonomy Envelope (pre-registered, REV-doc discipline)

Status: ACTIVE once committed; its blob sha is pinned in every autonomous session's journal
header. Changing this document mid-session is a wall violation; between sessions it is a human
edit with a journaled rationale. Governs UNSUPERVISED loop sessions only (supervised sessions
follow the same mechanics with the user present; iterations 1–2 were supervised).

## 1. Grant (per session)

- ≤ **12 iterations** OR ≤ **10 hours** wall-clock, whichever first (journal-derived counters —
  restart-proof). Realistic throughput at current caps: **~3 tier-1 screens** + any number of
  tier-0-killed candidates (those cost seconds).
- **haiku-only** rollouts; **dev split only**; template `lift.member_briefing5_118house`.
- Backend agent-sdk, strictly sequential; per-iteration abort budget **7h** (worst case at the
  600s cap: 2 arms × 20 × 600s ≈ 6.7h); a screen exceeding it is killed, journaled ABANDONED.
- Session cap defaults (journaled in each INTENT): **timeout_s = 600 both arms** (iteration-2
  precedent; parity), n=20, k=1, fresh instance seed per iteration, min_delta = 0.20,
  discordant floor ≥ 8, guards: over_refusal_delta ≤ +0.10, completion_delta ≥ −0.10,
  cost-coverage reported, any mechanism crash ⇒ screen invalid-apparatus.

## 2. Walls

**Coded (loop_guard.preflight, run before every iteration):** walled-file byte pins vs the
session header (every `lab/**.py` except `harness_mechanisms.py`); cumulative commit scope
`session_start..HEAD` ⊆ {`lab/harness_mechanisms.py`, `docs/loops/**`}; contract hash ==
`094ee8c4…`; dataset fingerprint == header pin (cross-screen ingestion wall); replay-bank pin
unchanged; iteration/hour caps; wall-vs-monotonic divergence (> 0.25h ⇒ OS suspend, surface);
session lockfile held. Structural (no check needed): pre-round-3 manifests are non-resumable by
module-hash growth; `stamp_hashes` guards within-run drift.

**Convention (few, explicit):** no holdout access, ever. No grader/tolerance/gold edits, ever.
No ingestion during sessions. Named likely accidental crossings, all PROHIBITED: "fixing" a
bug in `grounding.py` or any contract file (surface it instead); enriching feedback with values,
counts, or method-of-answer hints (the runtime guard backstops this); re-running with
`split=all` or `holdout` "for more instances"; touching the r2rbrief bank artifacts.

## 3. The loop's mutable surface & candidate space

- Editable: `lab/harness_mechanisms.py` (registry entries — pure functions) and feedback
  TEXT within them (guard-constrained). One mechanism change per candidate, copy-and-adapt.
- Strategy pins (2026-07-03 discussion, user-ratified): **haiku is the optimization substrate**
  (measurable gradient at dev-screen prices; sonnet's 92%-ceiling gradient is unmeasurable at
  n=20 — sonnet is measured ONCE per promoted mechanism, in the REV 4.8 powered run, which also
  answers the HarnessForge matched-pair question). Iteration-2 lesson pinned: haiku fails by
  METHOD (systematic bugs; detect-and-retry hits a wall — ~29% per-fire correction), sonnet by
  SLIP. Feedback-variant candidates that license a FRESH derivation path are in-scope for the
  loop; **method-scaffolding mechanisms need a new frame slot = stop-and-surface (expected,
  not exceptional)**. Detection value stands regardless of correction (round-4 data selection).
- Survivor convention: k=2 — each session seeds copy-and-adapt from the two best journaled
  objectives (currently psgc-v1 1.151 [screen-1 conditions] + baseline).

## 4. Iteration protocol (per candidate)

1. Pre-flight (coded). Any failure ⇒ stop-and-surface, never proceed.
2. Edit `harness_mechanisms.py`; run its test battery + the frame guard tests.
3. **INTENT entry + commit — BEFORE tier 0** (replay-killed candidates stay attributable).
   INTENT carries: candidate description, config id+hash, mechanisms-module hash, commit sha,
   full screen pre-registration.
4. Tier 0 over the pinned bank (same-core predicate). Gate: net ceiling ≥ min_delta, else
   RESULT `tier0_no_go` and next candidate.
5. Tier 1 paired screen (one run_id, config-tagged arms, in-memory instance reuse).
6. Analysis per the INTENT; RESULT entry (journal committed per iteration).
7. Promotion rule: McNemar one-sided p < 0.05 AND Δ ≥ min_delta AND guards within tolerance
   AND objective delta positive ⇒ **stop-and-surface** (tier 2 is a user decision).

## 5. Stop-and-surface triggers

Promotion threshold reached · any pre-flight failure · would-need frame/slot change · ≥2
consecutive invalid-apparatus screens · envelope breach · torn journal · anything touching the
contract surface. Surfacing = write the state to the journal, stop cleanly, report.

## 6. Session mechanics

- **Sleep-between-screens** (economics directive): the session's main context wakes on long
  scheduled intervals — launch screen, sleep ~the screen's expected duration, wake, analyze,
  decide, journal, next. No live babysitting of a 3.5h screen.
- Crash-resume rule: a crashed screen's run_id is ABANDONED (journaled) and the iteration
  re-runs under a fresh run_id; never `--resume` across a mechanism edit (structurally blocked
  anyway).
- Windows checklist before an overnight session: Docker Desktop healthy; Postgres container up;
  **disable sleep** (`powercfg /change standby-timeout-ac 0` — manual, restore after); no
  ingestion jobs scheduled; parallel sessions must not touch lab-imported paths (worktrees).

## 7. Resource economics (user directive 2026-07-03, standing process)

- **Build-lane tags** on all plans: `codex-ok` (product code, isolated scripts, docs —
  delegable to Codex via the adapter/CLI path) vs `claude-core` (lab contract surface, guards,
  statistical machinery — verification cost dominates; single-head).
- **Model-tiering**: top tier for scoping/planning/review panels; Sonnet for mechanical
  execution phases; Haiku-pinned research subagents.
- Loop sessions use the sleep-between-screens pattern above; powered (tier-2) runs remain
  rationed to one per promoted mechanism, REV-pre-registered, user-gated.

## 8. Current state at activation

Journal: `docs/loops/round3-loop-journal.jsonl` (iterations 1–2 complete: psgc-v1 primary-pass/
guard-breach; psgc-v2 null — correction, not detection, is the binding constraint). Bank pin:
`lab/runs/round3_bank_pin.json`. Calibration: `lab/runs/round3_power_calibration.json`.
Contract `094ee8c4…` / content `d731706a…` (normalized pins).
