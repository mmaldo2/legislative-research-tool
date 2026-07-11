"""Round-5 pair-mass estimate (plan D13): how many two-member pairs land on each side of the
75/25 train/eval split within dev — the eval side is combinatorially thin (≈6% of pairs), and
the probe/gate k must be pinned against the REAL counts. Estimated at Phase 0, RECOMPUTED
post-rebuild before REV 5.1 binds (the member universe itself is span-independent, but the
recompute is cheap and the plan pins it).

Usage: python -m lab.experiments.pair_counts <tag>       (tag: phase0 | postrebuild)
Writes lab/runs/round5_pair_counts_<tag>.json.
"""

import json
import sys

from lab.experiments.lift_instances import _house_member_ids, _split_universe
from lab.experiments.train_split import member_train_bucket
from lab.harness import get_connection


def _c2(n: int) -> int:
    return n * (n - 1) // 2


def build_counts(conn, *, tag: str) -> dict:
    universe = _house_member_ids(conn)
    dev = _split_universe(universe, "dev")
    buckets = {pid: member_train_bucket(pid) for pid in dev}
    n_train = sum(1 for b in buckets.values() if b == "train")
    n_eval = sum(1 for b in buckets.values() if b == "eval")
    return {
        "artifact": "round5_pair_counts",
        "tag": tag,
        "plan": "docs/plans/2026-07-07-feat-lab-round5-transfer-widening-plan.md (D13)",
        "members": {"universe_118house": len(universe), "dev": len(dev),
                    "dev_train": n_train, "dev_eval": n_eval},
        "pairs_within_dev": {
            "train": _c2(n_train),
            "eval": _c2(n_eval),
            "mixed_excluded": _c2(len(dev)) - _c2(n_train) - _c2(n_eval),
        },
    }


def main(*, admission_controller=None, admission_decision=None) -> None:
    from lab.qualification.diagnostic_reporting import (
        publish_json,
        require_diagnostic_publication,
    )

    admission_decision, output_dir = require_diagnostic_publication(
        admission_controller, admission_decision, run_id="round5-pair-counts"
    )
    tag = sys.argv[1]
    out = build_counts(get_connection(), tag=tag)
    path = output_dir / f"round5_pair_counts_{tag}.json"
    publish_json(
        path,
        out,
        controller=admission_controller,
        decision=admission_decision,
    )
    print(json.dumps(out["members"]), flush=True)
    print(json.dumps(out["pairs_within_dev"]), flush=True)
    print(f"WROTE {path}", flush=True)


if __name__ == "__main__":
    main()
