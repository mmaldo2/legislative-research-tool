"""Round 4 Phase-4 GATE arms (REV 4.10 §2): both arms under ONE run_id (r4gate0) so
stamp_hashes enforces fingerprint equality across arms; the adapter axis keeps their cells,
resume prefixes, and analysis separate. Committed so post-wall sessions run it mechanically.

    PYTHONPATH=. python -m lab.experiments.gate_run before
    PYTHONPATH=. python -m lab.experiments.gate_run after <adapter_path> <adapter_id>
    PYTHONPATH=. python -m lab.experiments.gate_run probe <adapter_path> <adapter_id>
"""

import sys

from lab.ablation import run_matrix
from lab.harness_frame import HarnessConfig, MechanismSpec, config_hash

RUN_ID = "r4gate0"
PREREG_SHA = "a631f255ddd8fdc86cf10abf65207ea90f45d7a7"  # REV 4.10 blob @ 6c43158
GATE_SEED = 4430  # REV 4.10 §2: n=40 dev-EVAL briefing instances, identical across arms
PROBE_SEED = 4431  # checkpoint-selection probe: 12 dev-TRAIN instances (§3), never eval

SCAFFOLD_PSGC_V1 = HarnessConfig(
    config_id="scaffold-psgc-v1",
    pre_submit_validators=(MechanismSpec.make("pre_submit_grounding_check_freshpath"),),
    max_rejections=2,
    min_retry_headroom_s=150.0,
    method_scaffolds=(MechanismSpec.make("briefing_method_recipe"),),
)
assert config_hash(SCAFFOLD_PSGC_V1) == (
    "1270f449285ba0034d8e9738618b48d5987d16588e04889f1c90f8ea68337d15"
)


def _arm(adapter_path=None, adapter_id=None):
    run_matrix(
        ["lift_briefing", "lift_member_summary"],
        models=["qwen35-4b"],
        surfaces=["ours"],
        n=40,  # member_summary's secondary cells sample the same n; analysis reads n=20 of it
        seed=GATE_SEED,
        repeats=3,
        run_id=RUN_ID,
        prereg_sha=PREREG_SHA,
        split="dev",
        train_split="eval",
        harness_configs=[SCAFFOLD_PSGC_V1],
        timeout_s=600.0,
        max_spend_usd=12.0,
        adapter_path=adapter_path,
        adapter_id=adapter_id,
        resume=True,
    )


def _probe(adapter_path, adapter_id):
    run_matrix(
        ["lift_briefing"],
        models=["qwen35-4b"],
        surfaces=["ours"],
        n=12,
        seed=PROBE_SEED,
        repeats=1,
        run_id=f"r4probe-{adapter_id}",
        split="dev",
        train_split="train",  # TRAIN side — selection must never touch eval
        harness_configs=[SCAFFOLD_PSGC_V1],
        timeout_s=600.0,
        max_spend_usd=4.0,
        adapter_path=adapter_path,
        adapter_id=adapter_id,
        resume=True,
    )


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "before"
    if mode == "before":
        _arm()
    elif mode == "after":
        _arm(adapter_path=sys.argv[2], adapter_id=sys.argv[3])
    elif mode == "probe":
        _probe(sys.argv[2], sys.argv[3])
    else:
        raise SystemExit(f"unknown mode {mode!r} (before|after|probe)")
