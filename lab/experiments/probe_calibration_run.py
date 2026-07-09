"""Round-5 Phase A: the merged transfer probe + calibration arms (REV 5.1 §2).

Both arms under ONE run_id (r5cal0) so stamp_hashes enforces fingerprint equality across
arms; the adapter axis keeps cells, resume prefixes, and analysis separate. Twin-inclusive
draws (plan D12). The trained arm's adapter comes from the REGISTRY, never argv (plan D15).
Committed so any session runs it mechanically.

    PYTHONPATH=. python -m lab.experiments.probe_calibration_run smoke
    PYTHONPATH=. python -m lab.experiments.probe_calibration_run base
    PYTHONPATH=. python -m lab.experiments.probe_calibration_run trained   # ONLY after the
        margin addendum is committed + SHA-stamped into the manifest (REV 5.1 §2 order)
"""

import sys

from lab.ablation import run_matrix
from lab.experiments.arm_registry import adapter
from lab.harness_frame import SCAFFOLD_PSGC_V1

RUN_ID = "r5cal0"
PREREG_SHA = "18d6db7abf30de42c52eef2e3a9327604b7d64e5"  # REV 5.1 blob @ 66a683e
SEED = 4510  # REV 5.1 §2: n=20/family dev-TRAIN, identical across arms
SMOKE_SEED = 4509  # machinery verification only; never reused, never analyzed
TEMPLATES = ["lift_covoting", "lift_pairwise2", "lift_party_at_vote"]
ADAPTER_ID = "r4sft0-ep2"


def _arm(run_id, seed, n, repeats, max_spend, *, trained: bool, prereg=None):
    rec = adapter(ADAPTER_ID) if trained else None
    run_matrix(
        TEMPLATES,
        models=["qwen35-4b"],
        surfaces=["ours"],
        n=n,
        seed=seed,
        repeats=repeats,
        run_id=run_id,
        prereg_sha=prereg,
        split="dev",
        train_split="train",  # the probe must never touch dev-eval (corpus/gate wall)
        harness_configs=[SCAFFOLD_PSGC_V1],
        timeout_s=600.0,
        max_spend_usd=max_spend,
        adapter_path=rec["tinker_path"] if rec else None,
        adapter_id=ADAPTER_ID if rec else None,
        include_twins=True,  # D12: twins native in the draw ('twin' cell)
        resume=True,
    )


def _checkpoint_probe(adapter_path: str, adapter_id: str) -> None:
    """REV 5.2-SFT §3 checkpoint-selection probe (the frozen round-4 rule): dev-TRAIN,
    seed 4531, n=4 per family x 3 families = 12 answerable, k=1; select the epoch maximizing
    probe all-pass; ties -> earlier epoch. Twins ride (a refusal collapse shows here first).
    Selection must NEVER touch dev-eval."""
    run_matrix(
        TEMPLATES,
        models=["qwen35-4b"],
        surfaces=["ours"],
        n=4,
        seed=4531,
        repeats=1,
        run_id=f"r5probe-{adapter_id}",
        split="dev",
        train_split="train",
        harness_configs=[SCAFFOLD_PSGC_V1],
        timeout_s=600.0,
        max_spend_usd=4.0,
        adapter_path=adapter_path,
        adapter_id=adapter_id,
        include_twins=True,
        resume=True,
    )


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "base"
    if mode == "smoke":
        run_matrix(
            ["lift_covoting"],
            models=["qwen35-4b"],
            surfaces=["ours"],
            n=2,
            seed=SMOKE_SEED,
            repeats=1,
            # r5smoke1: r5smoke0 crashed on the classify twin gap (fixed; that manifest's
            # module hashes are stale by design — fresh id, the standard remedy).
            run_id="r5smoke1",
            split="dev",
            train_split="train",
            harness_configs=[SCAFFOLD_PSGC_V1],
            timeout_s=600.0,
            max_spend_usd=1.0,
            include_twins=True,
            resume=True,
        )
    elif mode == "base":
        _arm(RUN_ID, SEED, 20, 3, 15.0, trained=False, prereg=PREREG_SHA)
    elif mode == "trained":
        _arm(RUN_ID, SEED, 20, 3, 15.0, trained=True, prereg=PREREG_SHA)
    elif mode == "checkpoint-probe":
        _checkpoint_probe(sys.argv[2], sys.argv[3])  # <tinker_path> <adapter_id e.g. r5sft0-ep1>
    else:
        raise SystemExit(f"unknown mode {mode!r} (smoke|base|trained|checkpoint-probe)")
