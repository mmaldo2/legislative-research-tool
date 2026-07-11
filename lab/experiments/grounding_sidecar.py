"""Dev-screen grounding sidecar (Round 2R Phases 1-3 interim; NON-FROZEN).

Computes ``grounded`` POST-HOC over persisted trajectories — grounding is a pure function of
``(template_id, params, answer, trajectory)`` — so the parser hardens against real dev-screen
data BEFORE ``lab/grounding.py`` joins the contract hash at the REV 4.7 freeze. Zero trace
fields, zero hash movement: dev rows stay byte-identical v1; this script's OUTPUT (a separate
JSON artifact) carries the interim signal.

Provenance: every output is stamped with ``grounding_code_hash = sha256(grounding.py)`` so two
sidecar artifacts produced by different parser drafts are never mutually indistinguishable
(architecture-review P3). At the freeze the same computation moves into ``solve_grade_write``
and this script becomes redundant for new runs.

Usage:
    uv run python -m lab.experiments.grounding_sidecar --run-id <id>
"""

import argparse
import hashlib
from collections import Counter
from pathlib import Path

from lab.grounding import grounded_for_row
from lab.harness import RUNS_DIR


def grounding_code_hash() -> str:
    return hashlib.sha256((Path(__file__).parents[1] / "grounding.py").read_bytes()).hexdigest()


def sidecar_rows(rows: list[dict]) -> list[dict]:
    """One output row per input trace row: identity keys + the interim grounded value."""
    out = []
    for r in rows:
        subs = (r.get("verdict") or {}).get("subscores") or {}
        out.append(
            {
                "instance_id": r.get("instance_id"),
                "template_id": r.get("template_id"),
                "model": (r.get("policy") or {}).get("model"),
                "surface": (r.get("policy") or {}).get("surface"),
                "is_refusal": r.get("is_refusal"),
                "result_subtype": r.get("result_subtype"),
                "answer_correct": subs.get("answer_correct"),
                "grounded": grounded_for_row(r),
            }
        )
    return out


def within_arm_2x2(out_rows: list[dict]) -> dict:
    """Per (template, model, surface): the grounded x correct 2x2 + coverage rate. The
    validation-gate view: g0c0 (ungrounded-wrong = confident hallucination) and g1c0
    (grounded-wrong = honest error) must BOTH be materially non-zero for the signal to
    validate (plan §Signal validation); coverage guards a mostly-None column."""
    cells: dict[tuple, Counter] = {}
    for r in out_rows:
        if r["is_refusal"] or r["answer_correct"] is None:
            continue
        key = (r["template_id"], r["model"], r["surface"])
        c = cells.setdefault(key, Counter())
        g, ac = r["grounded"], r["answer_correct"]
        if g is None:
            c["grounded_none"] += 1
            continue
        c["covered"] += 1
        gi, ci = int(g == 1.0), int(ac == 1.0)
        c[f"g{gi}c{ci}"] += 1
    return {
        "|".join(map(str, k)): {
            **dict(v),
            "coverage": (v["covered"] / (v["covered"] + v["grounded_none"]))
            if (v["covered"] + v["grounded_none"])
            else None,
        }
        for k, v in cells.items()
    }


def main(argv=None, *, admission_controller=None, admission_decision=None) -> int:
    p = argparse.ArgumentParser(description="Interim grounding sidecar (pre-freeze dev screens)")
    p.add_argument("--run-id", required=True)
    args = p.parse_args(argv)

    from lab.qualification.diagnostic_reporting import (
        labeled,
        publish_json,
        require_diagnostic_publication,
    )

    admission_decision, output_dir = require_diagnostic_publication(
        admission_controller, admission_decision, run_id=args.run_id
    )

    from lab.experiments.lift_analysis import load_run  # manifest + drift triage + homogeneity

    rows, _manifest = load_run(args.run_id, RUNS_DIR)
    out_rows = sidecar_rows(rows)
    artifact = labeled(
        {
            "run_id": args.run_id,
            "grounding_code_hash": grounding_code_hash(),
            "n_rows": len(out_rows),
            "within_arm_2x2": within_arm_2x2(out_rows),
            "rows": out_rows,
        }
    )
    out_path = output_dir / f"grounded_sidecar_{args.run_id}.json"
    publish_json(
        out_path,
        artifact,
        controller=admission_controller,
        decision=admission_decision,
    )
    print(f"wrote {out_path} (grounding_code_hash={artifact['grounding_code_hash'][:12]}...)")
    for cell, counts in artifact["within_arm_2x2"].items():
        print(f"  {cell}: {counts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
