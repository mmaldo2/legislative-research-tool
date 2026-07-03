"""Round 3 loop machinery (Phase 1 scope): the tier-0 replay evaluator and THE pinned blended
objective. Phase 2 adds the screen orchestrator, the two-phase journal, and the guard pre-flight.

This file is in NEITHER frozen hash and is WALLED against the autonomous loop by the whitelist
pre-flight (the loop may edit lab/harness_mechanisms.py only — never the code that evaluates it).

THE OBJECTIVE (pinned; REV 4.8 names these functions):
    pooled_ITT  = sum(correct fields) / (5 x N_answerable_rollouts)
    allpass_ITT = #(graded_correct) / N_answerable_rollouts
    objective   = pooled_ITT + 0.5 x allpass_ITT - LAMBDA_COST x mean_cost_proxy
ITT denominators are the anti-gaming property (panel C3): a NO_ANSWER / non-decomposable row
contributes 0-of-N_FIELDS, so converting a wrong answer into a non-answer can NEVER raise the
objective (worked-example-tested). Apparatus rows (infra subtype / mechanism crash) are excluded
from N symmetRICALLY in both arms — they are nobody's capability.
"""

import hashlib
from collections.abc import Callable

from lab.experiments.lift_analysis import (
    RUNS_DIR,
    criteria_correct,
    graded_correct,
    mechanism_crashed,
    rollout_cost,
)
from lab.manifest import RunManifest

# The cost term's weight, pinned Phase 1 (REV 4.8 carries it): a $1.00/rollout cost increase
# costs 0.05 objective (~5pp pooled) — a tiebreaker against runaway retry loops, never the
# dominant term at observed ours-arm costs (~$0.2-0.8/rollout).
LAMBDA_COST = 0.05

# The price-table version the cost proxy uses (lift_analysis._PRICES) — journaled per session so
# the cost term stays comparable across iterations.
PRICE_TABLE_VERSION = "lift_analysis._PRICES@2026-07-03"


def _eligible(row: dict) -> bool:
    """A rollout in the objective's N: answerable (not a refusal twin) and not apparatus."""
    return not (
        row.get("is_refusal") or graded_correct(row) is None or mechanism_crashed(row)
    )


def _n_fields(row: dict) -> int:
    gold = row.get("gold")
    return len(gold) if isinstance(gold, dict) and gold else 1


def pooled_itt(rows: list[dict]) -> tuple[float | None, int, int]:
    """The dense objective term over ITT denominators. Returns (rate | None, passed, total).
    Unlike lift_analysis.pooled_criterion_rate (which SKIPS non-decomposable rows), a
    non-decomposable eligible row (NO_ANSWER, malformed) contributes 0-of-n_fields — omission
    and destruction are never cheaper than a wrong attempt."""
    passed = total = 0
    for r in rows:
        if not _eligible(r):
            continue
        nf = _n_fields(r)
        crit = criteria_correct(r)
        total += nf
        if crit is not None:
            passed += sum(1 for v in crit.values() if v == 1.0)
    return (passed / total if total else None), passed, total


def allpass_itt(rows: list[dict]) -> tuple[float | None, int, int]:
    """The sparse headline term over the same ITT population."""
    eligible = [r for r in rows if _eligible(r)]
    n = len(eligible)
    k = sum(1 for r in eligible if graded_correct(r) is True)
    return (k / n if n else None), k, n


def mean_cost(rows: list[dict]) -> tuple[float | None, float]:
    """(mean usable rollout cost | None, coverage) over the eligible population. Coverage is
    REPORTED alongside every cost delta — salvaged rows carry cost=missing (no ResultMessage),
    and a coverage collapse must be visible, not silent."""
    eligible = [r for r in rows if _eligible(r)]
    costs = [c for c, _src in (rollout_cost(r) for r in eligible) if c is not None]
    cov = len(costs) / len(eligible) if eligible else 0.0
    return (sum(costs) / len(costs) if costs else None), cov


def objective(rows: list[dict], *, lambda_cost: float = LAMBDA_COST) -> dict:
    """THE blended objective for one arm's rows. Cost term drops out (0) when no usable costs —
    the pooled/allpass terms still order candidates; the coverage field flags the gap."""
    pooled, p_num, p_den = pooled_itt(rows)
    allp, a_num, a_den = allpass_itt(rows)
    cost, cov = mean_cost(rows)
    value = None
    if pooled is not None and allp is not None:
        value = pooled + 0.5 * allp - lambda_cost * (cost if cost is not None else 0.0)
    return {
        "objective": value,
        "pooled_itt": pooled,
        "pooled_counts": [p_num, p_den],
        "allpass_itt": allp,
        "allpass_counts": [a_num, a_den],
        "mean_cost": cost,
        "cost_coverage": cov,
        "lambda_cost": lambda_cost,
        "n_eligible": a_den,
    }


# --- tier 0: replay over a pinned bank ----------------------------------------------------------


def pin_bank(run_id: str, runs_dir=RUNS_DIR) -> dict:
    """The replay bank's identity: sha256 of the manifest + each cell file (content bytes, raw --
    jsonl artifacts are machine-written LF and never smudged; they are data, not source). The pin
    is recorded in the tier-0 artifact and the session journal header; a changed pin mid-session
    is a pre-flight hard stop."""
    files = {}
    mpath = RunManifest.path_for(run_id, runs_dir)
    files[mpath.name] = hashlib.sha256(mpath.read_bytes()).hexdigest()
    for name in RunManifest.load(run_id, runs_dir).cell_files:
        files[name] = hashlib.sha256((runs_dir / name).read_bytes()).hexdigest()
    return {"run_id": run_id, "sha256": files}


def tier0_replay(
    rows: list[dict],
    would_fire: Callable[[dict], bool | None],
    *,
    label: str,
    bank_pin: dict,
    mechanisms_module_hash: str | None = None,
    predicate_note: str = "",
) -> dict:
    """Tier-0 replay: over a bank arm's persisted rows, would the mechanism have FIRED?
    `would_fire(row) -> True (would reject the submitted answer) | False | None (cannot evaluate
    -- counts against coverage)`.

    Replay measures DETECTION, never CORRECTION: the retry never ran on banked trajectories, so
    detection x failure-mass is an UPPER BOUND on gain; false-fires on correct rows bound the
    harm side (a false-fire costs turns and risks exhaustion; the salvage semantics cap the
    damage at the original answer). Go/no-go reads the NET: max_gain must clear min_delta after
    the harm bound. The replayed predicate and the runtime interceptor must be the SAME imported
    function (asserted in tests) from tier 1 onward; a proxy predicate must say so in
    predicate_note."""
    wrong = [r for r in rows if graded_correct(r) is False]
    correct = [r for r in rows if graded_correct(r) is True]
    evaluable = [r for r in rows if graded_correct(r) is not None]

    def _rate(pop):
        fired = [would_fire(r) for r in pop]
        known = [f for f in fired if f is not None]
        hits = sum(1 for f in known if f)
        return hits, len(known), len(pop)

    d_hits, d_known, d_total = _rate(wrong)
    f_hits, f_known, f_total = _rate(correct)
    n_eval = len(evaluable)
    failure_mass = len(wrong) / n_eval if n_eval else 0.0
    detection = d_hits / d_known if d_known else None
    false_fire = f_hits / f_known if f_known else None
    coverage = (d_known + f_known) / n_eval if n_eval else 0.0
    max_gain = (detection or 0.0) * failure_mass
    # harm bound: every false-fire risks converting a correct row into an exhaustion loss; with
    # answer-preserving salvage the realistic bound is ~0, but we report the raw fire mass.
    max_harm = (false_fire or 0.0) * (len(correct) / n_eval if n_eval else 0.0)
    return {
        "label": label,
        "bank": bank_pin,
        "mechanisms_module_hash": mechanisms_module_hash,
        "predicate_note": predicate_note,
        "n_rows": len(rows),
        "n_evaluable": n_eval,
        "detection_rate_on_wrong": detection,
        "detection_counts": [d_hits, d_known, d_total],
        "false_fire_rate_on_correct": false_fire,
        "false_fire_counts": [f_hits, f_known, f_total],
        "coverage": coverage,
        "failure_mass": failure_mass,
        "max_plausible_gain": max_gain,
        "max_plausible_harm": max_harm,
        "net_upper_bound": max_gain - max_harm,
        "caveat": "detection is an UPPER BOUND on gain: correction rate is unknowable from replay",
    }
