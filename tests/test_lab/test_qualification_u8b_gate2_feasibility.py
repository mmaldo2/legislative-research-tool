from decimal import Decimal
from pathlib import Path

import pytest

from lab.qualification.u8b_gate2_feasibility import (
    assess_teacher_budget_feasibility,
    require_teacher_budget_feasibility,
)

REPO = Path(__file__).resolve().parents[2]


def test_historical_teacher_rows_refute_the_frozen_episode_cap() -> None:
    evidence = assess_teacher_budget_feasibility(REPO, Decimal("0.40000000"))

    assert evidence.successful_rows == 774
    assert evidence.successful_rows_over_cap == 383
    assert not evidence.feasible
    assert [
        (source.successful_rows, source.successful_rows_over_cap) for source in evidence.sources
    ] == [
        (448, 141),
        (326, 242),
    ]


def test_infeasible_teacher_cap_cannot_pass_the_authority_preflight() -> None:
    with pytest.raises(RuntimeError, match=r"383/774 exceed \$0\.40000000"):
        require_teacher_budget_feasibility(REPO, Decimal("0.40000000"))


def test_feasibility_evidence_is_deterministic_and_source_bound() -> None:
    first = assess_teacher_budget_feasibility(REPO, Decimal("2.00000000"))
    second = assess_teacher_budget_feasibility(REPO, Decimal("2.00000000"))

    assert first == second
    assert first.feasible
    assert all(len(source.sha256) == 64 for source in first.sources)


def test_feasibility_rejects_changed_historical_evidence(monkeypatch) -> None:
    import lab.qualification.u8b_gate2_feasibility as feasibility

    changed = dict(feasibility.EXPECTED_HISTORICAL_SHA256)
    changed[feasibility.HISTORICAL_TEACHER_RUNS[0]] = "0" * 64
    monkeypatch.setattr(feasibility, "EXPECTED_HISTORICAL_SHA256", changed)

    with pytest.raises(ValueError, match="differs from the pinned historical teacher evidence"):
        feasibility.assess_teacher_budget_feasibility(REPO, Decimal("0.40000000"))
