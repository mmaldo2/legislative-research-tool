"""Named-arm registry (round-5 plan D15): trained adapters as STANDING BASELINES.

Adapter identity was per-invocation argv in round 4 (gate_run passed tinker paths on the
command line) — sufficient for one round, but a standing baseline needs one authoritative
mapping adapter_id -> {tinker path, base model, provenance ref} that cell keys, corpus
generating-policy labels, and future comparisons all read. ADAPTERS ONLY — harness configs
live in lab/harness_frame.py (SCAFFOLD_PSGC_V1), never here.

Joins `_MODULE_HASH_FILES` (declared Phase-B growth, plan D5): the registry determines which
weights an arm samples, i.e. what a comparison MEANS — provenance-bearing bytes.

Invariants (import-time + tested): adapter ids satisfy the cell-tag charset ^[a-z0-9.-]+$
(they are appended to cell tags), tinker paths are unique (two names for one checkpoint would
silently pool arms), and a reproduced adapter NEVER reuses a lost original's id (plan D14)."""

import re

_CELL_TAG_SAFE = re.compile(r"^[a-z0-9.-]+$")

ADAPTERS: dict[str, dict] = {
    "r4sft0-ep2": {
        "tinker_path": (
            "tinker://38b42e5c-9969-54a1-9606-1e341cb5565f:train:0/"
            "sampler_weights/r4sft0-ep2"
        ),
        "base_model": "Qwen/Qwen3.5-4B",
        "provenance": (
            "lab/runs/sft_r4sft0.json (corpora 357da57f/47121613) + REV 4.10 §8 ALL PASS "
            "(docs/plans/2026-07-06-rev4.10-round4-sft-gate-prereg.md; briefing5 dev-eval "
            "0.050->1.000, p=3.6e-12). The BRIEFING SPECIALIST (20/20 on the r5brief0 "
            "paired set); zero transfer to covoting/pairwise2 (REV 5.1)."
        ),
    },
    # trained-v2: PRIMARY-CAPABILITY RESULT UNDER INVALID EVALUATOR; NOT GATE-CERTIFIED
    # (REV 5.3 certification withdrawal, 2026-07-10). Not a failed adapter — the corrected
    # primary effect remains large — the invalid conclusion was certification.
    "r5sft0-ep2": {
        "tinker_path": (
            "tinker://b708d93e-a779-5a3b-8c0b-eb61fdc55ccd:train:0/"
            "sampler_weights/r5sft0-ep2"
        ),
        "base_model": "Qwen/Qwen3.5-4B",
        "provenance": (
            "lab/runs/sft_r5sft0.json (combined 6-manifest corpus, 1,917 datums; hashes "
            "357da57f/47121613/f5343f17/0ab82eab/2244351f/d81cd861; FAMILY-BLOCKED batch "
            "order — see the interference finding). REV 5.3 CORRECTION (2026-07-10, "
            "external review + regrade_v1): r5gate0 ran under a defective evaluator "
            "(submit-seam S1/S2/S3); corrected primary pooled cov+pw2 0.167->0.800 "
            "(38/0, p=3.6e-12) — still decisive vs the +0.15 floor — but certification is "
            "WITHDRAWN: briefing guard FAIL (corrected 0.300->0.700 vs 0.90 on the "
            "preregistered n=20 set), twin component "
            "FAIL (one accepted fabrication), party secondary 0.85 vs corrected base 1.00 "
            "(trained<base, surfaced). Re-certification requires a fresh confirmatory "
            "gate under the repaired evaluator (REV 5.3 §5). Sampler weights ONLY — "
            "cannot seed continued training."
        ),
    },
    # trained-v2b: probe-equivalent sibling from the fresh save_state lineage — NOT
    # gate-certified; registered (user sign-off 2026-07-09) as the CONTINUATION-CAPABLE
    # artifact (round-6 RLVR / interleaved-SFT seed).
    "r5sft1-ep3": {
        "tinker_path": (
            "tinker://2658f1bb-4f52-5f0f-8219-55805d8a6640:train:0/"
            "sampler_weights/r5sft1-ep3"
        ),
        "base_model": "Qwen/Qwen3.5-4B",
        "provenance": (
            "lab/runs/sft_r5sft1.json (same corpus/recipe as r5sft0, 3 epochs, per-epoch "
            "save_state; preflight-proven save->load cycle; training state: "
            "tinker://2658f1bb-4f52-5f0f-8219-55805d8a6640:train:0/weights/"
            "r5sft1-state-ep3). Probe 14/16 new-family all-pass (party 8/8), briefing "
            "13/20 paired (r5brief1). NOT gate-certified — round 6 gates it under its own "
            "prereg if built upon."
        ),
    },
}


def adapter(adapter_id: str) -> dict:
    """The registered record for one adapter id. KeyError names the known ids (never guess)."""
    try:
        return ADAPTERS[adapter_id]
    except KeyError:
        raise KeyError(
            f"unknown adapter_id {adapter_id!r}; registered: {sorted(ADAPTERS)}"
        ) from None


def _validate() -> None:
    paths = [a["tinker_path"] for a in ADAPTERS.values()]
    assert len(set(paths)) == len(paths), "duplicate tinker_path: two names, one checkpoint"
    for aid, rec in ADAPTERS.items():
        assert _CELL_TAG_SAFE.match(aid), f"adapter_id {aid!r} breaks the cell-tag charset"
        assert rec["tinker_path"].startswith("tinker://"), f"{aid}: not a tinker path"
        assert rec.get("base_model") and rec.get("provenance"), f"{aid}: incomplete record"


_validate()
