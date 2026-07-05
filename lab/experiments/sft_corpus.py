"""Round 4 SFT-corpus pipeline: curation (the training_reward row adapter), the SPLIT exporter
(select-by-reward vs export-messages — the structural gold-freedom wall), renderer-based corpus
build, and the corpus manifest (plan task Phase 3; module-hashed from Phase 1 so every manifest
witnesses these bytes as they evolve).

Phase-1 scope: the ROW ADAPTER only — the reward-semantics tie the REV 4.9 property test pins.
The exporter/build/manifest land in Phase 3 behind their integrity gates.
"""

from lab.experiments.lift_analysis import graded_correct
from lab.scoring import training_reward


def training_reward_for_row(row: dict) -> int | None:
    """The training-facing reward for one persisted trace row (REV 4.9 §2).

    Composes POPULATION eligibility with the contract-hashed pure core: apparatus rows (infra
    subtypes / mechanism-crash — exactly `graded_correct(row) is None`) return None = EXCLUDED
    (discarded from corpus and RL batches, never reward-0; excluded-vs-zero differ under
    remove_constant_reward_groups). Everything else scores through `scoring.training_reward`
    on the two persisted subscore scalars. Property tie (pinned in tests):
    `training_reward_for_row(row) == 1 ⟺ graded_correct(row) is True ∧ grounded == 1.0`."""
    if graded_correct(row) is None:
        return None
    sub = row["verdict"]["subscores"]
    return training_reward(sub.get("answer_correct"), sub.get("grounded"))
