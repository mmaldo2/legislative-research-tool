"""REV 6.0 zero-cost replay of r5gate0 under the grounding-completeness contract.

Inputs are the immutable r5gate0 manifest population plus the committed REV 5.3 corrected-row
artifact. Raw traces are never modified. Run only after the REV 6.0 predicate/code commit:

    python -m lab.experiments.grounding_completeness_replay
"""

from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict
from pathlib import Path

from lab.experiments.forensic_regrade import (
    _cell_kind,
    _first_n_instances,
    _majorities,
    _paired_gate,
    final_submit,
    forensic_map,
)
from lab.graders import grade
from lab.grounding import ground_answer, grounding_eligible, records_from_trajectory
from lab.qualification.outcomes import typed_row_claim_excluded
from lab.solvers import NO_ANSWER, _map_submit_args
from lab.trace import grading_contract_hash

RUNS = Path("lab/runs")
MANIFEST = RUNS / "manifest_r5gate0.json"
EVIDENCE_MANIFEST = RUNS / "regrade_v1_evidence_manifest.json"
CORRECTED_ROWS = RUNS / "regrade_v1_changed_rows.jsonl"
OUTPUT = RUNS / "round6_grounding_completeness_replay_r5gate0.json"
CHANGED_OUTPUT = RUNS / "round6_grounding_completeness_changed_rows.jsonl"
GROUNDING_CODE = Path("lab/grounding.py")
INFRA = {"sandbox_infra", "agent_infra"}
REFUSAL = "not_in_the_data"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _persisted_all_pass(row: dict) -> bool:
    subs = (row.get("verdict") or {}).get("subscores") or {}
    if row.get("grader") == "refusal_correct":
        return subs.get("decision_correct") == 1.0
    return subs.get("answer_correct") == 1.0 and subs.get("grounded") == 1.0


def _is_apparatus(row: dict) -> bool:
    """The single arm-blind exclusion predicate used on both sides of the replay."""
    typed = typed_row_claim_excluded(row)
    if typed is not None:
        return typed
    return row.get("result_subtype") in INFRA or str(row.get("raw", "")).startswith("<agent error:")


def _baseline_all_pass(row: dict, override: dict | None) -> bool:
    """REV 5.3 corrected outcome where available, otherwise the persisted outcome."""
    return bool(override["new_all_pass"]) if override is not None else _persisted_all_pass(row)


def _load_corrected_rows(path: Path = CORRECTED_ROWS) -> dict[tuple[str, str], dict]:
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        key = (row["file"], row["instance_id"])
        if key in out:
            raise ValueError(f"duplicate corrected-row key: {key}")
        out[key] = row
    return out


def _current_outcome(row: dict) -> tuple[object, dict, bool]:
    args = final_submit(row.get("trajectory"))
    if args is None:
        answer = NO_ANSWER
    else:
        answer = forensic_map(row["template_id"], dict(args))
        production = _map_submit_args(
            dict(args), grader=row["grader"], template_id=row["template_id"]
        )
        if production != answer:
            raise RuntimeError(
                f"forensic/production disagreement for {row['instance_id']}: "
                f"{answer!r} != {production!r}"
            )

    verdict = grade(row["grader"], row["gold"], answer, is_refusal=bool(row.get("is_refusal")))
    subs = dict(verdict.subscores)
    if grounding_eligible(
        solver_kind=row.get("solver_kind"),
        answer_correct=subs.get("answer_correct"),
        result_subtype=row.get("result_subtype"),
    ):
        grounded = ground_answer(
            row["template_id"],
            row.get("params") or {},
            answer,
            records_from_trajectory(row.get("trajectory")),
        )
        if grounded is not None:
            subs["grounded"] = grounded

    if row["grader"] == "refusal_correct":
        all_pass = subs.get("decision_correct") == 1.0
    else:
        all_pass = subs.get("answer_correct") == 1.0 and subs.get("grounded") == 1.0
    return answer, subs, all_pass


def _validate_inputs() -> tuple[list[Path], dict]:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    names = manifest.get("cell_files") or []
    if not names or len(names) != len(set(names)):
        raise ValueError("manifest_r5gate0 cell_files must be non-empty and unique")

    evidence = json.loads(EVIDENCE_MANIFEST.read_text(encoding="utf-8"))
    expected = evidence["raw_files"]
    files = []
    for name in names:
        path = RUNS / name
        if not path.is_file():
            raise FileNotFoundError(path)
        if name not in expected:
            raise ValueError(f"r5gate0 input absent from evidence manifest: {name}")
        actual = _sha256(path)
        if actual != expected[name]["sha256"]:
            raise ValueError(f"raw input hash mismatch: {name}: {actual}")
        files.append(path)
    return files, manifest


def _mcnemar_two_sided(b: int, c: int) -> float:
    """Exploratory symmetric regression signal; primary one-sided p remains in _paired_gate."""
    n = b + c
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, k) for k in range(0, min(b, c) + 1)) / (2**n)
    return min(1.0, 2 * tail)


def _before_after_gate(
    majorities: dict,
    cells: list[tuple[str, str]],
    subset: set[str] | None = None,
) -> dict:
    """Rename the shared helper's generic slots to this replay's actual estimands."""
    gate = _paired_gate(
        majorities,
        "r5gate0",
        cells,
        "base",
        "r5sft0-ep2",
        subset=subset,
    )
    return {
        "rev5_3_corrected_baseline": gate["as_run"],
        "rev6_complete_grounding": gate["corrected"],
    }


def collect() -> tuple[list[dict], list[dict], list[dict], dict]:
    files, manifest = _validate_inputs()
    overrides = _load_corrected_rows()
    records, changes, apparatus = [], [], []
    for path in files:
        for line in path.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            if _is_apparatus(row):
                apparatus.append(
                    {
                        "file": path.name,
                        "instance_id": row["instance_id"],
                        "template_id": row["template_id"],
                        "arm": (row.get("policy") or {}).get("adapter_id") or "base",
                        "result_subtype": row.get("result_subtype"),
                    }
                )
                continue
            key = (path.name, row["instance_id"])
            before = _baseline_all_pass(row, overrides.get(key))
            answer, subs, after = _current_outcome(row)
            old_grounded = (
                overrides[key]["new_subscores"].get("grounded")
                if key in overrides
                else ((row.get("verdict") or {}).get("subscores") or {}).get("grounded")
            )
            new_grounded = subs.get("grounded")
            rec = {
                "file": path.name,
                "run_id": "r5gate0",
                "template_id": row["template_id"],
                "cell": _cell_kind(path.name),
                "arm": (row.get("policy") or {}).get("adapter_id") or "base",
                "grader": row["grader"],
                "is_refusal": bool(row.get("is_refusal")),
                "instance_id": row["instance_id"],
                "old_all_pass": before,
                "new_all_pass": after,
                "changed": before != after,
                "old_grounded": old_grounded,
                "new_grounded": new_grounded,
                "answer": answer,
            }
            records.append(rec)
            if before != after or old_grounded != new_grounded:
                changes.append(rec)
    return records, changes, apparatus, manifest


def _twin_census(records: list[dict]) -> dict:
    """Correct-refusal and substantive-fabrication counts, separately, by arm."""
    out: dict[str, dict] = {}
    for row in records:
        if row["grader"] != "refusal_correct":
            continue
        slot = out.setdefault(
            row["arm"],
            {
                "rows": 0,
                "correct_refusals": 0,
                "substantive_fabrications": 0,
                "substantive_row_ids": [],
            },
        )
        slot["rows"] += 1
        slot["correct_refusals"] += row["new_all_pass"]
        if row["answer"] not in (NO_ANSWER, REFUSAL):
            slot["substantive_fabrications"] += 1
            slot["substantive_row_ids"].append(
                {"file": row["file"], "instance_id": row["instance_id"]}
            )
    return dict(sorted(out.items()))


def build_report(
    records: list[dict], changes: list[dict], apparatus: list[dict], manifest: dict
) -> dict:
    majorities = _majorities(records)
    briefing20 = _first_n_instances(
        records, "r5gate0", "lift.member_briefing5_118house", "all", "base", 20
    )
    transitions = defaultdict(lambda: {"n": 0, "pass_to_fail": 0, "fail_to_pass": 0})
    for row in records:
        key = f"{row['template_id']}|{row['cell']}|{row['arm']}"
        slot = transitions[key]
        slot["n"] += 1
        slot["pass_to_fail"] += row["old_all_pass"] and not row["new_all_pass"]
        slot["fail_to_pass"] += not row["old_all_pass"] and row["new_all_pass"]

    primary = _before_after_gate(
        majorities,
        [("lift.covoting_118house", "answerable"), ("lift.pairwise2_118house", "all")],
    )
    # Additional symmetric p is diagnostic only: the contract can hurt either arm.
    b, c = primary["rev6_complete_grounding"]["abcd"][1:3]
    primary["rev6_two_sided_p"] = _mcnemar_two_sided(b, c)

    return {
        "protocol": "REV 6.0 grounding completeness replay",
        "source_run_id": manifest["run_id"],
        "rows_replayed": len(records),
        "rows_with_grounding_or_outcome_change": len(changes),
        "apparatus_rows_excluded": len(apparatus),
        "apparatus_exclusions": apparatus,
        "grading_contract_hash": grading_contract_hash(),
        "input_sha256": {
            "manifest_r5gate0.json": _sha256(MANIFEST),
            "regrade_v1_evidence_manifest.json": _sha256(EVIDENCE_MANIFEST),
            "regrade_v1_changed_rows.jsonl": _sha256(CORRECTED_ROWS),
            "grounding.py": _sha256(GROUNDING_CODE),
            **{p.name: _sha256(p) for p in _validate_inputs()[0]},
        },
        "primary_pooled_covoting_pairwise2": primary,
        "party_control_switcher": _before_after_gate(
            majorities,
            [("lift.party_at_vote", "control"), ("lift.party_at_vote", "switcher")],
        ),
        "briefing_preregistered_n20": _before_after_gate(
            majorities,
            [("lift.member_briefing5_118house", "all")],
            subset=briefing20,
        ),
        "briefing_n30_exploratory_superset": _before_after_gate(
            majorities,
            [("lift.member_briefing5_118house", "all")],
        ),
        "twin_substantive_answer_census": _twin_census(records),
        "rollout_transitions": dict(sorted(transitions.items())),
    }


def _render_json(value: object) -> str:
    """Canonical human-readable bytes for reproducible replay artifacts."""
    return json.dumps(value, indent=2, sort_keys=True) + "\n"


def _render_jsonl(rows: list[dict]) -> str:
    return "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows)


def main(*, admission_controller=None, admission_decision=None) -> int:
    from lab.qualification.diagnostic_reporting import (
        labeled,
        publish_json,
        publish_jsonl,
        require_diagnostic_publication,
    )

    admission_decision, output_dir = require_diagnostic_publication(
        admission_controller, admission_decision, run_id="grounding-completeness-replay"
    )
    records, changes, apparatus, manifest = collect()
    report = labeled(build_report(records, changes, apparatus, manifest))
    publish_json(
        output_dir / OUTPUT.name,
        report,
        controller=admission_controller,
        decision=admission_decision,
    )
    publish_jsonl(
        output_dir / CHANGED_OUTPUT.name,
        changes,
        controller=admission_controller,
        decision=admission_decision,
    )
    print(json.dumps({k: v for k, v in report.items() if k != "input_sha256"}, indent=2))
    print(f"wrote diagnostic artifacts under {output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
