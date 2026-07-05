"""Round 4 training-run assembly: SFT config + the contingent RL loop over tinker-cookbook
primitives, and the TRAINING-side spend control (plan decision 12 — training tokens never flow
through the driver's sampling meter, so the pre-launch cost gate lives here). Module-hashed from
Phase 1 so checkpoint provenance witnesses these bytes as they evolve.

Phase-1 scope: the pre-launch cost gate only (pure, hermetic). The SFT/RL loop assembly lands in
Phase 4/5 behind REV 4.10/4.11; ALL tinker imports in this module are function-local (the same
boundary contract as lab/openmodel_driver.py)."""


def projected_sft_cost_usd(
    *, corpus_tokens: int, epochs: int, train_per_mtok: float
) -> float:
    """Every token in a Datum passes forward+backward per epoch (masking affects loss, not
    cost): cost = corpus_tokens x epochs x train price."""
    return corpus_tokens * epochs * train_per_mtok / 1_000_000


def assert_within_cap(projected_usd: float, cap_usd: float, *, what: str) -> None:
    """The pre-launch gate: a training launch whose PROJECTED cost exceeds the passed cap raises
    BEFORE any paid call — overage is a named user decision by construction."""
    if projected_usd > cap_usd:
        raise RuntimeError(
            f"{what}: projected ${projected_usd:.2f} exceeds the cap ${cap_usd:.2f}; "
            f"halting before launch (operator decision required)"
        )
