"""Semantic run-health check for live lab runs (round-5 workflow hardening, user-directed
2026-07-08). The incident class this exists for: a run whose PROCESS is alive and whose LOG
is clean while its ROWS degrade — the r5teach0 pool wedge ran 90+ minutes inside a "healthy"
run; the r5teach1 wrong-solver run looked fine except every episode was 10x too cheap.

Reads the trace rows for a run_id and prints ONE machine-readable line:
    HEALTH <run_id> rows=N tail_keep=X head_keep=Y tool_err=Z cost_ep=C verdict=OK|BREACH:<why>

Breach rules (mechanical; a Monitor greps for 'BREACH'):
  - tool_err: fraction of the last WINDOW rows with >=2 error-shaped tool results and zero
    successful retrievals (the dead-pool signature) — breach > 0.30
  - tail collapse: tail keep-rate < 0.5 x head keep-rate when head had signal (>= 0.2)
    (excludes by-design crossbody exclusions from both sides)
  - cost profile: mean per-episode cost in the tail outside [floor, ceil] when bounds given
    (the wrong-solver signature: claude episodes ~10x qwen sampling cost)

Usage: python -m lab.experiments.run_health <run_id> [--window 40] [--cost-floor F]
       [--cost-ceil C]
"""

import argparse
import glob
import json

from lab.experiments.sft_corpus import training_reward_for_row

_APPAR = ("sandbox_infra", "agent_infra")
_WINDOW = 40


def _rows(run_id: str) -> list[dict]:
    rows = []
    for f in sorted(
        glob.glob(f"lab/runs/teacher_{run_id}_*.jsonl")
        + glob.glob(f"lab/runs/ablation_{run_id}_*.jsonl")
    ):
        for line in open(f, encoding="utf-8"):
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue  # torn tail
    return rows


def _keepable(r: dict) -> bool | None:
    """None = not corpus-eligible by design (crossbody / apparatus) — excluded both sides."""
    from lab.qualification.outcomes import typed_row_claim_excluded

    typed = typed_row_claim_excluded(r)
    if typed is True:
        return None
    if r.get("result_subtype") in _APPAR:
        return None
    if (r.get("params") or {}).get("kind") == "crossbody_empty":
        return None
    if r.get("is_refusal"):
        return bool((r.get("verdict") or {}).get("passed"))
    return training_reward_for_row(r) == 1


def _tool_err(r: dict) -> bool:
    traj = r.get("trajectory") or []
    errs = sum(
        1
        for s in traj
        if isinstance(s.get("result"), str) and s["result"].lstrip().startswith('{"error"')
    )
    oks = sum(
        1
        for s in traj
        if isinstance(s.get("result"), str)
        and s.get("tool") not in ("submit_answer", "run_python")
        and not s["result"].lstrip().startswith('{"error"')
    )
    return errs >= 2 and oks == 0


def _keep_rate(rows: list[dict]) -> float | None:
    marks = [k for k in (_keepable(r) for r in rows) if k is not None]
    return (sum(marks) / len(marks)) if marks else None


# --- REV 5.3 census guards (external review 2026-07-09, remediation item 4) ----------------------


def _is_recorded_ack(result) -> bool:
    if not isinstance(result, str):
        return False
    try:
        payload = json.loads(result)
    except (ValueError, TypeError):
        return False
    return isinstance(payload, dict) and payload.get("status") == "recorded"


def ack_contradictions(rows: list[dict]) -> int:
    """Rows carrying an ACKNOWLEDGED submit that persisted as __no_answer__ — the S3
    signature. Would have read 279 on r5gate0; any nonzero count is a BREACH."""
    n = 0
    for r in rows:
        if r.get("answer") != "__no_answer__":
            continue
        if any(
            o.get("tool") == "submit_answer" and _is_recorded_ack(o.get("result"))
            for o in r.get("trajectory") or []
        ):
            n += 1
    return n


def submit_type_census(rows: list[dict]) -> dict:
    """Per-arm census of argument TYPES for every submit field — the S1 detector: a field
    whose type distribution differs across arms (e.g. refused str-vs-bool) is exactly the
    coercion asymmetry that suppressed the r5gate0 base arm."""
    census: dict = {}
    for r in rows:
        arm = (r.get("policy") or {}).get("adapter_id") or "base"
        for o in r.get("trajectory") or []:
            if o.get("tool") != "submit_answer":
                continue
            for field, value in (o.get("arguments") or {}).items():
                # `refused` censuses at VALUE level: r5gate0's asymmetry was str-vs-str
                # ('False' base-only vs 'True' both arms) — type alone cannot see it.
                typ = type(value).__name__
                if field == "refused":
                    typ = f"{typ}:{str(value).strip().lower()[:8]}"
                key = f"{arm}|{field}|{typ}"
                census[key] = census.get(key, 0) + 1
    return dict(sorted(census.items()))


def cross_arm_coercion_gap(census: dict) -> list[str]:
    """Flags fields whose type mix differs across arms (>25pp gap in any type share)."""
    by_arm_field: dict = {}
    for key, n in census.items():
        arm, field, typ = key.split("|")
        by_arm_field.setdefault(field, {}).setdefault(arm, {})[typ] = n
    flags = []
    for field, arms in by_arm_field.items():
        if len(arms) < 2:
            continue
        types = {t for d in arms.values() for t in d}
        for t in types:
            shares = {a: d.get(t, 0) / max(sum(d.values()), 1) for a, d in arms.items()}
            if max(shares.values()) - min(shares.values()) > 0.25:
                flags.append(f"{field}:{t} type-share gap {shares}")
    return flags


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("run_id")
    ap.add_argument("--window", type=int, default=_WINDOW)
    ap.add_argument("--cost-floor", type=float, default=None)
    ap.add_argument("--cost-ceil", type=float, default=None)
    a = ap.parse_args()

    rows = _rows(a.run_id)
    if not rows:
        print(f"HEALTH {a.run_id} rows=0 verdict=OK (no rows yet)")
        return
    tail = rows[-a.window :]
    head = rows[: a.window]
    tail_keep = _keep_rate(tail)
    head_keep = _keep_rate(head)
    tool_err = sum(1 for r in tail if _tool_err(r)) / len(tail)
    costs = [r.get("cost") for r in tail if isinstance(r.get("cost"), (int, float))]
    cost_ep = (sum(costs) / len(costs)) if costs else None

    why = []
    contradictions = ack_contradictions(rows)
    if contradictions:
        why.append(f"{contradictions} ack'd-submit-persisted-as-no-answer rows (S3 signature)")
    for flag in cross_arm_coercion_gap(submit_type_census(rows)):
        why.append(f"coercion asymmetry: {flag}")
    if tool_err > 0.30:
        why.append(f"tool_err {tool_err:.2f} (dead-pool signature)")
    if (
        head_keep is not None
        and tail_keep is not None
        and head_keep >= 0.2
        and tail_keep < 0.5 * head_keep
    ):
        why.append(f"tail keep {tail_keep:.2f} vs head {head_keep:.2f} (collapse)")
    if cost_ep is not None and a.cost_floor is not None and cost_ep < a.cost_floor:
        why.append(f"cost/ep {cost_ep:.4f} < floor (wrong-solver signature)")
    if cost_ep is not None and a.cost_ceil is not None and cost_ep > a.cost_ceil:
        why.append(f"cost/ep {cost_ep:.4f} > ceil")

    def fmt(v):
        return "na" if v is None else f"{v:.3f}"

    verdict = "OK" if not why else "BREACH: " + "; ".join(why)
    print(
        f"HEALTH {a.run_id} rows={len(rows)} tail_keep={fmt(tail_keep)} "
        f"head_keep={fmt(head_keep)} tool_err={tool_err:.2f} cost_ep={fmt(cost_ep)} "
        f"verdict={verdict}"
    )


if __name__ == "__main__":
    main()
