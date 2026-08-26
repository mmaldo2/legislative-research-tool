from __future__ import annotations

from pathlib import Path

import pytest

from lab.qualification.canonical import canonical_json_bytes
from lab.qualification.checkpoint_selection_preflight import (
    ANSWERABLE_STRATA,
    REFUSAL_STRATA,
    CheckpointSelectionPreflight,
    build_checkpoint_selection_preflight,
)


@pytest.fixture(scope="module")
def repo() -> Path:
    return Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def record(repo: Path):
    return build_checkpoint_selection_preflight(repo)


def test_smallest_balanced_design_is_frozen_without_inventing_cases(record) -> None:
    assert record.smallest_balanced_case_count == 11
    assert record.answerable_strata == ANSWERABLE_STRATA
    assert record.refusal_strata == REFUSAL_STRATA
    assert record.selection_set_constructed is False
    assert record.exact_cases is None
    assert record.selection_set_sha256 is None
    assert record.disjointness_proven is False


def test_selection_stops_on_unavailable_exposure_authority_and_pool(record) -> None:
    assert record.blockers == (
        "corrected_corpus_and_rejection_ledger_unavailable",
        "raw_rejected_row_exposure_is_unauthenticated",
        "no_committed_unexposed_all_family_candidate_pool",
    )
    assert record.reuses_historical_probe_cases is False
    assert record.reuses_round6_population is False
    assert record.round6_output_can_enter_selection is False


def test_split_salts_and_two_checkpoint_rule_are_unchanged(record) -> None:
    assert record.parent_split_salt == "round2r-condorcet-2026-07-02"
    assert record.train_split_salt == "round4-trainsplit-2026-07-05"
    assert record.checkpoints == ("epoch_1", "epoch_2")
    assert record.tie_breaker == "earlier_epoch"
    assert record.inference_executed is False


def test_selection_preflight_is_deterministic_and_zero_cost(
    repo: Path, record
) -> None:
    first = record
    second = build_checkpoint_selection_preflight(repo)
    assert canonical_json_bytes(first) == canonical_json_bytes(second)
    assert first.provider_calls == 0
    assert first.actual_cost_usd == 0.0
    assert first.selection_inference_authorized is False


def test_committed_selection_preflight_is_exact(repo: Path, record) -> None:
    stored = (
        repo / "lab/qualification/specs/u8b_checkpoint_selection_preflight.json"
    ).read_bytes()
    assert stored == canonical_json_bytes(record)
    assert CheckpointSelectionPreflight.model_validate_json(stored) == record
