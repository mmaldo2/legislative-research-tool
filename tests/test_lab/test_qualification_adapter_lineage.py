from __future__ import annotations

import json
from dataclasses import dataclass

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pydantic import ValidationError

from lab.qualification.adapter_lineage import (
    U8_EXPOSURE_AXIS_POLICIES,
    AdapterIdentity,
    AdapterLineageAuthority,
    ApplicableCanaryEvidence,
    BaseModelIdentity,
    CandidateIdentity,
    CheckpointSelection,
    CorpusFileIdentity,
    DependencyIdentity,
    ExposureAudit,
    ExposureInventory,
    ExposureRecord,
    LineageAssessmentStatus,
    NoFallbackEvidence,
    ProviderEvidenceEnvelope,
    ProviderServiceBinding,
    ProviderServiceEvidence,
    ProviderTrustAnchor,
    RuntimeIdentity,
    ScopeAxisCount,
    TrainingConfiguration,
    TrainingCorpusManifest,
    assess_adapter_lineage,
    derive_exposure_axis_audits,
)
from lab.qualification.canonical import canonical_json_bytes, sha256_bytes, sha256_digest


def _digest_model(model: object) -> str:
    return sha256_digest(model)


def _jsonl(*rows: dict[str, object]) -> bytes:
    return b"".join(canonical_json_bytes(row) + b"\n" for row in rows)


def _training_configuration() -> TrainingConfiguration:
    values = {
        "trainer": "tinker_lora_sft",
        "lora_rank": 32,
        "batch_size": 16,
        "epochs": 2,
        "learning_rate_decimal": "0.0002",
        "seed": 42,
        "max_sequence_length": 32768,
        "renderer": "qwen3_5_disable_thinking",
        "loss": "next_token_cross_entropy",
    }
    return TrainingConfiguration(**values, configuration_sha256=sha256_digest(values))


def _runtime() -> RuntimeIdentity:
    dependencies = (
        DependencyIdentity(
            name="pydantic",
            version="2.11.7",
            artifact_sha256="1" * 64,
        ),
        DependencyIdentity(
            name="tinker",
            version="0.22.7",
            artifact_sha256="2" * 64,
        ),
    )
    values = {
        "python_implementation": "CPython",
        "python_version": "3.12.10",
        "platform_identity": "linux-x86_64-glibc-2.39",
        "dependency_lock_sha256": "3" * 64,
        "dependencies": dependencies,
        "dependency_set_sha256": sha256_digest(dependencies),
    }
    return RuntimeIdentity(**values, runtime_sha256=sha256_digest(values))


def _inventory() -> ExposureInventory:
    records = []
    counts = []
    for index, (axis, _) in enumerate(U8_EXPOSURE_AXIS_POLICIES):
        training = sha256_bytes(f"training-{axis}-{index}".encode())
        evaluation = training if index < 2 else sha256_bytes(f"evaluation-{axis}-{index}".encode())
        records.extend(
            (
                ExposureRecord(
                    scope="evaluation",
                    axis=axis,
                    identity_sha256=evaluation,
                    source_identity_sha256="4" * 64,
                ),
                ExposureRecord(
                    scope="training",
                    axis=axis,
                    identity_sha256=training,
                    source_identity_sha256="5" * 64,
                ),
            )
        )
        counts.extend(
            (
                ScopeAxisCount(scope="evaluation", axis=axis, count=1),
                ScopeAxisCount(scope="training", axis=axis, count=1),
            )
        )
    records_tuple = tuple(sorted(records, key=lambda item: item.sort_key()))
    counts_tuple = tuple(sorted(counts, key=lambda item: item.sort_key()))
    return ExposureInventory(
        records=records_tuple,
        scope_axis_counts=counts_tuple,
        inventory_sha256=sha256_digest(records_tuple),
    )


@dataclass(frozen=True)
class Control:
    authority: AdapterLineageAuthority
    authority_payload: bytes
    authority_sha256: str
    corpus_payload: bytes
    corpus_files: dict[str, bytes]
    exposure_inventory_payload: bytes
    exposure_audit_payload: bytes
    provider_payload: bytes
    private_key: Ed25519PrivateKey


def _control() -> Control:
    corpus_files = {
        "corpora/train-a.jsonl": _jsonl(
            {"messages": [{"role": "user", "content": "a"}]},
            {"messages": [{"role": "assistant", "content": "b"}]},
        ),
        "corpora/train-b.jsonl": _jsonl(
            {"messages": [{"role": "user", "content": "c"}]}
        ),
    }
    corpus_entries = tuple(
        CorpusFileIdentity(
            path=path,
            sha256=sha256_bytes(payload),
            size_bytes=len(payload),
            record_count=payload.count(b"\n"),
        )
        for path, payload in sorted(corpus_files.items())
    )
    corpus = TrainingCorpusManifest(
        files=corpus_entries,
        total_size_bytes=sum(item.size_bytes for item in corpus_entries),
        total_record_count=sum(item.record_count for item in corpus_entries),
        corpus_set_sha256=sha256_digest(corpus_entries),
    )
    corpus_payload = canonical_json_bytes(corpus)

    candidate = CandidateIdentity(
        candidate_id="round6-candidate-7f6a9102",
        base_model=BaseModelIdentity(
            model_id="Qwen/Qwen3.5-4B",
            revision="a" * 40,
            weight_sha256="b" * 64,
        ),
        adapter=AdapterIdentity(
            adapter_id="round6-adapter-7f6a9102",
            immutable_weight_sha256="c" * 64,
            provider_sampler_path=(
                "tinker://b708d93e-a779-5a3b-8c0b-eb61fdc55ccd:train:0/"
                "sampler_weights/round6-adapter-7f6a9102"
            ),
        ),
    )
    checkpoint = CheckpointSelection(
        rule="precommitted_exact_checkpoint",
        checkpoint_id="checkpoint-7f6a9102",
        checkpoint_step=239,
        provider_checkpoint_path=candidate.adapter.provider_sampler_path,
        immutable_weight_sha256=candidate.adapter.immutable_weight_sha256,
        selection_commitment_sha256="d" * 64,
    )
    training = _training_configuration()
    runtime = _runtime()
    inventory = _inventory()
    inventory_payload = canonical_json_bytes(inventory)
    axis_audits = derive_exposure_axis_audits(inventory)
    audit = ExposureAudit(
        inventory_sha256=sha256_bytes(inventory_payload),
        axes=axis_audits,
        audit_sha256=sha256_digest(axis_audits),
    )
    audit_payload = canonical_json_bytes(audit)

    canary = ApplicableCanaryEvidence(
        canary_kind="adapter_behavioral_fingerprint",
        challenge_sha256="6" * 64,
        expected_response_sha256="7" * 64,
        observed_response_sha256="7" * 64,
        endpoint_id="endpoint-7f6a9102",
        applicable_adapter_weight_sha256=candidate.adapter.immutable_weight_sha256,
        verdict="pass",
    )
    binding = ProviderServiceBinding(
        service_run_id="run-7f6a9102",
        service_checkpoint_id=checkpoint.checkpoint_id,
        service_endpoint_id=canary.endpoint_id,
        bound_adapter_id=candidate.adapter.adapter_id,
        bound_adapter_weight_sha256=candidate.adapter.immutable_weight_sha256,
        bound_base_model_id=candidate.base_model.model_id,
        bound_base_model_revision=candidate.base_model.revision,
    )
    no_fallback = NoFallbackEvidence(
        evidence_source="provider_endpoint_introspection",
        requested_endpoint_id=binding.service_endpoint_id,
        observed_endpoint_id=binding.service_endpoint_id,
        requested_adapter_weight_sha256=candidate.adapter.immutable_weight_sha256,
        observed_adapter_weight_sha256=candidate.adapter.immutable_weight_sha256,
        fallback_detected=False,
    )
    package = ProviderServiceEvidence(
        evidence_origin="provider_signed_service_response",
        request_echo_only=False,
        provider_id="tinker",
        service_response_id="response-7f6a9102",
        response_body_sha256="8" * 64,
        candidate=candidate,
        checkpoint=checkpoint,
        corpus_manifest_sha256=sha256_bytes(corpus_payload),
        training_configuration_sha256=_digest_model(training),
        training_code_commit_sha="e" * 40,
        runtime_identity_sha256=_digest_model(runtime),
        dependency_set_sha256=runtime.dependency_set_sha256,
        exposure_inventory_sha256=sha256_bytes(inventory_payload),
        exposure_audit_sha256=sha256_bytes(audit_payload),
        binding=binding,
        no_fallback=no_fallback,
        canary=canary,
    )
    private_key = Ed25519PrivateKey.from_private_bytes(b"\x01" * 32)
    public_bytes = private_key.public_key().public_bytes_raw()
    envelope = ProviderEvidenceEnvelope(
        package=package,
        signer_key_id="tinker-lineage-test-key-2026",
        signature_hex=private_key.sign(canonical_json_bytes(package)).hex(),
    )
    provider_payload = canonical_json_bytes(envelope)
    trust = ProviderTrustAnchor(
        provider_id="tinker",
        signer_key_id=envelope.signer_key_id,
        public_key_hex=public_bytes.hex(),
        public_key_sha256=sha256_bytes(public_bytes),
    )
    authority = AdapterLineageAuthority(
        candidate=candidate,
        checkpoint=checkpoint,
        corpus_manifest_sha256=sha256_bytes(corpus_payload),
        training_configuration=training,
        training_code_commit_sha=package.training_code_commit_sha,
        runtime=runtime,
        exposure_inventory_sha256=sha256_bytes(inventory_payload),
        exposure_audit_sha256=sha256_bytes(audit_payload),
        provider_evidence_sha256=sha256_bytes(provider_payload),
        provider_trust=trust,
        applicable_canary_challenge_sha256=canary.challenge_sha256,
    )
    authority_payload = canonical_json_bytes(authority)
    return Control(
        authority=authority,
        authority_payload=authority_payload,
        authority_sha256=sha256_bytes(authority_payload),
        corpus_payload=corpus_payload,
        corpus_files=corpus_files,
        exposure_inventory_payload=inventory_payload,
        exposure_audit_payload=audit_payload,
        provider_payload=provider_payload,
        private_key=private_key,
    )


def _assess(control: Control, **updates: object):
    values = {
        "authority_payload": control.authority_payload,
        "expected_authority_sha256": control.authority_sha256,
        "corpus_manifest_payload": control.corpus_payload,
        "corpus_files": control.corpus_files,
        "exposure_inventory_payload": control.exposure_inventory_payload,
        "exposure_audit_payload": control.exposure_audit_payload,
        "provider_evidence_payload": control.provider_payload,
        "verifier_implementation_commit_sha": "f" * 40,
    }
    values.update(updates)
    return assess_adapter_lineage(**values)


def _resign_package(control: Control, **updates: object) -> bytes:
    envelope = ProviderEvidenceEnvelope.model_validate_json(control.provider_payload)
    package_values = envelope.package.model_dump(mode="python")
    package_values.update(updates)
    package = ProviderServiceEvidence(**package_values)
    return canonical_json_bytes(
        ProviderEvidenceEnvelope(
            package=package,
            signer_key_id=envelope.signer_key_id,
            signature_hex=control.private_key.sign(canonical_json_bytes(package)).hex(),
        )
    )


def _authority_with_provider(control: Control, provider_payload: bytes) -> tuple[bytes, str]:
    values = control.authority.model_dump(mode="python")
    values["provider_evidence_sha256"] = sha256_bytes(provider_payload)
    authority = AdapterLineageAuthority(**values)
    payload = canonical_json_bytes(authority)
    return payload, sha256_bytes(payload)


def test_complete_semantic_lineage_verifies_deterministically():
    control = _control()
    first = _assess(control)
    second = _assess(control)

    assert first == second
    assert first.status == LineageAssessmentStatus.VERIFIED
    assert first.reasons == ()
    assert first.receipt is not None
    assert first.receipt.provider_calls == 0
    assert first.receipt.cost_cents == 0


def test_missing_provider_evidence_is_fail_closed_incomplete():
    control = _control()
    assessment = _assess(control, provider_evidence_payload=None)

    assert assessment.status == LineageAssessmentStatus.INCOMPLETE
    assert assessment.reasons == ("provider_evidence_missing",)
    assert assessment.receipt is None


@pytest.mark.parametrize("alias", ["latest", "current", "default", "production"])
def test_mutable_candidate_aliases_are_rejected(alias: str):
    with pytest.raises(ValidationError, match="immutable identifier"):
        CandidateIdentity(
            candidate_id=alias,
            base_model=BaseModelIdentity(
                model_id="Qwen/Qwen3.5-4B", revision="a" * 40, weight_sha256="b" * 64
            ),
            adapter=AdapterIdentity(
                adapter_id="round6-adapter-7f6a9102",
                immutable_weight_sha256="c" * 64,
                provider_sampler_path="tinker://run/sampler_weights/adapter-7f6a9102",
            ),
        )


def test_mutable_base_revision_and_dependency_version_are_rejected():
    with pytest.raises(ValidationError, match="revision"):
        BaseModelIdentity(model_id="Qwen/Qwen3.5-4B", revision="latest", weight_sha256="b" * 64)
    with pytest.raises(ValidationError, match="immutable version"):
        DependencyIdentity(name="tinker", version="latest", artifact_sha256="2" * 64)


def test_historical_adapter_identity_can_be_authenticated_without_becoming_eligible():
    identity = AdapterIdentity(
        adapter_id="r5sft0-ep2",
        immutable_weight_sha256="c" * 64,
        provider_sampler_path=(
            "tinker://b708d93e-a779-5a3b-8c0b-eb61fdc55ccd:train:0/"
            "sampler_weights/r5sft0-ep2"
        ),
    )

    assert identity.adapter_id == "r5sft0-ep2"
    assert identity.immutable_weight_sha256 == "c" * 64


def test_duplicate_and_case_colliding_corpus_paths_are_rejected():
    item = CorpusFileIdentity(
        path="corpora/train.jsonl", sha256="a" * 64, size_bytes=1, record_count=1
    )
    collision = item.model_copy(update={"path": "Corpora/Train.jsonl"})
    with pytest.raises(ValidationError, match="unique without case collisions"):
        TrainingCorpusManifest(
            files=(collision, item),
            total_size_bytes=2,
            total_record_count=2,
            corpus_set_sha256=sha256_digest((collision, item)),
        )


def test_corpus_bytes_substitution_is_detected():
    control = _control()
    files = dict(control.corpus_files)
    files["corpora/train-a.jsonl"] += canonical_json_bytes({"injected": True}) + b"\n"
    assessment = _assess(control, corpus_files=files)

    assert assessment.status == LineageAssessmentStatus.INCOMPLETE
    assert "corpus_content_mismatch" in assessment.reasons


def test_exposure_audit_substitution_is_detected():
    control = _control()
    decoded = json.loads(control.exposure_audit_payload)
    decoded["axes"][0]["overlap_count"] += 1
    payload = canonical_json_bytes(decoded)
    assessment = _assess(control, exposure_audit_payload=payload)

    assert assessment.status == LineageAssessmentStatus.INCOMPLETE
    assert "exposure_audit_substitution" in assessment.reasons


@pytest.mark.parametrize(
    ("field", "replacement", "reason"),
    [
        ("candidate", "adapter", "provider_adapter_substitution"),
        ("checkpoint", "checkpoint", "provider_checkpoint_substitution"),
        ("runtime_identity_sha256", "runtime", "provider_runtime_substitution"),
        ("dependency_set_sha256", "dependency", "provider_dependency_substitution"),
    ],
)
def test_provider_identity_substitutions_are_detected(field: str, replacement: str, reason: str):
    control = _control()
    envelope = ProviderEvidenceEnvelope.model_validate_json(control.provider_payload)
    package = envelope.package
    if replacement == "adapter":
        adapter = package.candidate.adapter.model_copy(
            update={"immutable_weight_sha256": "9" * 64}
        )
        value = package.candidate.model_copy(update={"adapter": adapter})
    elif replacement == "checkpoint":
        value = package.checkpoint.model_copy(update={"checkpoint_id": "checkpoint-ffffffff"})
    else:
        value = "9" * 64
    provider = _resign_package(control, **{field: value})
    authority_payload, authority_sha = _authority_with_provider(control, provider)
    assessment = _assess(
        control,
        authority_payload=authority_payload,
        expected_authority_sha256=authority_sha,
        provider_evidence_payload=provider,
    )

    assert assessment.status == LineageAssessmentStatus.INCOMPLETE
    assert reason in assessment.reasons


def test_binding_and_no_fallback_substitutions_are_detected():
    control = _control()
    envelope = ProviderEvidenceEnvelope.model_validate_json(control.provider_payload)
    binding = envelope.package.binding.model_copy(
        update={"bound_adapter_weight_sha256": "9" * 64}
    )
    no_fallback = envelope.package.no_fallback.model_copy(
        update={"observed_adapter_weight_sha256": "9" * 64}
    )
    provider = _resign_package(control, binding=binding, no_fallback=no_fallback)
    authority_payload, authority_sha = _authority_with_provider(control, provider)
    assessment = _assess(
        control,
        authority_payload=authority_payload,
        expected_authority_sha256=authority_sha,
        provider_evidence_payload=provider,
    )

    assert assessment.status == LineageAssessmentStatus.INCOMPLETE
    assert "provider_binding_substitution" in assessment.reasons
    assert "provider_no_fallback_substitution" in assessment.reasons


def test_self_attested_caller_echo_and_bad_signature_never_verify():
    control = _control()
    decoded = json.loads(control.provider_payload)
    decoded["package"]["evidence_origin"] = "caller_echo"
    caller_echo = canonical_json_bytes(decoded)
    authority_payload, authority_sha = _authority_with_provider(control, caller_echo)
    assessment = _assess(
        control,
        authority_payload=authority_payload,
        expected_authority_sha256=authority_sha,
        provider_evidence_payload=caller_echo,
    )
    assert "provider_evidence_invalid" in assessment.reasons

    decoded = json.loads(control.provider_payload)
    decoded["signature_hex"] = "00" * 64
    bad_signature = canonical_json_bytes(decoded)
    authority_payload, authority_sha = _authority_with_provider(control, bad_signature)
    assessment = _assess(
        control,
        authority_payload=authority_payload,
        expected_authority_sha256=authority_sha,
        provider_evidence_payload=bad_signature,
    )
    assert "provider_signature_invalid" in assessment.reasons


def test_applicable_canary_mismatch_is_detected():
    control = _control()
    envelope = ProviderEvidenceEnvelope.model_validate_json(control.provider_payload)
    canary = envelope.package.canary.model_copy(update={"observed_response_sha256": "9" * 64})
    provider = _resign_package(control, canary=canary)
    authority_payload, authority_sha = _authority_with_provider(control, provider)
    assessment = _assess(
        control,
        authority_payload=authority_payload,
        expected_authority_sha256=authority_sha,
        provider_evidence_payload=provider,
    )

    assert assessment.status == LineageAssessmentStatus.INCOMPLETE
    assert "applicable_canary_failed" in assessment.reasons


def test_noncanonical_receipt_payload_is_rejected():
    control = _control()
    noncanonical = json.dumps(json.loads(control.provider_payload), indent=2).encode()
    authority_payload, authority_sha = _authority_with_provider(control, noncanonical)
    assessment = _assess(
        control,
        authority_payload=authority_payload,
        expected_authority_sha256=authority_sha,
        provider_evidence_payload=noncanonical,
    )

    assert assessment.status == LineageAssessmentStatus.INCOMPLETE
    assert "provider_evidence_invalid" in assessment.reasons
