"""Round-5 SFT-v2 EPOCH-3 EXTENSION (user-ratified 2026-07-09, option b): warm-start a
training client from r5sft0-ep2's weights and run ONE more epoch over the identical corpus.

Rationale (REV 5.2 §7): the r5brief0 paired diagnostic showed briefing5 on a RECOVERY
trajectory across the mixed-corpus epochs (ep1 0/20 -> ep2 14/20 vs v1's 20/20) — one more
epoch bets the recovery continues while the new families (64% of the diet) hold. Guards:
selection probe + twins + briefing spot-check BEFORE any registration; ep2 remains the
fallback artifact regardless. Optimizer state resets at the warm-start
(create_training_client_from_state loads weights only) — acceptable at an epoch boundary,
documented.

    PYTHONPATH=. python -m lab.experiments.r5sft_ep3_run
"""

import json
import math

from lab.experiments.r5sft_run import MANIFESTS
from lab.experiments.tinker_runs import (
    assert_within_cap,
    load_corpus_datums,
    projected_sft_cost_usd,
)

EP2_PATH = "tinker://b708d93e-a779-5a3b-8c0b-eb61fdc55ccd:train:0/sampler_weights/r5sft0-ep2"
BATCH = 16
CAP_USD = 30.0  # one epoch projects ~$25.10; user-authorized ~$40 total incl. probes


def main() -> None:
    import tinker
    from tinker import types as ttypes
    from tinker_cookbook.hyperparam_utils import get_lr

    datums, meta = load_corpus_datums(MANIFESTS)
    projected = projected_sft_cost_usd(
        corpus_tokens=meta["n_tokens"], epochs=1, train_per_mtok=0.67
    )
    assert_within_cap(projected, CAP_USD, what="SFT epoch-3 extension r5sft0")
    lr = get_lr(meta["model"])
    service = tinker.ServiceClient()
    training = service.create_training_client_from_state(EP2_PATH)
    n_batches = math.ceil(len(datums) / BATCH)
    print(f"[r5sft0-ep3] warm-start from ep2; {meta['n_datums']} datums; "
          f"1 epoch x {n_batches} batches; lr={lr:.2e}; projected ${projected:.2f}", flush=True)
    from lab.experiments.tinker_runs import _mean_nll

    losses = []
    for b in range(n_batches):
        batch = datums[b * BATCH : (b + 1) * BATCH]
        fb = training.forward_backward(batch, loss_fn="cross_entropy")
        opt = training.optim_step(ttypes.AdamParams(learning_rate=lr))
        fb_res, _ = fb.result(), opt.result()
        loss = _mean_nll(fb_res)
        if loss is not None:
            losses.append(loss)
        if (b + 1) % 30 == 0:
            print(f"  batch {b + 1}/{n_batches}", flush=True)
    mean_loss = sum(losses) / len(losses) if losses else None
    path = training.save_weights_for_sampler(name="r5sft0-ep3").result().path
    print(f"[r5sft0-ep3] epoch 3: loss={mean_loss} -> {path}", flush=True)
    from lab.harness import RUNS_DIR

    (RUNS_DIR / "sft_r5sft0_ep3.json").write_text(
        json.dumps({"checkpoint": str(path), "mean_loss": mean_loss, "lr": lr,
                    "warm_start": EP2_PATH, "projected_usd": projected}, indent=2) + "\n",
        encoding="utf-8",
    )
    print("R5SFT0-EP3 EXTENSION COMPLETE", flush=True)


if __name__ == "__main__":
    main()
