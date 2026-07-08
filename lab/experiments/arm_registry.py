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
            "0.050->1.000, p=3.6e-12)"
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
