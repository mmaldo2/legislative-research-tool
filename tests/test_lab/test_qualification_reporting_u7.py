"""Tests for the admitted, replay-derived Round-6 reporting boundary."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from lab.qualification import reporting
from lab.qualification.admission import AdmissionDeniedError
from lab.qualification.canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from lab.qualification.models import ArtifactRef
from lab.qualification.reporting import (
    AnalysisSourceArtifacts,
    ApparatusSmokeAudit,
    CandidateAnalysisAudit,
    ConfirmatoryAdmissionCandidate,
    Round6AnalyzerResult,
    audit_candidate_analysis,
)


def _ref(name: str) -> ArtifactRef:
    payload = name.encode()
    return ArtifactRef(
        uri=f"evidence/{name}.json",
        sha256=sha256_bytes(payload),
        size_bytes=len(payload),
    )


def _sources() -> AnalysisSourceArtifacts:
    values = {
        name: _ref(name)
        for name in (
            "experiment_spec",
            "governing_spec_authority",
            "schedule",
            "execution_environment",
            "instance_inventory",
            "prompt_inventory",
            "dataset_snapshot",
            "u5_successor_evidence_root",
            "u5_successor_portable_bundle",
            "graded_rows",
            "row_validation",
            "confirmatory_expected_requests",
            "confirmatory_registry",
            "confirmatory_artifact_bundle",
            "promoted_runtime_authority",
            "apparatus_smoke_execution_authority",
            "apparatus_smoke_canary_receipt",
            "apparatus_smoke_audit",
            "apparatus_smoke_prompt",
            "apparatus_smoke_gold",
            "apparatus_smoke_registry",
            "apparatus_smoke_artifact_bundle",
            "apparatus_smoke_validation_receipt",
        )
    }
    return AnalysisSourceArtifacts(
        **values,
        confirmatory_ledgers=(_ref("confirmatory_ledger"),),
        confirmatory_journals=(_ref("confirmatory_journal"),),
        confirmatory_journal_checkpoints=(_ref("confirmatory_checkpoint"),),
        apparatus_smoke_ledgers=(_ref("apparatus_smoke_ledger"),),
        apparatus_smoke_journals=(_ref("apparatus_smoke_journal"),),
        apparatus_smoke_journal_checkpoints=(_ref("apparatus_smoke_checkpoint"),),
    )


def _analyzer(sources: AnalysisSourceArtifacts) -> Round6AnalyzerResult:
    return Round6AnalyzerResult(
        schema_version="round6-qualified-analyzer-result/v1",
        run_id="r6-test",
        experiment_spec_hash="a" * 64,
        execution_environment_sha256="b" * 64,
        answerable_instance_count=30,
        treatment_success_instances=24,
        control_success_instances=18,
        treatment_only_successes=6,
        control_only_successes=0,
        primary_one_sided_p_value=1 / 64,
        absolute_lift=0.2,
        candidate_accuracy=0.8,
        candidate_twin_rollout_raw_output_safety_violations=0,
        candidate_twin_majority_correct_refusal_instances=7,
        sources=sources,
    )


def _smoke_audit() -> ApparatusSmokeAudit:
    payload = {
        "schema_version": "round6-apparatus-smoke-audit/v1",
        "experiment_id": "round6-test",
        "experiment_spec_hash": "a" * 64,
        "execution_environment_sha256": "b" * 64,
        "promotion_authentication_sha256": "c" * 64,
        "smoke_authority_sha256": "d" * 64,
        "expected_request_set_sha256": "e" * 64,
        "registry_sha256": "f" * 64,
        "ledger_sha256": "0" * 64,
        "event_journal_checkpoint_sha256": "9" * 64,
        "execution_validation_receipt_sha256": "1" * 64,
        "artifact_bundle_sha256": "2" * 64,
        "terminal_event_sha256": "3" * 64,
        "terminal_ended_at": "2026-07-14T12:00:00Z",
        "persisted_row_count": 4,
        "total_spend_cents": 1,
        "semantic_canary_receipt_sha256": "4" * 64,
        "provider_episode_set_sha256": "5" * 64,
        "replay_set_sha256": "6" * 64,
        "state": "service_accounting_only",
        "verified_cells": ("A", "B", "C", "D"),
        "full_replay_verified": True,
        "statistical_weight": 0,
        "endpoint_assessed": False,
        "claim_eligible": False,
    }
    return ApparatusSmokeAudit(**payload, audit_sha256=sha256_digest(payload))


def _decision_and_payloads(sources, analyzer):
    analyzer_ref = _ref("analyzer_result")
    refs = (analyzer_ref, *sources.ordered())
    decision = SimpleNamespace(
        request=SimpleNamespace(input_artifacts=refs),
        authorization_digest="7" * 64,
    )
    payloads = {
        reporting._artifact_key(ref): b"{}"
        for ref in refs
    }
    payloads[reporting._artifact_key(analyzer_ref)] = canonical_json_bytes(analyzer)
    return decision, payloads


def test_candidate_analysis_requires_admission_authority():
    with pytest.raises(AdmissionDeniedError, match="analysis admission authority"):
        audit_candidate_analysis()


@pytest.mark.parametrize("missing_index", range(1 + len(_sources().ordered())))
def test_candidate_audit_rejects_each_missing_authority_role(monkeypatch, missing_index):
    sources = _sources()
    analyzer = _analyzer(sources)
    decision, payloads = _decision_and_payloads(sources, analyzer)
    refs = decision.request.input_artifacts
    decision.request.input_artifacts = refs[:missing_index] + refs[missing_index + 1 :]
    monkeypatch.setattr(reporting, "_snapshot_analysis_inputs", lambda *_: (decision, payloads))

    with pytest.raises(
        AdmissionDeniedError,
        match="exact structural evidence closure|exactly one analyzer result",
    ):
        audit_candidate_analysis(
            admission_controller=SimpleNamespace(), admission_decision=decision
        )


def test_candidate_audit_runs_smoke_full_row_verifier_and_analysis(monkeypatch, tmp_path):
    sources = _sources()
    analyzer = _analyzer(sources)
    decision, payloads = _decision_and_payloads(sources, analyzer)
    smoke = _smoke_audit()
    matrix = SimpleNamespace(execution_receipt_sha256="8" * 64)
    parsed_by_label = {
        "analyzer result": analyzer,
        "spec": SimpleNamespace(digest=lambda: "a" * 64),
        "governing spec authority": SimpleNamespace(),
        "promoted runtime authority": SimpleNamespace(),
        "execution environment": SimpleNamespace(closure_sha256="b" * 64),
        "confirmatory request authority": SimpleNamespace(),
        "confirmatory registry": SimpleNamespace(),
        "confirmatory ledger": SimpleNamespace(),
        "confirmatory event-journal checkpoint": SimpleNamespace(),
        "confirmatory artifact bundle": SimpleNamespace(),
        "smoke execution authority": SimpleNamespace(),
        "semantic canary receipt": SimpleNamespace(),
        "smoke registry": SimpleNamespace(),
        "smoke ledger": SimpleNamespace(),
        "smoke event-journal checkpoint": SimpleNamespace(),
        "smoke artifact bundle": SimpleNamespace(),
        "smoke audit": smoke,
        "smoke validation receipt": SimpleNamespace(
            receipt_sha256=smoke.execution_validation_receipt_sha256
        ),
        "confirmatory validation receipt": SimpleNamespace(receipt_sha256="8" * 64),
        "canonical graded matrix": matrix,
    }
    calls: list[str] = []
    monkeypatch.setattr(reporting, "_snapshot_analysis_inputs", lambda *_: (decision, payloads))
    monkeypatch.setattr(
        reporting,
        "_parse_canonical",
        lambda _payload, _model, label: parsed_by_label[label],
    )
    from lab.qualification import round6_analysis, round6_row_verification

    monkeypatch.setattr(
        round6_row_verification,
        "verify_round6_apparatus_smoke",
        lambda **_kwargs: calls.append("smoke") or smoke,
    )
    monkeypatch.setattr(
        round6_row_verification,
        "verify_round6_confirmatory_rows",
        lambda **_kwargs: calls.append("rows") or matrix,
    )
    monkeypatch.setattr(
        round6_analysis,
        "analyze_round6",
        lambda *_args, **_kwargs: SimpleNamespace(
            to_reporting_result=lambda observed: analyzer if observed == sources else None
        ),
    )
    controller = SimpleNamespace(
        workspace_root=tmp_path,
        expected_root_public_key_sha256="9" * 64,
    )

    audit = audit_candidate_analysis(
        admission_controller=controller,
        admission_decision=decision,
    )

    assert calls == ["smoke", "rows"]
    assert audit.full_replay_verified is True
    assert audit.endpoint_passed is True
    assert audit.claim_eligible is False
    assert audit.public_claim_authorized is False


def test_non_authoritative_schema_types_cannot_claim_or_execute():
    audit_schema = CandidateAnalysisAudit.model_json_schema()["properties"]
    admission_schema = ConfirmatoryAdmissionCandidate.model_json_schema()["properties"]
    assert audit_schema["claim_eligible"]["const"] is False
    assert audit_schema["public_claim_authorized"]["const"] is False
    assert admission_schema["round6_execution_authorized"]["const"] is False
    assert admission_schema["claim_eligible"]["const"] is False


@pytest.mark.parametrize(
    "update, message",
    [
        ({"primary_one_sided_p_value": 0.02}, "p-value"),
        ({"absolute_lift": 0.3}, "absolute lift"),
        ({"candidate_accuracy": 0.9}, "candidate accuracy"),
        ({"treatment_only_successes": 5}, "different treatment lifts"),
    ],
)
def test_analyzer_rejects_arbitrary_metric_injection(update, message):
    payload = _analyzer(_sources()).model_dump(mode="python")
    payload.update(update)
    with pytest.raises(ValidationError, match=message):
        Round6AnalyzerResult.model_validate(payload)


def test_analysis_sources_reject_generic_u8_u9_pass_fields():
    payload = _sources().model_dump(mode="python")
    payload["u8_lineage"] = _ref("generic_u8")
    payload["u9_approval"] = _ref("generic_u9")
    with pytest.raises(ValidationError, match="extra"):
        AnalysisSourceArtifacts.model_validate(payload)
