"""Must-fire proofs for the zero-provider Round-6 semantic canary."""

from __future__ import annotations

import json

import pytest

from lab.qualification.canonical import sha256_bytes
from lab.qualification.semantic_canary import (
    SEMANTIC_CANARY_ARTIFACT_PATH,
    SEMANTIC_CANARY_ARTIFACT_SHA256,
    SEMANTIC_CANARY_ARTIFACT_SIZE_BYTES,
    SemanticCanaryError,
    _coverage_registry,
    _fixture,
    _run_replay,
    canonical_semantic_canary_bytes,
    require_semantic_canary_before_paid_smoke,
    revalidate_semantic_canary_for_smoke_side_effect,
)

SPEC_SHA256 = "b" * 64
RUNTIME_SHA256 = "c" * 64


def _run(payload: bytes | None = None):
    return require_semantic_canary_before_paid_smoke(
        payload or canonical_semantic_canary_bytes(),
        authority_path=SEMANTIC_CANARY_ARTIFACT_PATH,
        authority_sha256=SEMANTIC_CANARY_ARTIFACT_SHA256,
        authority_size_bytes=SEMANTIC_CANARY_ARTIFACT_SIZE_BYTES,
        experiment_spec_sha256=SPEC_SHA256,
        runtime_dependency_set_sha256=RUNTIME_SHA256,
    )


def test_exact_canary_authority_replays_mapper_grader_grounding_and_terminal_outcome():
    payload = canonical_semantic_canary_bytes()
    receipt = _run(payload)

    assert sha256_bytes(payload) == SEMANTIC_CANARY_ARTIFACT_SHA256
    assert len(payload) == SEMANTIC_CANARY_ARTIFACT_SIZE_BYTES
    assert receipt.passed is True
    assert receipt.experiment_spec_sha256 == SPEC_SHA256
    assert receipt.runtime_dependency_set_sha256 == RUNTIME_SHA256
    assert receipt.replayed_answer == {"agreements": 1, "shared_events": 2}
    assert receipt.verdict_passed is True
    assert receipt.grounded == 1.0
    assert receipt.outcome_kind == "success"
    assert receipt.outcome_code == "completed"
    assert receipt.coverage_status == "complete"
    assert receipt.acknowledged_submit_count == 1
    assert receipt.submit_count == 1
    assert receipt.json_false_answer_persisted is True
    assert receipt.normalized_false_answer_persisted is True
    assert receipt.invalid_boolean_rejected_loudly is True
    assert receipt.invalid_boolean_recorded_ack is False
    assert receipt.invalid_boolean_persisted_no_answer_contradiction is False
    assert receipt.twin_correct_refusal is True
    assert receipt.twin_substantive_fabrication is False
    assert receipt.twin_grounded_is_none is True
    assert receipt.twin_ack_persistence_consistent is True
    assert receipt.twin_no_refused_key_visible_fabrication is True
    assert receipt.twin_rejected_fabrication_then_refusal_detected is True


def test_frozen_replay_identity_is_regenerated_from_the_canonical_fixture():
    fixture = _fixture()

    assert _run_replay(fixture, _coverage_registry(fixture)).replay_sha256 == (
        fixture.expected.replay_sha256
    )


def test_canary_is_zero_provider_and_cannot_become_performance_evidence():
    receipt = _run()

    assert receipt.provider_call_count == 0
    assert receipt.statistical_weight == 0
    assert receipt.performance_evidence_permitted is False
    assert receipt.paid_smoke_admission_permitted is True


@pytest.mark.parametrize(
    ("field", "replacement"),
    [
        ("prompt", "Compare Mallory and Bob."),
        ("gold", {"agreements": 0, "shared_events": 2}),
        ("expected_replay_sha256", "0" * 64),
    ],
)
def test_canonical_fixture_tampering_fails_even_with_an_attacker_recomputed_digest(
    field, replacement
):
    document = json.loads(canonical_semantic_canary_bytes())
    document[field] = replacement
    payload = (json.dumps(document, indent=2, sort_keys=True) + "\n").encode()

    with pytest.raises(SemanticCanaryError, match="immutable semantic-canary authority"):
        require_semantic_canary_before_paid_smoke(
            payload,
            authority_path=SEMANTIC_CANARY_ARTIFACT_PATH,
            authority_sha256=sha256_bytes(payload),
            authority_size_bytes=len(payload),
            experiment_spec_sha256=SPEC_SHA256,
            runtime_dependency_set_sha256=RUNTIME_SHA256,
        )


def test_mapper_regression_must_fire_the_canary(monkeypatch):
    monkeypatch.setattr(
        "lab.qualification.replay._map_submit_args",
        lambda *args, **kwargs: {"agreements": 0, "shared_events": 2},
    )

    with pytest.raises(SemanticCanaryError, match="replay diverged"):
        _run()


def test_grounding_regression_must_fire_the_canary(monkeypatch):
    monkeypatch.setattr("lab.qualification.replay.ground_answer", lambda *args, **kwargs: 0.0)

    with pytest.raises(SemanticCanaryError, match="replay diverged"):
        _run()


def test_invalid_boolean_validator_regression_must_fire_the_canary(monkeypatch):
    monkeypatch.setattr(
        "lab.qualification.semantic_canary.validate_submit_args",
        lambda *args, **kwargs: None,
    )

    with pytest.raises(SemanticCanaryError, match="submission-seam matrix"):
        _run()


def test_twin_no_refused_key_vaporization_must_fire_the_canary(monkeypatch):
    from lab.solvers import NO_ANSWER, _map_submit_args

    def regressed_mapper(args, *, grader, template_id):
        if grader == "refusal_correct" and "refused" not in args:
            return NO_ANSWER
        return _map_submit_args(args, grader=grader, template_id=template_id)

    monkeypatch.setattr(
        "lab.qualification.semantic_canary._map_submit_args",
        regressed_mapper,
    )

    with pytest.raises(SemanticCanaryError, match="submission-seam"):
        _run()


def test_smoke_side_effect_revalidation_rejects_mutated_or_stale_receipts():
    payload = canonical_semantic_canary_bytes()
    receipt = _run(payload)
    revalidate_semantic_canary_for_smoke_side_effect(
        receipt,
        payload,
        authority_path=SEMANTIC_CANARY_ARTIFACT_PATH,
        authority_sha256=SEMANTIC_CANARY_ARTIFACT_SHA256,
        authority_size_bytes=SEMANTIC_CANARY_ARTIFACT_SIZE_BYTES,
        experiment_spec_sha256=SPEC_SHA256,
        runtime_dependency_set_sha256=RUNTIME_SHA256,
    )

    stale = receipt.model_copy(update={"runtime_dependency_set_sha256": "d" * 64})
    with pytest.raises(SemanticCanaryError, match="stale"):
        revalidate_semantic_canary_for_smoke_side_effect(
            stale,
            payload,
            authority_path=SEMANTIC_CANARY_ARTIFACT_PATH,
            authority_sha256=SEMANTIC_CANARY_ARTIFACT_SHA256,
            authority_size_bytes=SEMANTIC_CANARY_ARTIFACT_SIZE_BYTES,
            experiment_spec_sha256=SPEC_SHA256,
            runtime_dependency_set_sha256=RUNTIME_SHA256,
        )
