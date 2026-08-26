from __future__ import annotations

import copy
from pathlib import Path

import pytest
from pydantic import ValidationError

from lab.qualification.canonical import canonical_json_bytes, sha256_digest
from lab.qualification.u8b_preflight_finalization_blocker import (
    FINALIZATION_BLOCKERS,
    U8BPreflightFinalizationBlocker,
    build_u8b_preflight_finalization_blocker,
)


@pytest.fixture(scope="module")
def repo() -> Path:
    return Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def record(repo: Path) -> U8BPreflightFinalizationBlocker:
    return build_u8b_preflight_finalization_blocker(repo)


def test_round6_candidate_population_is_found_but_cannot_enter_selection(
    record: U8BPreflightFinalizationBlocker,
) -> None:
    candidate = record.round6_candidate_population
    assert candidate.commit_sha == "90a97b952bff539facd5664f4227b2f20dc4a841"
    assert candidate.total_cases == 193
    assert candidate.answerable_cases == 157
    assert candidate.refusal_cases == 36
    assert candidate.population_found is True
    assert candidate.can_expand_exposure is True
    assert candidate.can_establish_selection_eligibility is False
    assert candidate.declared_snapshot_matches_git_blob is False
    assert candidate.declared_snapshot_matches_git_blob_crlf_variant is True
    assert candidate.byte_difference_is_exactly_lf_to_crlf is True
    assert candidate.ambient_checkout_bytes_used is False


def test_complete_u3_pairwise_population_exhausts_the_frozen_same_domain_support(
    record: U8BPreflightFinalizationBlocker,
) -> None:
    closure = record.u3_pairwise_population
    assert closure.answerable_pairs == 53
    assert closure.answerable_member_ids == 106
    assert closure.ambiguity_twins == 10
    assert closure.all_semantic_member_ids == 112
    assert closure.selector_inputs == ("dev", "eval")
    assert closure.ledger_declares_complete_frozen_generator_population is True
    assert closure.independent_same_domain_exhaustion_proof_available is False
    assert closure.same_domain_pairwise_selection_support_remaining is None


def test_anti_loop_stop_names_exact_missing_authority(
    record: U8BPreflightFinalizationBlocker,
) -> None:
    assert record.blockers == FINALIZATION_BLOCKERS
    assert record.stop_rule == "selection_set_cannot_be_proven_disjoint"
    assert record.exact_selection_cases is None
    assert record.selection_disjointness_proven is False
    assert record.corrected_regrade_attempted is False
    assert record.corrected_counts is None
    assert record.exact_shortfalls is None


def test_no_false_u8_or_round6_promotion_and_zero_spend(
    record: U8BPreflightFinalizationBlocker,
) -> None:
    assert record.provider_calls == 0
    assert record.tinker_calls == 0
    assert record.model_calls == 0
    assert record.inference_calls == 0
    assert record.training_calls == 0
    assert record.actual_cost_usd == "0.00"
    assert record.candidate_created is False
    assert record.u8_complete is False
    assert record.u8b_complete is False
    assert record.u8c_authorized is False
    assert record.u9_started is False
    assert record.claim_eligible is False
    assert record.round6_execution_authorized is False


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("selection_disjointness_proven", True),
        ("candidate_created", True),
        ("u8b_complete", True),
        ("u8c_authorized", True),
        ("u9_started", True),
        ("claim_eligible", True),
        ("round6_execution_authorized", True),
        ("provider_calls", 1),
    ],
)
def test_rehashed_false_promotion_must_fire(
    record: U8BPreflightFinalizationBlocker, field: str, value: object
) -> None:
    payload = copy.deepcopy(record.model_dump(mode="json"))
    payload[field] = value
    payload["record_sha256"] = sha256_digest(
        {key: item for key, item in payload.items() if key != "record_sha256"}
    )
    with pytest.raises(ValidationError):
        U8BPreflightFinalizationBlocker.model_validate_json(canonical_json_bytes(payload))


def test_blocker_rebuild_is_deterministic_and_matches_stored_spec(
    repo: Path, record: U8BPreflightFinalizationBlocker
) -> None:
    rebuilt = build_u8b_preflight_finalization_blocker(repo)
    stored = repo / "lab/qualification/specs/u8b_preflight_finalization_blocked.json"
    assert canonical_json_bytes(rebuilt) == canonical_json_bytes(record)
    assert stored.read_bytes() == canonical_json_bytes(record)
