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
    result = run_sft(
        MANIFESTS,
        epochs=2,  # user-ratified deviation from the pinned 4 (REV 5.2 §7)
        batch_size=16,
        lora_rank=32,
        cap_usd=60.0,
        run_name="r5sft0",
    )
    out = Path("lab/runs/sft_r5sft0.json")
    out.write_text(json.dumps(result, indent=2, default=str) + "\n", encoding="utf-8")
    print(f"WROTE {out}", flush=True)
    for ep, path, loss in result["checkpoints"]:
        print(f"  ep{ep}: {path} loss={loss}", flush=True)
    print("R5SFT0 TRAINING COMPLETE", flush=True)
