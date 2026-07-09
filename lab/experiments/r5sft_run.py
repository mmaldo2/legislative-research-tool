"""Round-5 SFT-v2 training launcher (REV 5.2-SFT §3; epochs 4->2 = the user-ratified
2026-07-08 cost-gate decision: 37.5M-token combined corpus, $50.20 projected vs the $60 cap;
round-4 precedent — ep2 was the SELECTED checkpoint and ep3/4 collapsed).

    PYTHONPATH=. python -m lab.experiments.r5sft_run
"""

import json
from pathlib import Path

from lab.experiments.tinker_runs import run_sft

MANIFESTS = [
    f"lab/runs/corpus_manifest_{m}.json"
    for m in ("r4teach0", "r4teach1", "r5dist0", "r5teach0", "r5teach3", "r5teach2")
]

if __name__ == "__main__":
    import sys

    # r5sft0 (2 epochs, $60 cap) was the original invocation; r5sft1 is the user-ratified
    # 2026-07-09 fresh 3-epoch retrain WITH save_state per epoch (the warm-start from
    # sampler weights is impossible by design — capability preflight now built into
    # run_sft itself).
    run_name = sys.argv[1] if len(sys.argv) > 1 else "r5sft0"
    epochs = int(sys.argv[2]) if len(sys.argv) > 2 else 2
    cap = float(sys.argv[3]) if len(sys.argv) > 3 else 60.0
    result = run_sft(
        MANIFESTS,
        epochs=epochs,
        batch_size=16,
        lora_rank=32,
        cap_usd=cap,
        run_name=run_name,
    )
    out = Path(f"lab/runs/sft_{run_name}.json")
    out.write_text(json.dumps(result, indent=2, default=str) + "\n", encoding="utf-8")
    print(f"WROTE {out}", flush=True)
    for ckpt in result["checkpoints"]:
        print(f"  ep{ckpt[0]}: {ckpt[1]} loss={ckpt[2]}"
              + (f" state={ckpt[3]}" if len(ckpt) > 3 else ""), flush=True)
    print(f"{run_name.upper()} TRAINING COMPLETE", flush=True)
