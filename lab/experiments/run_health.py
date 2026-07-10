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
    for f in sorted(glob.glob(f"lab/runs/teacher_{run_id}_*.jsonl") +
                    glob.glob(f"lab/runs/ablation_{run_id}_*.jsonl")):
        for line in open(f, encoding="utf-8"):
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue  # torn tail
    return rows


def _keepable(r: dict) -> bool | None:
    """None = not corpus-eligible by design (crossbody / apparatus) — excluded both sides."""
    if r.get("result_subtype") in _APPAR:
        return None
    if (r.get("params") or {}).get("kind") == "crossbody_empty":
        return None
    if r.get("is_refusal"):
        return bool((r.get("verdict") or {}).get("passed"))
    return training_reward_for_row(r) == 1


def _tool_err(r: dict) -> bool:
    traj = r.get("trajectory") or []
    errs = sum(1 for s in traj if isinstance(s.get("result"), str)
               and s["result"].lstrip().startswith('{"error"'))
    oks = sum(1 for s in traj if isinstance(s.get("result"), str)
              and s.get("tool") not in ("submit_answer", "run_python")
              and not s["result"].lstrip().startswith('{"error"'))
    return errs >= 2 and oks == 0


def _keep_rate(rows: list[dict]) -> float | None:
    marks = [k for k in (_keepable(r) for r in rows) if k is not None]
    return (sum(marks) / len(marks)) if marks else None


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
    tail = rows[-a.window:]
    head = rows[: a.window]
    tail_keep = _keep_rate(tail)
    head_keep = _keep_rate(head)
    tool_err = sum(1 for r in tail if _tool_err(r)) / len(tail)
    costs = [r.get("cost") for r in tail if isinstance(r.get("cost"), (int, float))]
    cost_ep = (sum(costs) / len(costs)) if costs else None

    why = []
    if tool_err > 0.30:
        why.append(f"tool_err {tool_err:.2f} (dead-pool signature)")
    if (head_keep is not None and tail_keep is not None
            and head_keep >= 0.2 and tail_keep < 0.5 * head_keep):
        why.append(f"tail keep {tail_keep:.2f} vs head {head_keep:.2f} (collapse)")
    if cost_ep is not None and a.cost_floor is not None and cost_ep < a.cost_floor:
        why.append(f"cost/ep {cost_ep:.4f} < floor (wrong-solver signature)")
    if cost_ep is not None and a.cost_ceil is not None and cost_ep > a.cost_ceil:
        why.append(f"cost/ep {cost_ep:.4f} > ceil")

    def fmt(v):
        return "na" if v is None else f"{v:.3f}"

    verdict = "OK" if not why else "BREACH: " + "; ".join(why)
    print(f"HEALTH {a.run_id} rows={len(rows)} tail_keep={fmt(tail_keep)} "
          f"head_keep={fmt(head_keep)} tool_err={tool_err:.2f} cost_ep={fmt(cost_ep)} "
          f"verdict={verdict}")


if __name__ == "__main__":
    main()
