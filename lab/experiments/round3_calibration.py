"""Round 3 Phase-1 calibration (one-shot, read-only over lab/runs/r2rbrief) — four artifacts:

  1. MACHINERY VALIDATION: replaying the grade-time grounding predicate over all 240 banked rows
     must reproduce the in-record `grounded` values EXACTLY (the replay plumbing is trustworthy).
  2. BANK PIN + TIER-0 PROXY ARTIFACT for mechanism #1: detection / false-fire / coverage of the
     grounding signal on the haiku_ours briefing5 sub-population. The predicate here is the
     GRADE-TIME grounding (params-scoped) — a stated PROXY; Phase 2 re-issues the artifact with
     the real scope-from-own-retrieval mechanism function (same-import rule applies from then).
  3. POWER TABLE: paired-screen Monte Carlo from the bank's empirical per-instance outcome
     distribution (haiku flip_rate 0.65 -> pairing is the design) — power, expected discordant
     pairs, and the null-delta noise floor (min_delta) per (n, k, correction-rate).
  4. FEASIBILITY TABLE: screen wall-clock from real latency percentiles vs the ~10h envelope.

Run:  PYTHONPATH=. python -m lab.experiments.round3_calibration
Writes lab/runs/round3_{bank_pin,tier0_grounding_proxy,power_calibration}.json.
"""

import math
import random
import sys

from lab.experiments.lift_analysis import graded_correct, load_run, pair_by_instance
from lab.experiments.loop_harness import RUNS_DIR, pin_bank, tier0_replay
from lab.grounding import grounded_for_row

_BANK_RUN = "r2rbrief"
_HAIKU_OURS = ("lift.member_briefing5_118house", "claude-haiku-4-5", "ours", None)
_SIMS = 2000
_SEED = 42
_ALPHA = 0.05


def machinery_validation(rows) -> dict:
    """Replay grounded_for_row over EVERY banked row; compare to the in-record value."""
    mismatches = []
    for r in rows:
        stored = r["verdict"]["subscores"].get("grounded")
        replayed = grounded_for_row(r)
        if replayed != stored:
            mismatches.append((r["instance_id"], stored, replayed))
    return {"n_rows": len(rows), "mismatches": mismatches, "ok": not mismatches}


def _grounding_would_fire(row) -> bool | None:
    g = row["verdict"]["subscores"].get("grounded")
    return None if g is None else g < 1.0


def mcnemar_one_sided(better: int, worse: int) -> float:
    """One-sided exact binomial on the discordant pairs, H1: candidate > baseline."""
    n = better + worse
    if n == 0:
        return 1.0
    return sum(math.comb(n, i) for i in range(better, n + 1)) * (0.5**n)


def _instance_profile(reps) -> tuple[float, float]:
    """(p_correct, h_convertible) from an instance's k banked reps: h = graded-WRONG mass (a
    hallucinated answer the mechanism could flag); NO_ANSWER/errored reps are NON-convertible
    (the mechanism cannot fix a rollout that never submitted) — conservative."""
    k = len(reps)
    corr = sum(1 for r in reps if graded_correct(r) is True)
    halluc = sum(
        1
        for r in reps
        if graded_correct(r) is False and r["verdict"]["subscores"].get("answer_correct") == 0.0
    )
    return corr / k, halluc / k


def _itt_outcome(rng, p: float, k: int) -> bool:
    hits = sum(1 for _ in range(k) if rng.random() < p)
    return hits > k / 2


def power_table(profiles, *, sims=_SIMS, seed=_SEED) -> dict:
    """Monte Carlo paired screens over instances drawn (with replacement) from the bank's
    empirical (p, h) profiles — the fresh-dev-sample-per-iteration design. Candidate arm:
    p' = p + c*h (the mechanism converts a fraction c of convertible hallucinations)."""
    rng = random.Random(seed)
    out = {}
    for n in (10, 15, 20, 30):
        for k in (1, 3):
            null_deltas = []
            for c in (0.0, 0.25, 0.5, 0.75, 1.0):
                sig = 0
                disc_sum = 0.0
                delta_sum = 0.0
                deltas = []
                for _ in range(sims):
                    b = w = base_ok = cand_ok = 0
                    for _i in range(n):
                        p, h = profiles[rng.randrange(len(profiles))]
                        ob = _itt_outcome(rng, p, k)
                        oc = _itt_outcome(rng, min(1.0, p + c * h), k)
                        base_ok += ob
                        cand_ok += oc
                        if oc and not ob:
                            b += 1
                        elif ob and not oc:
                            w += 1
                    disc_sum += b + w
                    delta = (cand_ok - base_ok) / n
                    delta_sum += delta
                    deltas.append(delta)
                    if mcnemar_one_sided(b, w) < _ALPHA:
                        sig += 1
                cell = {
                    "power": sig / sims,
                    "mean_discordant": disc_sum / sims,
                    "mean_delta": delta_sum / sims,
                }
                if c == 0.0:
                    deltas.sort()
                    cell["null_delta_p95"] = deltas[int(0.95 * sims)]
                    null_deltas.append(cell["null_delta_p95"])
                out[f"n{n}_k{k}_c{c}"] = cell
    return out


def feasibility(rows) -> dict:
    lat = sorted(r["latency_ms"] / 1000.0 for r in rows if r.get("latency_ms"))
    if not lat:
        return {}
    mean = sum(lat) / len(lat)
    p50, p90 = lat[len(lat) // 2], lat[int(0.9 * len(lat))]
    table = {}
    for n in (10, 15, 20, 30):
        for k in (1, 3):
            minutes = 2 * n * k * mean / 60.0  # two arms, strictly sequential
            worst = 2 * n * k * 450.0 / 60.0  # every rollout rides the cap
            table[f"n{n}_k{k}"] = {
                "expected_min": round(minutes, 1),
                "worst_case_min": round(worst, 1),
                "screens_per_10h": round(600.0 / minutes, 1),
            }
    return {"latency_s": {"mean": mean, "p50": p50, "p90": p90, "n": len(lat)}, "screens": table}


def main(*, admission_controller=None, admission_decision=None) -> int:
    from lab.qualification.diagnostic_reporting import (
        publish_json,
        require_diagnostic_publication,
    )

    admission_decision, output_dir = require_diagnostic_publication(
        admission_controller, admission_decision, run_id="round3-calibration"
    )
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    rows, _manifest = load_run(_BANK_RUN, RUNS_DIR)
    print(f"bank {_BANK_RUN}: {len(rows)} rows loaded (audit_split + homogeneity passed)")

    mv = machinery_validation(rows)
    print(f"machinery validation: {mv['n_rows']} rows, mismatches={len(mv['mismatches'])}")
    if not mv["ok"]:
        print("  FIRST MISMATCHES:", mv["mismatches"][:5])
        return 1

    pin = pin_bank(_BANK_RUN)
    publish_json(
        output_dir / "round3_bank_pin.json",
        pin,
        controller=admission_controller,
        decision=admission_decision,
    )

    cells = pair_by_instance(rows)
    ho = cells[_HAIKU_OURS]
    ho_rows = [r for reps in ho.values() for r in reps]
    art = tier0_replay(
        ho_rows,
        _grounding_would_fire,
        label="mechanism#1 pre_submit_grounding_check (grade-time PROXY)",
        bank_pin=pin,
        predicate_note=(
            "PROXY: in-record grade-time grounding (params-scoped). Phase 2 re-issues with the "
            "runtime scope-from-own-retrieval function (same-import rule from tier 1 on)."
        ),
    )
    art["machinery_validation"] = {"n_rows": mv["n_rows"], "ok": True}
    publish_json(
        output_dir / "round3_tier0_grounding_proxy.json",
        art,
        controller=admission_controller,
        decision=admission_decision,
    )
    print(
        f"tier-0 proxy [haiku_ours]: detection={art['detection_rate_on_wrong']} "
        f"({art['detection_counts']}), false_fire={art['false_fire_rate_on_correct']} "
        f"({art['false_fire_counts']}), coverage={art['coverage']:.3f}, "
        f"failure_mass={art['failure_mass']:.3f}, net_upper_bound={art['net_upper_bound']:.3f}"
    )

    profiles = [_instance_profile(reps) for reps in ho.values()]
    flip = sum(1 for p, _h in profiles if 0.0 < p < 1.0) / len(profiles)
    print(f"profiles: {len(profiles)} instances, empirical flippable-fraction={flip:.2f}")
    pt = power_table(profiles)
    fz = feasibility(ho_rows)
    out = {
        "bank": pin,
        "n_instances": len(profiles),
        "profiles_p_h": profiles,
        "sims": _SIMS,
        "seed": _SEED,
        "alpha_one_sided": _ALPHA,
        "power": pt,
        "feasibility": fz,
    }
    publish_json(
        output_dir / "round3_power_calibration.json",
        out,
        controller=admission_controller,
        decision=admission_decision,
    )

    print("\nPOWER (one-sided McNemar, alpha=0.05) | null_p95 = min_delta noise floor")
    for n in (10, 15, 20, 30):
        for k in (1, 3):
            null_p95 = pt[f"n{n}_k{k}_c0.0"]["null_delta_p95"]
            row = "  ".join(
                f"c={c}: pw={pt[f'n{n}_k{k}_c{c}']['power']:.2f} "
                f"disc={pt[f'n{n}_k{k}_c{c}']['mean_discordant']:.1f}"
                for c in (0.25, 0.5, 0.75, 1.0)
            )
            feas = fz["screens"][f"n{n}_k{k}"]
            print(
                f"  n={n:2} k={k}: null_p95={null_p95:+.3f} | {row} | "
                f"~{feas['expected_min']}min/screen ({feas['screens_per_10h']}/10h)"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
