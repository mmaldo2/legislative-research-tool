"""REV 6.2 staged paid runner. Importing this module never starts a paid call.

Examples (only after explicit user spend authorization):
    python -m lab.experiments.r5gate1_run primary trained --approve-arm-cap-usd 20
    python -m lab.experiments.r5gate1_run primary base --approve-arm-cap-usd 20
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from lab.ablation import run_matrix
from lab.experiments.arm_registry import adapter as registered_adapter
from lab.experiments.r5gate1_analysis import RUN_ID, analyze_primary
from lab.experiments.round6_twin_intake import verify_committed_intake
from lab.harness import RUNS_DIR
from lab.harness_frame import SCAFFOLD_PSGC_V1
from lab.manifest import RunManifest
from lab.trace import normalized_file_bytes

PREREG = Path("docs/plans/2026-07-10-rev6.2-r5gate1-recert-prereg.md")
PREREG_SHA = "9b62dac5645ba6bcf76a76883665b58d4b77cd92"  # git blob SHA
GATE_SEED = 4630
ARM_CAP_USD = 20.0
ADAPTER_ID = "r5sft0-ep2"
ADAPTER_PATH = registered_adapter(ADAPTER_ID)["tinker_path"]
PRIMARY = ["lift_covoting", "lift_pairwise2"]
SECONDARY = ["lift_party_at_vote", "lift_briefing"]
PLANNED = PRIMARY + SECONDARY
SIGNATURES = {
    "lift.covoting_118house": "1fa90077eafb568c53c19f7af73d53f957266b482547ed70e19963d86256d250",
    "lift.pairwise2_118house": "f273f360c97294c24566356ff31f78b35c5256cba8e603d6dad51a744f642ab7",
    "lift.party_at_vote": "4d97114dbbf15035b1b67ee357b653bae277b8e72fb3ee4b7f16610df57a5037",
    "lift.member_briefing5_118house": (
        "1d527ad3343b259df9061fce0726b9165ad17917c1c2782ff951e20dee8aef0b"
    ),
}


def _git_blob_sha(path: Path) -> str:
    data = normalized_file_bytes(path)
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()


def _secondary_trained_rows() -> int:
    try:
        manifest = RunManifest.load(RUN_ID, RUNS_DIR)
    except FileNotFoundError:
        return 0
    total = 0
    for name in manifest.cell_files:
        if not ("party_at_vote" in name or "member_briefing5_118house" in name):
            continue
        for line in (RUNS_DIR / name).read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                if (row.get("policy") or {}).get("adapter_id") == ADAPTER_ID:
                    total += 1
    return total


def _authorize_stage(phase: str, arm: str) -> None:
    if phase == "primary" and arm == "base":
        status = analyze_primary()["status"]
        if status != "needs-base":
            raise RuntimeError(
                f"base-primary is locked: trained-primary verdict status is {status!r}"
            )
    if phase == "secondary":
        status = analyze_primary()["status"]
        if status != "pass":
            raise RuntimeError(f"secondary is locked until primary PASS; current={status!r}")
        if arm == "base" and _secondary_trained_rows() != 336:
            raise RuntimeError(
                "base-secondary is locked until all 336 trained-secondary rows exist"
            )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="REV 6.2 staged r5gate1 runner")
    parser.add_argument("phase", choices=("primary", "secondary"))
    parser.add_argument("arm", choices=("trained", "base"))
    parser.add_argument("--approve-arm-cap-usd", type=float, required=True)
    args = parser.parse_args(argv)

    if _git_blob_sha(PREREG) != PREREG_SHA:
        raise RuntimeError("REV 6.2 preregistration bytes moved; refuse paid execution")
    signatures = verify_committed_intake()
    if signatures != SIGNATURES:
        raise RuntimeError("committed intake verifier returned an unexpected signature map")
    if args.approve_arm_cap_usd != ARM_CAP_USD:
        raise RuntimeError(
            f"operator approval must equal the frozen ${ARM_CAP_USD:.2f} per-arm ceiling"
        )
    _authorize_stage(args.phase, args.arm)

    trained = args.arm == "trained"
    run_matrix(
        PRIMARY if args.phase == "primary" else SECONDARY,
        planned_template_names=PLANNED,
        models=["qwen35-4b"],
        surfaces=["ours"],
        n=30,
        seed=GATE_SEED,
        repeats=3,
        run_id=RUN_ID,
        prereg_sha=PREREG_SHA,
        split="dev",
        train_split="eval",
        harness_configs=[SCAFFOLD_PSGC_V1],
        timeout_s=600.0,
        max_spend_usd=ARM_CAP_USD,
        adapter_path=ADAPTER_PATH if trained else None,
        adapter_id=ADAPTER_ID if trained else None,
        include_twins=True,
        structural_overlap_gate=True,
        twin_design="r6_ambiguous_v1",
        expected_candidate_signatures=SIGNATURES,
        sampling_preflight=True,
        resume=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
