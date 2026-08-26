from __future__ import annotations

from pathlib import Path

from lab.qualification.canonical import canonical_json_bytes
from lab.qualification.u8b_finalization_authority import (
    AUDIT_ONLY_AXES,
    CONDITIONAL_VETO_AXES,
    STRICT_VETO_AXES,
    U8BFinalizationAuthority,
    build_u8b_finalization_authority,
)


def test_successor_uses_materialized_exposure_not_impossible_universal_history() -> None:
    repo = Path(__file__).resolve().parents[2]
    record = build_u8b_finalization_authority(repo)

    assert record.exposure_completeness_claim == "complete_for_declared_materialized_sources"
    assert record.unrecorded_historical_exposure_not_ruled_out is True
    assert record.hypothetical_unmaterialized_cases_required is False
    assert record.strict_veto_axes == STRICT_VETO_AXES
    assert record.conditional_veto_axes == CONDITIONAL_VETO_AXES
    assert record.audit_only_axes == AUDIT_ONLY_AXES
    assert "family_and_stratum" in record.audit_only_axes
    assert "split_assignment" in record.audit_only_axes
    assert "canonical_target_value_alone" in record.audit_only_axes


def test_round6_lf_crlf_difference_is_bound_but_not_a_blocker() -> None:
    repo = Path(__file__).resolve().parents[2]
    correction = build_u8b_finalization_authority(repo).round6_identity_correction

    assert correction.git_blob_sha256 == (
        "444b9dbe8323aea23158a8207a4a2f0eb4f350e7201235e31e7630c80331232b"
    )
    assert correction.legacy_crlf_sha256 == (
        "05fad0ccb41ca3a9afbf2ce626768a4bc4b352ebceb1b5520046fc176da49078"
    )
    assert correction.canonical_jsonl_sha256 == (
        "de44de8d552b2a620775b4dfa0a4af8423a51e459e30dd82ffb3f1af049997f4"
    )
    assert correction.semantic_identity_matches is True
    assert correction.selection_blocker is False


def test_training_targets_resolve_pairwise_and_party_counting_semantics() -> None:
    repo = Path(__file__).resolve().parents[2]
    targets = {
        item.stratum: item.target_rows
        for item in build_u8b_finalization_authority(repo).training_targets
    }

    assert targets == {
        "covoting_answerable": 300,
        "covoting_crossbody_empty": 74,
        "covoting_refusal": 74,
        "pairwise2_answerable": 300,
        "pairwise2_refusal": 74,
        "party_at_vote_control": 200,
        "party_at_vote_switcher": 200,
        "party_at_vote_refusal": 100,
    }


def test_authority_is_zero_cost_and_precedes_outcome_generation() -> None:
    repo = Path(__file__).resolve().parents[2]
    record = build_u8b_finalization_authority(repo)

    assert record.corrected_regrade_attempted is False
    assert record.selection_pool_generated is False
    assert record.provider_calls == 0
    assert record.actual_cost_usd == "0.00"
    assert record.status == "FROZEN_AUTHORITY/NO_OUTCOME"


def test_stored_authority_is_exact() -> None:
    repo = Path(__file__).resolve().parents[2]
    record = build_u8b_finalization_authority(repo)
    stored = repo / "lab/qualification/specs/u8b_finalization_authority.json"

    assert stored.read_bytes() == canonical_json_bytes(record)
    assert U8BFinalizationAuthority.model_validate_json(stored.read_bytes()) == record
