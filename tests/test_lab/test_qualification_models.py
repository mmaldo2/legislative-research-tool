"""Proof-first contract tests for qualification canonicalization and models.

These tests intentionally target only the public ``lab.qualification`` API.  The
implementation lands separately; until then this module is expected to fail at import.
"""

import math
from pathlib import Path

import pytest
from pydantic import ValidationError

from lab.qualification.canonical import canonical_json_bytes, sha256_digest
from lab.qualification.models import (
    ArtifactRef,
    ComponentIdentity,
    ComponentKind,
    EvidenceBinding,
    EvidenceStatus,
    ExecutionMode,
    QualificationEvent,
    QualificationRecord,
    QualificationState,
)


def _component() -> ComponentIdentity:
    return ComponentIdentity(
        kind=ComponentKind.TASK,
        name="lift.pairwise2_118house",
        version="v1",
    )


def _artifact() -> ArtifactRef:
    return ArtifactRef(
        uri="cas://sha256/" + "a" * 64,
        sha256="a" * 64,
    )


def _binding() -> EvidenceBinding:
    return EvidenceBinding(
        key="task_contract",
        status=EvidenceStatus.PRESENT,
        artifact=_artifact(),
    )


def _record() -> QualificationRecord:
    return QualificationRecord(
        component=_component(),
        execution_mode=ExecutionMode.QUALIFICATION_ONLY,
        evidence=(_binding(),),
    )


def test_canonical_json_is_mapping_order_independent_but_list_order_sensitive():
    left = {"z": [1, 2], "a": {"y": True, "x": None}}
    right = {"a": {"x": None, "y": True}, "z": [1, 2]}

    assert canonical_json_bytes(left) == canonical_json_bytes(right)
    assert sha256_digest(left) == sha256_digest(right)
    assert canonical_json_bytes({"items": [1, 2]}) != canonical_json_bytes({"items": [2, 1]})


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_canonical_json_rejects_non_finite_numbers_at_any_depth(bad):
    with pytest.raises((TypeError, ValueError), match="(?i)(nan|inf|finite|json)"):
        canonical_json_bytes({"nested": [0, {"bad": bad}]})
    with pytest.raises((TypeError, ValueError), match="(?i)(nan|inf|finite|json)"):
        sha256_digest({"bad": bad})


def test_sha256_digest_is_lowercase_hex_over_the_canonical_bytes():
    digest = sha256_digest({"b": 2, "a": 1})
    assert len(digest) == 64
    assert digest == digest.lower()
    assert set(digest) <= set("0123456789abcdef")


@pytest.mark.parametrize(
    "value, field",
    [
        (_component(), "name"),
        (_artifact(), "uri"),
        (_binding(), "key"),
        (_record(), "execution_mode"),
    ],
)
def test_qualification_models_are_frozen(value, field):
    with pytest.raises((AttributeError, TypeError, ValidationError)):
        setattr(value, field, getattr(value, field))


@pytest.mark.parametrize(
    "model, kwargs",
    [
        (
            ComponentIdentity,
            {"kind": ComponentKind.TASK, "name": "t", "version": "v1"},
        ),
        (ArtifactRef, {"uri": "cas://sha256/" + "b" * 64, "sha256": "b" * 64}),
        (
            EvidenceBinding,
            {
                "key": "task_contract",
                "status": EvidenceStatus.PRESENT,
                "artifact": _artifact(),
            },
        ),
        (
            QualificationRecord,
            {
                "component": _component(),
                "execution_mode": ExecutionMode.QUALIFICATION_ONLY,
                "evidence": (_binding(),),
            },
        ),
    ],
)
def test_qualification_models_forbid_unknown_fields(model, kwargs):
    with pytest.raises(ValidationError):
        model(**kwargs, silently_ignored="not allowed")


def test_public_enum_states_needed_by_the_registry_are_distinct():
    assert {
        QualificationState.DRAFT,
        QualificationState.QUALIFIED,
        QualificationState.SUSPENDED,
        QualificationState.RETIRED,
    } == set(QualificationState)
    assert ExecutionMode.QUALIFICATION_ONLY != ExecutionMode.PRODUCTION


def test_qualification_event_is_a_frozen_extra_forbidden_public_model():
    fields = set(QualificationEvent.model_fields)
    assert {
        "component",
        "target_state",
        "record",
        "actor",
        "reason",
        "timestamp",
        "previous_event_hash",
        "event_hash",
    } <= fields
    assert QualificationEvent.model_config.get("frozen") is True
    assert QualificationEvent.model_config.get("extra") == "forbid"


def test_authority_models_reject_direct_type_coercion():
    with pytest.raises(ValidationError):
        ArtifactRef(
            uri="cas://sha256/" + "d" * 64,
            sha256="d" * 64,
            size_bytes="12",
        )


def test_qualification_record_metadata_is_an_immutable_canonical_tuple():
    record = QualificationRecord(
        component=_component(),
        execution_mode=ExecutionMode.QUALIFICATION_ONLY,
        evidence=(_binding(),),
        metadata=(("phase", "u1"), ("zero_spend", True)),
    )

    assert isinstance(record.metadata, tuple)
    assert record.metadata == (("phase", "u1"), ("zero_spend", True))
    with pytest.raises((AttributeError, TypeError)):
        record.metadata.append(("mutated", True))
    with pytest.raises(ValidationError):
        QualificationRecord(
            component=_component(),
            execution_mode=ExecutionMode.QUALIFICATION_ONLY,
            evidence=(_binding(),),
            metadata={"phase": "u1"},
        )


def test_canonical_json_rejects_non_string_mapping_keys_and_paths():
    with pytest.raises(TypeError, match="(?i)string.*key|mapping.*key"):
        canonical_json_bytes({1: "integer key", "1": "string key"})
    with pytest.raises(TypeError, match="(?i)path|canonical"):
        canonical_json_bytes({"path": Path("windows\\and/posix")})


def test_policy_and_approval_bindings_are_public_strict_immutable_models():
    from lab.qualification import models

    policy_type = getattr(models, "QualificationPolicy")
    approval_type = getattr(models, "ApprovalBinding")
    assert policy_type.model_config.get("frozen") is True
    assert policy_type.model_config.get("extra") == "forbid"
    assert approval_type.model_config.get("frozen") is True
    assert approval_type.model_config.get("extra") == "forbid"
    assert {"component_kind", "required_evidence", "required_approvals"} <= set(
        policy_type.model_fields
    )
    assert {"key", "artifact"} <= set(approval_type.model_fields)
    assert "policy" in QualificationRecord.model_fields
