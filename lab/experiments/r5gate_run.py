"""Round-5 GATE arms (REV 5.2-SFT §4): base Qwen3.5-4B vs trained-v2 (r5sft0-ep2, the
probe-selected checkpoint) under ONE run_id (r5gate0) on dev-EVAL — the round's verdict run.
Twin-inclusive draws (D12). briefing5 rides at the same n; analysis reads its pinned n=20
prefix (sample() is hash-order-prefix deterministic — the round-4 subset convention).

    PYTHONPATH=. python -m lab.experiments.r5gate_run base
    PYTHONPATH=. python -m lab.experiments.r5gate_run trained
"""

import sys

from lab.ablation import run_matrix
from lab.harness_frame import SCAFFOLD_PSGC_V1

RUN_ID = "r5gate0"
PREREG_SHA = "f30f6c969e87a6d76f3f53cfe894ed434391d7d5"  # REV 5.2-SFT blob
GATE_SEED = 4530  # REV 5.2 §4: dev-EVAL, identical across arms
TEMPLATES = ["lift_covoting", "lift_pairwise2", "lift_party_at_vote", "lift_briefing"]
# seam-audit M8: resolved from the registry now that r5sft0-ep2 is registered (run_matrix
# also asserts the pair — belt and braces).
from lab.experiments.arm_registry import adapter as _adapter  # noqa: E402

ADAPTER_ID = "r5sft0-ep2"  # probe-selected (12/16 vs ep1 10/16; twins 9/9) — REV 5.2 §7
ADAPTER_PATH = _adapter(ADAPTER_ID)["tinker_path"]


def _arm(trained: bool) -> None:
    run_matrix(
        TEMPLATES,
        models=["qwen35-4b"],
        surfaces=["ours"],
        n=30,
        seed=GATE_SEED,
        repeats=3,
        run_id=RUN_ID,
        prereg_sha=PREREG_SHA,
        split="dev",
        train_split="eval",  # the corpus/gate wall: eval members only
        harness_configs=[SCAFFOLD_PSGC_V1],
        timeout_s=600.0,
        max_spend_usd=17.5,  # per-arm share of the $35 gate cap (user-ratified correction)
        adapter_path=ADAPTER_PATH if trained else None,
        adapter_id=ADAPTER_ID if trained else None,
        include_twins=True,
        resume=True,
    )


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "base"
    if mode == "base":
        _arm(False)
    elif mode == "trained":
        _arm(True)
    else:
        raise SystemExit(f"unknown mode {mode!r} (base|trained)")
