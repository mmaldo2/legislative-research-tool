from __future__ import annotations

from pathlib import Path

import pytest

from lab.qualification.candidate_creation_prereg import (
    COST_CATEGORY_ORDER,
    CandidateCreationPrereg,
    build_candidate_creation_prereg,
)
from lab.qualification.canonical import canonical_json_bytes, sha256_digest


@pytest.fixture(scope="module")
def repo() -> Path:
    return Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def record(repo: Path):
    return build_candidate_creation_prereg(repo)


def test_cost_packet_has_six_separate_never_authorized_categories(record) -> None:
    assert tuple(item.category for item in record.cost_categories) == COST_CATEGORY_ORDER
    assert all(item.authorized is False for item in record.cost_categories)
    assert all(item.executed is False for item in record.cost_categories)
    assert record.provider_calls == 0
    assert record.actual_cost_usd == "0.00000000"


def test_unknown_inputs_remain_null_instead_of_becoming_false_precision(record) -> None:
    categories = {item.category: item for item in record.cost_categories}
    topup = categories["corpus_shortfall_regeneration"]
    archive = categories["checkpoint_archive_acquisition_and_retention"]
    assert topup.projected_call_count is None
    assert topup.projected_cost_usd is None
    assert topup.proposed_hard_cap_usd is None
    assert archive.projected_cost_usd is None
    assert archive.proposed_hard_cap_usd is None
    assert record.corrected_corpus_manifest_sha256 is None
    assert record.selection_set_sha256 is None


def test_known_cost_projections_use_committed_historical_anchors(record) -> None:
    categories = {item.category: item for item in record.cost_categories}
    assert categories["two_epoch_training_run"].projected_cost_usd == "50.20691096"
    assert categories["two_epoch_training_run"].proposed_hard_cap_usd == "60.00000000"
    assert categories["checkpoint_selection_inference"].projected_call_count == 22
    assert categories["checkpoint_selection_inference"].projected_cost_usd == "0.91548820"
    assert categories["checkpoint_selection_inference"].proposed_hard_cap_usd == "2.80429600"
    assert categories["behavioral_identity_canary_calls"].projected_call_count == 48
    assert categories["behavioral_identity_canary_calls"].projected_cost_usd == "1.99742880"
    assert categories["behavioral_identity_canary_calls"].proposed_hard_cap_usd == "6.11846400"


def test_canaries_are_identity_only_and_separate_from_scientific_outcomes(record) -> None:
    protocol = record.canary_protocol
    assert protocol.pool_size == 8
    assert protocol.controls == ("selected_candidate", "base_model", "substituted_checkpoint")
    assert protocol.repeats == 2
    assert protocol.uses_round6_evaluation_content is False
    assert protocol.uses_training_or_selection_cases is False
    assert protocol.can_change_candidate_selection is False
    assert protocol.capability_optimization_permitted is False


def test_prereg_is_deterministic_and_stays_blocked(repo: Path, record) -> None:
    first = record
    second = build_candidate_creation_prereg(repo)
    assert canonical_json_bytes(first) == canonical_json_bytes(second)
    assert first.status == "DRAFT/BLOCKED"
    assert first.candidate_creation_authorized is False
    assert first.u8_complete is False
    assert first.u8b_complete is False
    assert first.u8c_authorized is False
    assert first.u9_started is False


def test_committed_candidate_prereg_is_exact(repo: Path, record) -> None:
    stored = (repo / "lab/qualification/specs/u8b_candidate_creation_prereg.json").read_bytes()
    assert stored == canonical_json_bytes(record)
    assert CandidateCreationPrereg.model_validate_json(stored) == record


def test_rehashed_cost_substitution_is_rejected(record) -> None:
    payload = record.model_dump(mode="json")
    payload["cost_categories"][3]["projected_cost_usd"] = "0.00000000"
    payload["record_sha256"] = sha256_digest(
        {key: value for key, value in payload.items() if key != "record_sha256"}
    )
    with pytest.raises(ValueError, match="cost category content"):
        CandidateCreationPrereg.model_validate_json(canonical_json_bytes(payload))
