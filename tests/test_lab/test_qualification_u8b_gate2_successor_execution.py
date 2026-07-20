from decimal import Decimal
from pathlib import Path

from lab.qualification.u8b_gate2_successor_execution import (
    AUTHORIZATION_SCOPE,
    AUTHORIZATION_UTTERANCE,
    HARD_CAP_USD,
    PARENT_RETAINED_LIABILITY_USD,
    load_frozen_candidates,
)

REPO = Path(__file__).resolve().parents[2]


def test_successor_execution_scope_and_cumulative_cap_are_explicit() -> None:
    assert AUTHORIZATION_UTTERANCE == "Okay go ahead"
    assert "anthropic_and_tinker" in AUTHORIZATION_SCOPE
    assert Decimal(PARENT_RETAINED_LIABILITY_USD) + HARD_CAP_USD == Decimal("60.00000000")


def test_successor_execution_loads_only_the_replacement_schedule() -> None:
    candidates = load_frozen_candidates(REPO)
    assert len(candidates) == len({candidate.candidate_id for candidate in candidates}) == 162
    assert candidates[0].candidate_id == (
        "aa4b3729e6aa76b28649b74962b043561ceb72a7d613f63ba674fae6c414411e"
    )
    assert "458e89a202d162ebd1c641c6f8f8497d3c4e4a965b2d247f71b433193d60ac5a" not in {
        candidate.candidate_id for candidate in candidates
    }


def test_successor_authority_write_stops_before_build_when_budget_is_infeasible(
    monkeypatch,
) -> None:
    import pytest

    import lab.qualification.u8b_gate2_successor_execution as execution

    built: list[bool] = []
    monkeypatch.setattr(
        execution,
        "build_execution_authority",
        lambda *_args: built.append(True),
    )
    with pytest.raises(RuntimeError, match="historical successful rows"):
        execution.write_execution_authority(REPO)
    assert built == []


def _prepared_guard(monkeypatch):
    from types import SimpleNamespace

    import lab.qualification.u8b_gate2_successor_execution as execution

    authority = SimpleNamespace(
        implementation=object(),
        runtime_distributions=("runtime",),
        tokenizer_binding=("tokenizer",),
    )
    guard = object.__new__(execution.Gate2ProviderGuard)
    guard.repo = REPO
    guard.authority = authority
    guard.authority_commit_sha = "a" * 40
    monkeypatch.setattr(execution, "_at_commit", lambda *_args: b"authority")
    monkeypatch.setattr(execution, "validate_canonical_bytes", lambda *_args: authority)
    monkeypatch.setattr(execution, "_commit", lambda *_args: "a" * 40)
    monkeypatch.setattr(execution, "authenticate_runtime_dependency_contract", lambda *_args: None)
    monkeypatch.setattr(execution, "_runtime_distributions", lambda: ("runtime",))
    monkeypatch.setattr(execution, "build_tokenizer_binding", lambda: ("tokenizer",))
    monkeypatch.setattr(execution, "_git", lambda *_args: b"")
    monkeypatch.setattr(execution, "_assert_no_untracked_runtime_code", lambda *_args: None)
    return execution, guard


def _provider_boundary(guard, dispatched: list[bool]) -> None:
    guard.revalidate_before_provider()
    dispatched.append(True)


def test_successor_guard_allows_only_the_clean_authenticated_state(monkeypatch) -> None:
    _execution, guard = _prepared_guard(monkeypatch)
    dispatched: list[bool] = []
    _provider_boundary(guard, dispatched)
    assert dispatched == [True]


def test_successor_guard_rejects_each_authenticated_boundary(monkeypatch) -> None:
    import pytest

    mutations = (
        (
            "authority",
            lambda execution: monkeypatch.setattr(execution, "_commit", lambda *_: "b" * 40),
        ),
        (
            "runtime",
            lambda execution: monkeypatch.setattr(
                execution, "_runtime_distributions", lambda: ("moved",)
            ),
        ),
        (
            "tokenizer",
            lambda execution: monkeypatch.setattr(
                execution, "build_tokenizer_binding", lambda: ("moved",)
            ),
        ),
        (
            "clean tracked worktree",
            lambda execution: monkeypatch.setattr(execution, "_git", lambda *_: b" M changed.py"),
        ),
        (
            "untracked runtime",
            lambda execution: monkeypatch.setattr(
                execution,
                "_assert_no_untracked_runtime_code",
                lambda *_: (_ for _ in ()).throw(RuntimeError("untracked runtime")),
            ),
        ),
    )
    for expected, mutate in mutations:
        execution, guard = _prepared_guard(monkeypatch)
        mutate(execution)
        dispatched: list[bool] = []
        with pytest.raises(RuntimeError, match=expected):
            _provider_boundary(guard, dispatched)
        assert dispatched == []
