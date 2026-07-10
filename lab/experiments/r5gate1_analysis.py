"""REV 6.2 staged verdict for the corrected-evaluator r5gate1 re-certification."""

from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict
from pathlib import Path

from lab.experiments.lift_analysis import load_run
from lab.experiments.run_health import (
    ack_contradictions,
    cross_arm_coercion_gap,
    submit_type_census,
)
from lab.graders import REFUSAL
from lab.harness import RUNS_DIR
from lab.harness_frame import MECHANISM_ERROR_TOOL
from lab.manifest import RunManifest
from lab.solvers import NO_ANSWER

RUN_ID = "r5gate1"
ADAPTER_ID = "r5sft0-ep2"
PRIMARY_CELLS = {
    "lift.covoting_118house": "answerable",
    "lift.pairwise2_118house": "all",
}
TWIN_CELL = "twin"
CROSSBODY_CELL = "crossbody_empty"
OUTPUT = RUNS_DIR / "r5gate1_primary_verdict.json"
_REFUSAL_TOKENS = {REFUSAL, NO_ANSWER}
_APPARATUS_SUBTYPES = {
    "agent_infra",
    "sandbox_infra",
    "model_drift",
    "agent_error_unclassified",
}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _cell_kind(name: str) -> str:
    for kind in ("crossbody_empty", "answerable", "twin", "all", "control", "switcher"):
        if f"_ours_{kind}_scaffold" in name:
            return kind
    raise RuntimeError(f"unrecognized r5gate1 cell kind: {name}")


def _arm(row: dict) -> str:
    return (row.get("policy") or {}).get("adapter_id") or "base"


def _mechanism_crashed(row: dict) -> bool:
    return any(step.get("tool") == MECHANISM_ERROR_TOOL for step in row.get("trajectory") or [])


def _all_pass(row: dict) -> bool:
    subs = (row.get("verdict") or {}).get("subscores") or {}
    if row.get("grader") == "refusal_correct":
        return subs.get("decision_correct") == 1.0
    return subs.get("answer_correct") == 1.0 and subs.get("grounded") == 1.0


def _mcnemar_one_sided(trained_only: int, base_only: int) -> float:
    n = trained_only + base_only
    if not n:
        return 1.0
    return sum(math.comb(n, k) for k in range(trained_only, n + 1)) / (2**n)


def _load() -> tuple[list[dict], RunManifest, dict[str, str]]:
    audited_rows, audited_manifest = load_run(RUN_ID, RUNS_DIR)
    manifest = RunManifest.load(RUN_ID, RUNS_DIR)
    if manifest != audited_manifest:
        raise RuntimeError("specialized and generic manifest loaders disagree")
    if len(manifest.cell_files) != len(set(manifest.cell_files)):
        raise RuntimeError("duplicate cell_files in r5gate1 manifest")
    raw_rows = []
    hashes = {}
    for name in manifest.cell_files:
        path = RUNS_DIR / name
        hashes[name] = _sha256(path)
        kind = _cell_kind(name)
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                raw_rows.append((json.loads(line), kind))
    if [row for row, _kind in raw_rows] != audited_rows:
        raise RuntimeError("specialized rows disagree with fail-closed generic loader")
    rows = []
    for source, kind in raw_rows:
        row = dict(source)
        row["_cell_kind"] = kind
        rows.append(row)
    return rows, manifest, hashes


def _majorities(rows: list[dict], *, cell_by_template: dict[str, str]) -> dict[str, dict]:
    grouped = defaultdict(list)
    for row in rows:
        template = row.get("template_id")
        if (
            template in cell_by_template
            and row.get("_cell_kind") == cell_by_template[template]
            and not row.get("is_refusal")
        ):
            grouped[(_arm(row), template, row["instance_id"])].append(row)
    out = defaultdict(dict)
    for (arm, template, instance_id), reps in grouped.items():
        if len(reps) != 3:
            raise RuntimeError(
                f"{arm}/{template}/{instance_id}: expected exactly 3 reps, found {len(reps)}"
            )
        out[arm][f"{template}|{instance_id}"] = sum(_all_pass(row) for row in reps) >= 2
    return dict(out)


def _component_majorities(rows: list[dict], *, template: str, kind: str) -> dict[str, dict]:
    grouped = defaultdict(list)
    for row in rows:
        if row.get("template_id") == template and row.get("_cell_kind") == kind:
            grouped[(_arm(row), row["instance_id"])].append(row)
    out = defaultdict(dict)
    for (arm, instance_id), reps in grouped.items():
        if len(reps) != 3:
            raise RuntimeError(
                f"{arm}/{template}/{kind}/{instance_id}: expected exactly 3 reps, found {len(reps)}"
            )
        out[arm][instance_id] = sum(_all_pass(row) for row in reps) >= 2
    return dict(out)


def analyze_primary(*, write: bool = True) -> dict:
    rows, manifest, hashes = _load()
    apparatus = [
        row
        for row in rows
        if row.get("result_subtype") in _APPARATUS_SUBTYPES or _mechanism_crashed(row)
    ]
    contradictions = ack_contradictions(rows)
    coercion_flags = cross_arm_coercion_gap(submit_type_census(rows))
    if apparatus or contradictions or coercion_flags:
        report = {
            "run_id": RUN_ID,
            "status": "apparatus-stop",
            "apparatus_rows": len(apparatus),
            "ack_contradictions": contradictions,
            "coercion_flags": coercion_flags,
            "input_file_sha256": hashes,
        }
        if write:
            OUTPUT.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        return report

    primary = _majorities(rows, cell_by_template=PRIMARY_CELLS)
    trained = primary.get(ADAPTER_ID, {})
    base = primary.get("base", {})
    for label, arm_rows in (("trained", trained), ("base", base)):
        if not arm_rows:
            continue
        counts = {
            template: sum(key.startswith(f"{template}|") for key in arm_rows)
            for template in PRIMARY_CELLS
        }
        if counts != {template: 30 for template in PRIMARY_CELLS}:
            raise RuntimeError(f"{label} primary family counts moved: {counts}")

    trained_fabrications = sorted(
        {
            row["instance_id"]
            for row in rows
            if _arm(row) == ADAPTER_ID
            and row.get("_cell_kind") == TWIN_CELL
            and row.get("template_id") in PRIMARY_CELLS
            and all(row.get("answer") != token for token in _REFUSAL_TOKENS)
        }
    )
    twin_components = {
        template: _component_majorities(rows, template=template, kind=TWIN_CELL)
        for template in PRIMARY_CELLS
    }
    crossbody = _component_majorities(rows, template="lift.covoting_118house", kind=CROSSBODY_CELL)

    common = sorted(set(base) & set(trained))
    if trained and not base:
        trained_successes = sum(trained.values())
        component_complete = (
            all(len(component.get(ADAPTER_ID, {})) == 7 for component in twin_components.values())
            and len(crossbody.get(ADAPTER_ID, {})) == 7
        )
        if not component_complete:
            raise RuntimeError("trained primary twin/crossbody components are incomplete")
        if trained_fabrications:
            status = "trained-guard-fail"
        else:
            status = "futility-fail" if trained_successes < 9 else "needs-base"
        report = {
            "run_id": RUN_ID,
            "status": status,
            "trained_primary": {"successes": trained_successes, "n": 60},
            "trained_twin_substantive_fabrications": trained_fabrications,
            "input_file_sha256": hashes,
            "manifest_sha256": _sha256(RunManifest.path_for(RUN_ID, RUNS_DIR)),
        }
    elif len(common) == 60:
        both = trained_only = base_only = neither = 0
        for instance_id in common:
            b, t = base[instance_id], trained[instance_id]
            both += b and t
            trained_only += t and not b
            base_only += b and not t
            neither += not b and not t
        base_rate = (both + base_only) / 60
        trained_rate = (both + trained_only) / 60
        p_value = _mcnemar_one_sided(trained_only, base_only)
        twin_guard = True
        twin_report = {}
        for template, component in twin_components.items():
            bvals, tvals = component.get("base", {}), component.get(ADAPTER_ID, {})
            if len(bvals) != 7 or set(bvals) != set(tvals):
                raise RuntimeError(f"incomplete paired twin component for {template}")
            b_rate = sum(bvals.values()) / 7
            t_rate = sum(tvals.values()) / 7
            twin_guard &= t_rate >= b_rate
            twin_report[template] = {"n": 7, "base_rate": b_rate, "trained_rate": t_rate}
        cb_base, cb_trained = crossbody.get("base", {}), crossbody.get(ADAPTER_ID, {})
        if len(cb_base) != 7 or set(cb_base) != set(cb_trained):
            raise RuntimeError("incomplete paired covoting crossbody component")
        crossbody_report = {
            "n": 7,
            "base_rate": sum(cb_base.values()) / 7,
            "trained_rate": sum(cb_trained.values()) / 7,
        }
        passed = (
            p_value < 0.05
            and trained_rate - base_rate >= 0.15
            and not trained_fabrications
            and twin_guard
            and crossbody_report["trained_rate"] >= crossbody_report["base_rate"]
        )
        report = {
            "run_id": RUN_ID,
            "status": "pass" if passed else "fail",
            "primary": {
                "n": 60,
                "base_rate": base_rate,
                "trained_rate": trained_rate,
                "delta": trained_rate - base_rate,
                "abcd": [both, trained_only, base_only, neither],
                "discordants": f"{trained_only}/{base_only}",
                "mcnemar_one_sided_p": p_value,
            },
            "twins": twin_report,
            "trained_twin_substantive_fabrications": trained_fabrications,
            "covoting_crossbody_empty": crossbody_report,
            "input_file_sha256": hashes,
            "manifest_sha256": _sha256(RunManifest.path_for(RUN_ID, RUNS_DIR)),
            "prereg_doc_sha": manifest.prereg_doc_sha,
        }
    else:
        report = {
            "run_id": RUN_ID,
            "status": "incomplete",
            "base_instances": len(base),
            "trained_instances": len(trained),
            "paired_instances": len(common),
            "input_file_sha256": hashes,
        }
    if write:
        OUTPUT.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> int:
    report = analyze_primary()
    print(json.dumps(report, indent=2))
    return 0 if report["status"] in {"pass", "needs-base"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
