"""Round-5 briefing5 APPLES-TO-APPLES diagnostic (user-directed 2026-07-09): run trained-v1
(r4sft0-ep2) and the v2 ep1 sibling on the IDENTICAL r5gate0 briefing instances (seed 4530,
dev-EVAL, n=30 drawn / pinned n=20 prefix analyzed) — pairing v1's round-4 1.000 against
v2's 0.700 within one draw, and locating ep1 on the retain-vs-acquire frontier.

    PYTHONPATH=. python -m lab.experiments.r5brief_run v1
    PYTHONPATH=. python -m lab.experiments.r5brief_run v2ep1
"""

import sys

from lab.ablation import run_matrix
from lab.experiments.arm_registry import adapter
from lab.harness_frame import SCAFFOLD_PSGC_V1

RUN_ID = "r5brief0"  # v1/v2ep1 arms (historical). The r5sft1 arms run under r5brief1:
# the tinker_runs save_state edit moved module_hashes after r5brief0 was stamped, and the
# stamp guard correctly refuses to resume it — fresh id, the standard remedy. Instance
# identity across run ids is guaranteed by the seed (pairing unaffected).
RUN_ID_B = "r5brief1"
GATE_SEED = 4530  # MUST equal r5gate_run.GATE_SEED — instance identity is the whole point
_R5SFT1 = "tinker://2658f1bb-4f52-5f0f-8219-55805d8a6640:train:0/sampler_weights"
ARMS = {
    "v1": (adapter("r4sft0-ep2")["tinker_path"], "r4sft0-ep2"),
    "v2ep1": (
        "tinker://b708d93e-a779-5a3b-8c0b-eb61fdc55ccd:train:0/sampler_weights/r5sft0-ep1",
        "r5sft0-ep1",
    ),
    # r5sft1 lineage (the user-ratified fresh 3-epoch retrain, 2026-07-09)
    "v2b-ep2": (f"{_R5SFT1}/r5sft1-ep2", "r5sft1-ep2"),
    "v2b-ep3": (f"{_R5SFT1}/r5sft1-ep3", "r5sft1-ep3"),
}

if __name__ == "__main__":
    path, aid = ARMS[sys.argv[1]]
    run_matrix(
        ["lift_briefing"],
        models=["qwen35-4b"],
        surfaces=["ours"],
        n=30,
        seed=GATE_SEED,
        repeats=3,
        run_id=RUN_ID_B if sys.argv[1].startswith("v2b") else RUN_ID,
        split="dev",
        train_split="eval",
        harness_configs=[SCAFFOLD_PSGC_V1],
        timeout_s=600.0,
        max_spend_usd=10.0,
        adapter_path=path,
        adapter_id=aid,
        include_twins=True,
        resume=True,
    )
