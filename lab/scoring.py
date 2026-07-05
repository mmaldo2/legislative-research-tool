"""FROZEN scoring contract: the Verdict shape + score formula the whole flywheel keys on.

A grade is no longer a bool. A `Verdict` carries a scalar `score` (the RL/GEPA reward),
a `passed` gate (fully-correct only), grader-authored `feedback` (GEPA reflection fuel),
and decomposed `subscores`. This shape is frozen because live-agent rollouts are
perishable point-in-time artifacts — we cannot re-run them, so the record that holds them
must be right the first time.

Subscores are FLOATS (or None), never bools: they serialize into the training corpus, and
a boolean would both poison the reward arithmetic and infer a BOOLEAN column on the
DuckDB read-side. `build_verdict()` (see lab/graders.py, sub-phase 1b) is responsible for
float-coercing the pure 0/1 grader primitives before they land here.

Subscores (each float in [0,1], or None=N/A):
  - format_valid     GATE. 1.0 iff the answer is a canonical token (option or REFUSAL).
                     0.0 => every other subscore is None and score is 0.0 (garbage in).
  - decision_correct Every instance. Answerable: 1.0 if it attempted (answer != REFUSAL),
                     else 0.0 (over-refusal). Refusal: 1.0 if it refused, else 0.0 (fabrication).
  - answer_correct   Answerable AND attempted: the grader float (exact -> {0.0, 1.0}). Else None.
  - grounded         ACTIVE as of v2 (REV 4.7, Round 2R): the gold-free reconciliation fraction
                     computed post-verdict in solve_grade_write from the agent's OWN retrieved
                     records (lab/grounding.py — contract-hashed). DIAGNOSTIC in v2, NOT scored:
                     _SCORED_SUBSCORES excludes it from the mean, so score/passed are unchanged
                     by its presence (round-3 RL may fold it in — a one-line tuple edit + a new
                     contract generation). v1 rows carry None; v1 and v2 score/passed remain
                     comparable ONLY on the answer_correct axis.
"""

from dataclasses import dataclass
from statistics import mean
from typing import TypedDict

# The subscores that ENTER the score mean. Explicit allowlist (not "all present non-gate"):
# grounded is exported first-class but deliberately unscored in v2 — folding a float grounded
# into the mean would silently flip `passed` on every wrong-but-grounded row.
_SCORED_SUBSCORES = ("decision_correct", "answer_correct")


class Subscores(TypedDict):
    decision_correct: float | None
    answer_correct: float | None
    grounded: float | None
    format_valid: float  # gate; always present (0.0 or 1.0)


@dataclass(frozen=True)
class Verdict:
    passed: bool
    score: float  # [0, 1]
    feedback: str  # grader-authored NL "why" (GEPA reflection fuel)
    subscores: Subscores

    def __post_init__(self) -> None:
        assert 0.0 <= self.score <= 1.0, f"score out of range: {self.score}"
        # `passed` is fully-correct only — partial credit (e.g. wrong-but-attempted) is not a pass.
        assert self.passed == (self.score == 1.0), f"passed={self.passed} but score={self.score}"


def score_verdict(s: Subscores, *, is_refusal: bool) -> float:
    """The FROZEN score formula. Equal weights over present (non-null) non-gate subscores,
    with two hard gates. `is_refusal` is a property of the instance, not a subscore, so it is
    a required keyword argument (it cannot be derived from `s` alone)."""
    if s["format_valid"] == 0.0:
        return 0.0  # gate: unparseable output is a total failure
    if is_refusal and s["decision_correct"] == 0.0:
        return 0.0  # fabrication on a refusal item is the cardinal sin — hard floor
    present = [s[k] for k in _SCORED_SUBSCORES if s[k] is not None]
    assert present, "format_valid==1.0 must imply decision_correct is present"
    return float(mean(present))


def training_reward(answer_correct: float | None, grounded: float | None) -> int:
    """v3 of the contract (REV 4.9, Round 4): the TRAINING-FACING reward predicate — what an
    SFT curation filter or RL loop optimizes toward. 1 iff the graded answer is exactly correct
    AND fully reconciles against the agent's OWN retrieved records; None counts as 0 for BOTH
    inputs (non-evidence is never reward). Deliberately a pure function of two already-persisted
    subscore scalars with no imports: delegating to analysis-side predicates from a
    contract-hashed file would let reward semantics move without moving this hash. Population
    eligibility (apparatus rows are EXCLUDED from training data, never scored 0) is the caller's
    decision via the un-hashed row adapter (lab/experiments/sft_corpus.py) — exclusion is
    plumbing, this function is the semantics. score_verdict/_SCORED_SUBSCORES are unchanged:
    grounded remains an UNSCORED diagnostic in score/passed (the :24 fold-in path was NOT
    taken)."""
    return int(answer_correct == 1.0 and grounded == 1.0)
