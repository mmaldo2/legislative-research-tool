"""Round 4 train/eval sub-split WITHIN dev (the SFT-corpus vs gate-eval wall).

Salt PRE-COMMITTED as the round's FIRST artifact, before ANY dev-eval-touching activity —
calibration, teacher generation, and the gate arms all read this partition, so it must be
immutable before the first of them runs (docs/plans/2026-07-05-round4-trainsplit-salt-addendum.md;
the Round-2R Phase-1/2-boundary discipline, one round deeper).

Design (plan 2026-07-05-feat-lab-round4-rlvr-sft-pipeline-plan.md, panel-revised):
  - ORTHOGONAL channel: the dev/holdout axis is untouched (`params["split"]` stays "dev",
    manifest `split_resolved` stays "dev"). This sub-split rides in `params["train_split"]` +
    manifest `train_split_resolved` — the sketched 3-way extension of the dev/holdout tag would
    have silently disabled the existing audit (unknown declared values are skipped there).
  - Member-keyed like the parent split: one member is train-or-eval EVERYWHERE.
  - Defined ONLY within dev: asking for a holdout member's train bucket is a hard error, never
    a value — holdout must not even ACQUIRE a train/eval tag.
  - Mixed-pair rule (two-member instances): corpus-eligible iff BOTH members train;
    gate-eligible iff BOTH eval; otherwise "mixed" — excluded from both populations and
    TALLIED in the corpus manifest (a (train, eval) teacher pair would leak the eval member
    into the corpus).
"""

import hashlib

from lab.experiments.lift_instances import member_split_bucket

TRAIN_SPLIT_SALT = "round4-trainsplit-2026-07-05"
_TRAIN_BUCKETS = 3  # of 4 -> 75/25 train/eval within dev

TRAIN_SPLIT_SIDES = ("train", "eval")


def member_train_bucket(person_id: str) -> str:
    """Deterministic, salt-keyed train/eval assignment for one DEV member.

    Raises on a non-dev member by design: the sub-split partitions dev and nothing else."""
    if member_split_bucket(person_id) != "dev":
        raise ValueError(
            f"{person_id!r} is not a dev member; train/eval is defined only within dev"
        )
    h = hashlib.sha256(f"{TRAIN_SPLIT_SALT}:{person_id}".encode()).hexdigest()
    return "train" if int(h[:8], 16) % 4 < _TRAIN_BUCKETS else "eval"


def pair_train_tag(person_a: str, person_b: str) -> str:
    """Two-member instances: 'train'/'eval' iff BOTH members sit on that side, else 'mixed'.

    'mixed' is never silently claimed by either population — corpus and gate builders exclude
    it and tally the exclusion (the manifest's mixed-pair count)."""
    a, b = member_train_bucket(person_a), member_train_bucket(person_b)
    return a if a == b else "mixed"


def train_split_universe(member_ids: list[str], train_split: str) -> list[str]:
    """Filter a sampling universe to one side of the sub-split. Non-dev members are dropped
    (not errored) here because raw universes contain holdout members; the hard error in
    member_train_bucket is for callers that CLAIM a member is dev."""
    if train_split not in TRAIN_SPLIT_SIDES:
        raise ValueError(f"train_split must be 'train'|'eval', got {train_split!r}")
    return [
        m
        for m in member_ids
        if member_split_bucket(m) == "dev" and member_train_bucket(m) == train_split
    ]
