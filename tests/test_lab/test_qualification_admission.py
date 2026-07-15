"""Central admission denies before external interaction, spend, or output mutation."""

from __future__ import annotations

import subprocess

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from lab.qualification.admission import (
    AdmissionController,
    AdmissionDeniedError,
    AdmissionPurpose,
    AdmissionRequest,
    enforce_admission,
    enforce_runtime_components,
    verify_input_artifacts,
)
from lab.qualification.canonical import canonical_json_bytes, sha256_bytes
from lab.qualification.inventory import bootstrap_draft_portfolio
from lab.qualification.models import (
    ApprovalBinding,
    ApprovalDecision,
    ArtifactRef,
    AttestationResult,
    ComponentIdentity,
    ComponentKind,
    ComponentRef,
    EvidenceAttestation,
    EvidenceBinding,
    EvidenceStatus,
    ExecutionMode,
    QualificationHeadBinding,
    QualificationRecord,
    QualificationState,
    QualificationTrustPolicy,
    ReviewerApproval,
    ReviewerTrust,
    VerifierTrust,
)
from lab.qualification.registry import QualificationRegistry

NOW = "2026-07-10T12:00:00Z"
EVIDENCE_AT = "2026-07-10T11:55:00Z"
DRAFT_AT = "2026-07-10T11:57:00Z"
QUALIFIED_AT = "2026-07-10T11:58:00Z"
SUSPENDED_AT = "2026-07-10T12:01:00Z"
EXPIRES_AT = "2026-08-10T00:00:00Z"


def _draft_request(tmp_path, *, purpose=AdmissionPurpose.QUALIFICATION_EVIDENCE, external=False):
    registry = QualificationRegistry(tmp_path / "registry")
    events = bootstrap_draft_portfolio(registry, actor="test", timestamp="2026-07-10T00:00:00Z")
    event = next(item for item in events if item.component.kind == ComponentKind.TASK)
    task = event.component
    request = AdmissionRequest(
        purpose=purpose,
        execution_mode=ExecutionMode.QUALIFICATION_ONLY,
        components=(ComponentRef(component=task, record=event.record),),
        output_namespace="lab/qualification/artifacts/test-run",
        external_interaction=external,
        run_id="test-run",
    )
    return AdmissionController.for_testing(
        registry, clock=lambda: NOW, workspace_root=tmp_path
    ), request


def test_qualification_only_authorization_is_permanently_diagnostic_and_isolated(tmp_path):
    controller, request = _draft_request(tmp_path)
    decision = controller.authorize(request)

    assert decision.diagnostic_only is True
    assert decision.request.output_namespace.startswith("lab/qualification/artifacts/")
    assert controller.revalidate(decision).authorization_digest == decision.authorization_digest


def test_qualification_only_reserves_a_fresh_leaf_and_rejects_resume_or_restart(tmp_path):
    controller, request = _draft_request(tmp_path)
    decision = controller.authorize(request)
    output_leaf = tmp_path / "lab" / "qualification" / "artifacts" / "test-run"

    assert output_leaf.is_dir()
    assert controller.revalidate(decision).authorization_digest == decision.authorization_digest
    with pytest.raises(AdmissionDeniedError, match="already exists|resume/reuse"):
        controller.authorize(request)

    restarted = AdmissionController.for_testing(
        controller.registry,
        clock=lambda: NOW,
        workspace_root=tmp_path,
    )
    with pytest.raises(AdmissionDeniedError, match="already exists|resume/reuse"):
        restarted.authorize(request)


def test_diagnostic_revalidation_rejects_any_relabelled_request_field(tmp_path):
    controller, request = _draft_request(tmp_path)
    decision = controller.authorize(request)
    relabelled_request = request.model_copy(update={"repository_clean": True})
    relabelled = decision.model_copy(update={"request": relabelled_request})

    with pytest.raises(AdmissionDeniedError, match="reservation|authority moved"):
        controller.revalidate(relabelled)


def test_admission_requires_run_id_and_matching_output_leaf(tmp_path):
    controller, request = _draft_request(tmp_path)

    with pytest.raises(AdmissionDeniedError, match="nonempty run_id"):
        controller.authorize(request.model_copy(update={"run_id": None}))
    with pytest.raises(AdmissionDeniedError, match="match the output namespace leaf"):
        controller.authorize(request.model_copy(update={"run_id": "different"}))


def test_qualification_only_cannot_authorize_external_interaction(tmp_path):
    controller, request = _draft_request(tmp_path, external=True)
    try:
        controller.authorize(request)
    except AdmissionDeniedError as exc:
        assert "external interaction" in str(exc)
    else:
        raise AssertionError("external qualification-only interaction was authorized")


def test_qualification_only_cannot_be_relabelled_for_training_export(tmp_path):
    controller, request = _draft_request(tmp_path, purpose=AdmissionPurpose.TRAINING_EXPORT)
    try:
        controller.authorize(request)
    except AdmissionDeniedError as exc:
        assert "ineligible" in str(exc)
    else:
        raise AssertionError("qualification-only training export was authorized")


def test_production_denial_occurs_before_caller_side_effects(tmp_path):
    controller, diagnostic = _draft_request(tmp_path)
    production = diagnostic.model_copy(
        update={
            "purpose": AdmissionPurpose.PAID_EVALUATION,
            "execution_mode": ExecutionMode.PRODUCTION,
            "output_namespace": "lab/runs/denied",
            "external_interaction": True,
        }
    )
    calls = {"provider": 0, "spend": 0, "writes": 0}

    try:
        controller.authorize(production)
    except AdmissionDeniedError:
        pass
    else:
        calls["provider"] += 1
        calls["spend"] += 1
        calls["writes"] += 1

    assert calls == {"provider": 0, "spend": 0, "writes": 0}


def _private_key(label: str) -> Ed25519PrivateKey:
    return Ed25519PrivateKey.from_private_bytes(bytes.fromhex(sha256_bytes(label.encode())))


def _public_key_bytes(private: Ed25519PrivateKey) -> bytes:
    return private.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )


def _trusted_production_setup(
    tmp_path,
    *,
    qualify=True,
    spec_schema="experiment-spec/v1",
    component_identities=None,
):
    """Build authority using the same typed evidence/signature path as production."""
    spec_payload = canonical_json_bytes({"schema_version": spec_schema})
    spec_path = tmp_path / "experiment-spec.json"
    spec_path.parent.mkdir(parents=True, exist_ok=True)
    spec_path.write_bytes(spec_payload)
    spec_ref = ArtifactRef(
        uri="experiment-spec.json",
        sha256=sha256_bytes(spec_payload),
        size_bytes=len(spec_payload),
    )
    registry = QualificationRegistry(tmp_path / "trusted-registry")
    components = component_identities or {
        ComponentKind.BACKEND: ComponentIdentity(
            kind=ComponentKind.BACKEND, name="messages-api", version="sha256:backend"
        ),
        ComponentKind.HARNESS_CONFIG: ComponentIdentity(
            kind=ComponentKind.HARNESS_CONFIG, name="baseline-v1", version="sha256:harness"
        ),
        ComponentKind.MODEL: ComponentIdentity(
            kind=ComponentKind.MODEL, name="claude-sonnet-4-6", version="sha256:model"
        ),
        ComponentKind.SUBMISSION_SCHEMA: ComponentIdentity(
            kind=ComponentKind.SUBMISSION_SCHEMA,
            name="lift.pairwise2_118house",
            version="sha256:schema",
        ),
        ComponentKind.TASK: ComponentIdentity(
            kind=ComponentKind.TASK, name="lift.pairwise2_118house", version="sha256:task"
        ),
        ComponentKind.TOOL_SURFACE: ComponentIdentity(
            kind=ComponentKind.TOOL_SURFACE, name="ours", version="sha256:surface"
        ),
    }
    verifier_ref = registry.stage_bytes(b"independently pinned verifier implementation")
    reviewer_keys = {
        "task_data_approval": _private_key("independent task-data reviewer"),
        "technical_approval": _private_key("independent technical reviewer"),
    }
    verifier_trust = {}
    for component in components.values():
        for dimension in registry.policy_for(component).required_evidence:
            item = VerifierTrust(
                component_kind=component.kind,
                dimension=dimension,
                implementation_sha256=verifier_ref.sha256,
            )
            verifier_trust[
                (item.component_kind.value, item.dimension, item.implementation_sha256)
            ] = item
    reviewer_trust = [
        ReviewerTrust(
            approval_kind=kind,
            reviewer_id=f"reviewer:{kind}",
            public_key_hex=_public_key_bytes(key).hex(),
        )
        for kind, key in reviewer_keys.items()
    ]
    trust_policy = QualificationTrustPolicy(
        verifiers=tuple(
            sorted(
                verifier_trust.values(),
                key=lambda item: (
                    item.component_kind.value,
                    item.dimension,
                    item.implementation_sha256,
                ),
            )
        ),
        reviewers=tuple(
            sorted(
                reviewer_trust,
                key=lambda item: (item.approval_kind, item.reviewer_id, item.public_key_hex),
            )
        ),
    )
    trust_ref = registry.configure_trust(trust_policy)

    records = {}
    events = {}
    publication_order = tuple(
        sorted(
            components.values(),
            key=lambda component: (
                component.kind.value,
                component.name,
                component.version,
            ),
        )
    )
    for component in publication_order:
        policy = registry.policy_for(component)
        policy_ref = registry.policy_ref(component)
        evidence = []
        for dimension in policy.required_evidence:
            inspected = registry.stage_bytes(
                f"independent input:{component.name}:{dimension}".encode()
            )
            result = registry.stage_bytes(f"pass result:{component.name}:{dimension}".encode())
            attestation = EvidenceAttestation(
                component=component,
                policy=policy_ref,
                dimension=dimension,
                result=AttestationResult.PASS,
                verifier="independent-test-verifier",
                verifier_implementation=verifier_ref,
                inspected_artifacts=(inspected,),
                result_artifact=result,
                produced_at=EVIDENCE_AT,
            )
            attestation_ref = registry.stage_bytes(
                canonical_json_bytes(attestation),
                media_type="application/vnd.lab.qualification-evidence-attestation+json",
            )
            evidence.append(
                EvidenceBinding(
                    key=dimension,
                    status=EvidenceStatus.PRESENT,
                    artifact=attestation_ref,
                )
            )
        dependencies = ()
        if component.kind == ComponentKind.TASK:
            backend = components[ComponentKind.BACKEND]
            dependencies = (ComponentRef(component=backend, record=events[backend].record),)
        candidate = QualificationRecord(
            component=component,
            execution_mode=ExecutionMode.PRODUCTION,
            policy=policy_ref,
            trust_policy=trust_ref,
            dependencies=dependencies,
            evidence=tuple(evidence),
            expires_at=EXPIRES_AT,
        )
        candidate_digest = registry.qualification_candidate_digest(candidate)
        instructions = registry.stage_bytes(f"review protocol:{component.name}".encode())
        placeholder_signature = registry.stage_bytes(b"signature placeholder")
        approvals = []
        for approval_kind in policy.required_approvals:
            private = reviewer_keys[approval_kind]
            public = _public_key_bytes(private)
            approval = ReviewerApproval(
                component=component,
                policy=policy_ref,
                approval_kind=approval_kind,
                candidate_digest=candidate_digest,
                reviewer_id=f"reviewer:{approval_kind}",
                reviewer_key_sha256=sha256_bytes(public),
                reviewer_role=approval_kind,
                independent_from=("component-implementation", "task-authoring"),
                disclosed_conflicts=(),
                instructions=instructions,
                reviewed_artifacts=tuple(item.artifact for item in evidence if item.artifact),
                decision=ApprovalDecision.APPROVED,
                approved_at=EVIDENCE_AT,
                expires_at=EXPIRES_AT,
                signature_artifact=placeholder_signature,
            )
            signature = registry.stage_bytes(
                private.sign(registry.reviewer_approval_payload(approval)),
                media_type="application/vnd.lab.ed25519-signature",
            )
            approval_ref = registry.stage_bytes(
                canonical_json_bytes(approval.model_copy(update={"signature_artifact": signature})),
                media_type="application/vnd.lab.qualification-reviewer-approval+json",
            )
            approvals.append(ApprovalBinding(key=approval_kind, artifact=approval_ref))
        record = candidate.model_copy(update={"approvals": tuple(approvals)})
        draft = registry.publish(
            record,
            target_state=QualificationState.DRAFT,
            actor="qualification-board",
            reason="stage independently verified candidate",
            timestamp=DRAFT_AT,
            expected_head=None,
        )
        qualified = (
            registry.publish(
                record,
                target_state=QualificationState.QUALIFIED,
                actor="qualification-board",
                reason="adopt signed qualification closure",
                timestamp=QUALIFIED_AT,
                expected_head=draft.event_hash,
            )
            if qualify
            else draft
        )
        records[component] = record
        events[component] = qualified

    requested_components = tuple(
        sorted(
            (
                ComponentRef(component=component, record=events[component].record)
                for component in components.values()
            ),
            key=lambda item: (
                item.component.kind.value,
                item.component.name,
                item.component.version,
            ),
        )
    )
    trusted_heads = tuple(
        sorted(
            (
                QualificationHeadBinding(
                    component=component,
                    event_hash=event.event_hash,
                    record_sha256=event.record.sha256,
                )
                for component, event in events.items()
            ),
            key=lambda item: (
                item.component.kind.value,
                item.component.name,
                item.component.version,
            ),
        )
    )
    request = AdmissionRequest(
        purpose=AdmissionPurpose.PAID_EVALUATION,
        execution_mode=ExecutionMode.PRODUCTION,
        components=requested_components,
        output_namespace="lab/runs/r6-qualified",
        external_interaction=True,
        experiment_spec_hash=spec_ref.sha256,
        spec_committed=True,
        repository_clean=True,
        input_artifacts=(spec_ref,),
        trusted_heads=trusted_heads,
        trust_policy_sha256=trust_ref.sha256,
        run_id="r6-qualified",
    )
    controller = AdmissionController.for_testing(
        registry,
        clock=lambda: NOW,
        trusted_heads=trusted_heads,
        pinned_trust_policy_sha256=trust_ref.sha256,
        allowed_spec_hashes=(spec_ref.sha256,),
        repository_clean_check=lambda: True,
        workspace_root=tmp_path,
    )
    return controller, request, components, records, events


def test_paid_evaluation_rejects_u7_draft_contract_before_external_work(tmp_path):
    controller, request, *_ = _trusted_production_setup(
        tmp_path, spec_schema="round6-experiment-contract/u7r2"
    )
    calls: list[str] = []

    with pytest.raises(AdmissionDeniedError, match="U8/U9 successor promotion"):
        controller.authorize(request)

    assert calls == []


def _signed_production_setup(tmp_path, monkeypatch, *, qualify=True):
    from lab.qualification import production_authority
    from lab.qualification.production_authority import (
        ProductionAuthorityBundle,
        signing_payload,
    )

    testing, request, components, records, events = _trusted_production_setup(
        tmp_path, qualify=qualify
    )
    repository = tmp_path / "repository"
    repository.mkdir()
    spec = repository / "experiment-spec.json"
    spec.write_bytes(b'{"schema_version":"experiment-spec/v1"}\n')
    (repository / ".gitignore").write_text(
        "lab/runs/*/\nlab/qualification/artifacts/*/\n", encoding="utf-8"
    )
    for args in (
        ("init",),
        ("config", "user.email", "authority@example.invalid"),
        ("config", "user.name", "Authority Test"),
        ("add", "experiment-spec.json", ".gitignore"),
        ("commit", "-m", "commit experiment spec"),
    ):
        subprocess.run(["git", "-C", str(repository), *args], check=True, capture_output=True)
    head = subprocess.run(
        ["git", "-C", str(repository), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    spec_ref = ArtifactRef(
        uri="experiment-spec.json",
        sha256=sha256_bytes(spec.read_bytes()),
        size_bytes=spec.stat().st_size,
    )
    request = request.model_copy(
        update={
            "experiment_spec_hash": spec_ref.sha256,
            "input_artifacts": (spec_ref,),
        }
    )
    authority_dir = tmp_path / "external-authority"
    authority_dir.mkdir()
    request_path = authority_dir / "admission-request-v1.json"
    request_payload = canonical_json_bytes(request)
    request_path.write_bytes(request_payload)
    request_ref = ArtifactRef(
        uri=request_path.name,
        sha256=sha256_bytes(request_payload),
        size_bytes=len(request_payload),
    )
    root_private = _private_key("external production authority root")
    unsigned = ProductionAuthorityBundle(
        registry_root=str(testing.registry.root.resolve()),
        repository_root=str(repository.resolve()),
        repository_head=head,
        trust_policy=testing.registry._trust_policy_ref,
        trusted_heads=request.trusted_heads,
        allowed_experiment_specs=(spec_ref,),
        admission_request=request_ref,
        issued_at=EVIDENCE_AT,
        expires_at=EXPIRES_AT,
        signature_hex="0" * 128,
    )
    bundle = unsigned.model_copy(
        update={"signature_hex": root_private.sign(signing_payload(unsigned)).hex()}
    )
    bundle_path = authority_dir / "bundle.json"
    key_path = authority_dir / "root.pub"
    bundle_path.write_bytes(canonical_json_bytes(bundle))
    key_path.write_text(_public_key_bytes(root_private).hex() + "\n", encoding="ascii")
    monkeypatch.setattr(production_authority, "DEFAULT_BUNDLE_PATH", bundle_path)
    monkeypatch.setattr(production_authority, "DEFAULT_ROOT_KEY_PATH", key_path)
    monkeypatch.setattr(production_authority, "DEFAULT_REQUEST_PATH", request_path)
    monkeypatch.setattr(production_authority, "_utc_now", lambda: NOW)
    controller = AdmissionController.from_signed_authority(
        expected_root_public_key_sha256=sha256_bytes(_public_key_bytes(root_private))
    )
    return controller, request, components, records, events, bundle_path


def _call_paid_provider(controller, decision, calls):
    enforce_admission(controller, decision, purpose=AdmissionPurpose.PAID_EVALUATION)
    calls.append("provider-and-spend")


def test_real_trusted_paid_evaluation_authorizes_and_revalidates_stably(tmp_path, monkeypatch):
    controller, request, _components, _records, _events, _bundle = _signed_production_setup(
        tmp_path, monkeypatch
    )

    decision = controller.authorize(request)
    refreshed = controller.revalidate(decision)
    calls = []
    _call_paid_provider(controller, decision, calls)

    assert decision.diagnostic_only is False
    assert refreshed.authorization_digest == decision.authorization_digest
    assert refreshed.observed_heads == decision.observed_heads
    assert calls == ["provider-and-spend"]


def test_signed_controller_authority_fields_cannot_be_retargeted(tmp_path, monkeypatch):
    controller, request, *_rest = _signed_production_setup(tmp_path, monkeypatch)
    decision = controller.authorize(request)

    with pytest.raises(AttributeError, match="immutable"):
        controller.workspace_root = tmp_path / "attacker-output"
    with pytest.raises(AttributeError, match="immutable"):
        controller.repository_root = tmp_path / "attacker-repository"
    with pytest.raises(AttributeError, match="immutable"):
        controller.clock = lambda: EVIDENCE_AT
    with pytest.raises(AttributeError, match="immutable"):
        controller.expected_root_public_key_sha256 = "f" * 64

    assert (
        enforce_admission(
            controller, decision, purpose=AdmissionPurpose.PAID_EVALUATION
        ).authorization_digest
        == decision.authorization_digest
    )


def test_runtime_identity_must_match_signed_component_names(tmp_path, monkeypatch):
    controller, request, *_rest = _signed_production_setup(tmp_path, monkeypatch)
    decision = controller.authorize(request)
    authorized = {
        kind: {binding.component.name}
        for kind in (
            ComponentKind.TASK,
            ComponentKind.BACKEND,
            ComponentKind.SUBMISSION_SCHEMA,
            ComponentKind.TOOL_SURFACE,
            ComponentKind.HARNESS_CONFIG,
            ComponentKind.MODEL,
        )
        for binding in request.components
        if binding.component.kind == kind
    }
    enforce_runtime_components(
        controller,
        decision,
        purpose=AdmissionPurpose.PAID_EVALUATION,
        actual=authorized,
    )
    with pytest.raises(AdmissionDeniedError, match="runtime task identities"):
        enforce_runtime_components(
            controller,
            decision,
            purpose=AdmissionPurpose.PAID_EVALUATION,
            actual={**authorized, ComponentKind.TASK: {"lift.some-other-task"}},
        )


def test_runtime_subset_requires_prior_complete_launch_validation(tmp_path, monkeypatch):
    from lab.qualification.admission import enforce_runtime_component_subset

    controller, request, *_rest = _signed_production_setup(tmp_path, monkeypatch)
    decision = controller.authorize(request)
    with pytest.raises(AdmissionDeniedError, match="prior complete launch"):
        enforce_runtime_component_subset(
            controller,
            decision,
            purpose=AdmissionPurpose.PAID_EVALUATION,
            actual={ComponentKind.TASK: {request.components[0].component.name}},
        )


def test_production_admission_requires_a_bound_run_id(tmp_path):
    controller, request, _components, _records, _events = _trusted_production_setup(tmp_path)

    with pytest.raises(AdmissionDeniedError, match="nonempty run_id"):
        controller.authorize(request.model_copy(update={"run_id": None}))


def test_production_admission_exclusively_reserves_signed_output_namespace(tmp_path):
    controller, request, *_rest = _trusted_production_setup(tmp_path)
    decision = controller.authorize(request)
    namespace = controller.workspace_root / request.output_namespace

    assert namespace.is_dir()
    assert controller.revalidate(decision).authorization_digest == decision.authorization_digest
    with pytest.raises(AdmissionDeniedError, match="already exists|reservation"):
        controller.authorize(request)

    second = AdmissionController.for_testing(
        controller.registry,
        clock=lambda: NOW,
        trusted_heads=controller.trusted_heads,
        pinned_trust_policy_sha256=controller.pinned_trust_policy_sha256,
        allowed_spec_hashes=controller.allowed_spec_hashes,
        repository_clean_check=lambda: True,
        workspace_root=controller.workspace_root,
    )
    with pytest.raises(AdmissionDeniedError, match="already exists|reservation"):
        second.authorize(request)


def test_signed_controller_rejects_a_caller_substituted_root_identity(tmp_path, monkeypatch):
    controller, _request, *_rest = _signed_production_setup(tmp_path, monkeypatch)

    with pytest.raises(RuntimeError, match="externally supplied expected digest"):
        AdmissionController.from_signed_authority(expected_root_public_key_sha256="f" * 64)

    assert controller.expected_root_public_key_sha256 != "f" * 64


def test_production_admission_rejects_preexisting_output_namespace(tmp_path):
    controller, request, *_rest = _trusted_production_setup(tmp_path)
    namespace = controller.workspace_root / request.output_namespace
    namespace.mkdir(parents=True)

    with pytest.raises(AdmissionDeniedError, match="already exists|reservation"):
        controller.authorize(request)


def test_dependency_suspension_after_authorization_denies_before_provider_or_spend(
    tmp_path, monkeypatch
):
    controller, request, components, records, events, _bundle = _signed_production_setup(
        tmp_path, monkeypatch
    )
    decision = controller.authorize(request)
    backend = components[ComponentKind.BACKEND]
    controller.registry.publish(
        records[backend],
        target_state=QualificationState.SUSPENDED,
        actor="incident-response",
        reason="provider authenticity evidence invalidated",
        timestamp=SUSPENDED_AT,
        expected_head=events[backend].event_hash,
    )
    calls = []

    with pytest.raises(
        AdmissionDeniedError,
        match="failed qualification|not qualified|trusted head moved",
    ):
        _call_paid_provider(controller, decision, calls)

    assert calls == []


@pytest.mark.parametrize("stale_part", ["head", "record"])
def test_stale_trusted_head_or_record_denies_paid_admission(tmp_path, stale_part):
    controller, request, components, _records, events = _trusted_production_setup(tmp_path)
    task = components[ComponentKind.TASK]
    if stale_part == "head":
        trusted = tuple(
            item.model_copy(update={"event_hash": "0" * 64}) if item.component == task else item
            for item in request.trusted_heads
        )
        stale_request = request.model_copy(update={"trusted_heads": trusted})
    else:
        stale_ref = ArtifactRef(
            uri="cas://sha256/" + "0" * 64,
            sha256="0" * 64,
            size_bytes=0,
        )
        components_with_stale_record = tuple(
            ComponentRef(component=item.component, record=stale_ref)
            if item.component == task
            else item
            for item in request.components
        )
        stale_request = request.model_copy(update={"components": components_with_stale_record})

    with pytest.raises(
        AdmissionDeniedError,
        match="failed qualification|request trusted heads differ from controller authority",
    ):
        controller.authorize(stale_request)

    assert events[task].target_state == QualificationState.QUALIFIED


@pytest.mark.parametrize(
    "updates",
    [
        {"experiment_spec_hash": None},
        {"spec_committed": False},
        {"repository_clean": False},
    ],
)
def test_absent_uncommitted_or_dirty_spec_denies_before_provider_or_spend(tmp_path, updates):
    controller, request, _components, _records, _events = _trusted_production_setup(tmp_path)
    calls = []

    with pytest.raises(AdmissionDeniedError, match="committed clean experiment spec"):
        decision = controller.authorize(request.model_copy(update=updates))
        _call_paid_provider(controller, decision, calls)

    assert calls == []


def test_output_namespaces_are_isolated_in_both_directions(tmp_path):
    controller, production, _components, _records, _events = _trusted_production_setup(tmp_path)
    with pytest.raises(AdmissionDeniedError, match="diagnostic artifact namespace"):
        controller.authorize(
            production.model_copy(
                update={
                    "output_namespace": "lab/qualification/artifacts/relabelled-production",
                    "run_id": "relabelled-production",
                }
            )
        )

    diagnostic_controller, diagnostic = _draft_request(tmp_path / "diagnostic")
    with pytest.raises(AdmissionDeniedError, match="must stay under"):
        diagnostic_controller.authorize(
            diagnostic.model_copy(
                update={
                    "output_namespace": "lab/runs/relabelled-diagnostic",
                    "run_id": "relabelled-diagnostic",
                }
            )
        )


def test_authorized_qualification_only_decision_cannot_be_relabelled_for_export(tmp_path):
    controller, request = _draft_request(tmp_path)
    diagnostic = controller.authorize(request)
    relabelled_request = diagnostic.request.model_copy(
        update={"purpose": AdmissionPurpose.TRAINING_EXPORT}
    )
    relabelled = diagnostic.model_copy(update={"request": relabelled_request})
    calls = []

    with pytest.raises(AdmissionDeniedError, match="ineligible"):
        enforce_admission(
            controller,
            relabelled,
            purpose=AdmissionPurpose.TRAINING_EXPORT,
        )
        calls.append("export")

    assert calls == []


def test_signed_authority_rejects_forgery_expiry_and_worktree_drift(tmp_path, monkeypatch):
    controller, request, _components, _records, _events, bundle_path = _signed_production_setup(
        tmp_path, monkeypatch
    )
    decision = controller.authorize(request)

    repository = controller.repository_root
    (repository / "untracked.txt").write_text("dirty", encoding="utf-8")
    with pytest.raises(AdmissionDeniedError, match="committed clean|authority"):
        controller.revalidate(decision)
    (repository / "untracked.txt").unlink()

    original = bundle_path.read_bytes()
    bundle_path.write_bytes(original.replace(b"experiment-spec", b"experiment_spac", 1))
    with pytest.raises(RuntimeError, match="signature|verification"):
        AdmissionController.from_signed_authority(
            expected_root_public_key_sha256=controller.expected_root_public_key_sha256
        )
    bundle_path.write_bytes(original)
    from lab.qualification import production_authority

    monkeypatch.setattr(production_authority, "_utc_now", lambda: "2099-01-01T00:00:00Z")
    with pytest.raises(RuntimeError, match="not currently valid"):
        AdmissionController.from_signed_authority(
            expected_root_public_key_sha256=controller.expected_root_public_key_sha256
        )


def test_direct_or_testing_controller_cannot_mint_enforceable_production_authority(tmp_path):
    registry = QualificationRegistry(tmp_path / "registry")
    with pytest.raises(RuntimeError, match="direct.*disabled"):
        AdmissionController(registry)

    controller, request, _components, _records, _events = _trusted_production_setup(tmp_path)
    decision = controller.authorize(request)
    with pytest.raises(AdmissionDeniedError, match="factory-verified"):
        enforce_admission(controller, decision, purpose=AdmissionPurpose.PAID_EVALUATION)


def test_exact_local_artifacts_preserve_same_bytes_at_distinct_uris_and_multiplicity(tmp_path):
    registry = QualificationRegistry(tmp_path / "registry")
    controller = AdmissionController.for_testing(registry, workspace_root=tmp_path)
    first = tmp_path / "first.json"
    second = tmp_path / "second.json"
    first.write_bytes(b"same bytes")
    second.write_bytes(b"same bytes")
    refs = tuple(
        sorted(
            (
                ArtifactRef(
                    uri=path.name,
                    sha256=sha256_bytes(path.read_bytes()),
                    size_bytes=path.stat().st_size,
                )
                for path in (first, second)
            ),
            key=lambda item: (item.uri, item.sha256, item.size_bytes, item.media_type),
        )
    )
    decision = type("Decision", (), {"request": type("Request", (), {"input_artifacts": refs})()})()

    verify_input_artifacts(controller, decision, [first, second])
    with pytest.raises(AdmissionDeniedError, match="multiplicity"):
        verify_input_artifacts(controller, decision, [first, first])
    with pytest.raises(AdmissionDeniedError, match="multiplicity"):
        verify_input_artifacts(controller, decision, [first])


def test_signed_draft_checkpoint_allows_diagnostic_but_not_production(tmp_path, monkeypatch):
    controller, production, components, _records, _events, _bundle = _signed_production_setup(
        tmp_path, monkeypatch, qualify=False
    )
    task = components[ComponentKind.TASK]
    task_ref = next(item for item in production.components if item.component == task)
    diagnostic = production.model_copy(
        update={
            "purpose": AdmissionPurpose.QUALIFICATION_EVIDENCE,
            "execution_mode": ExecutionMode.QUALIFICATION_ONLY,
            "components": (task_ref,),
            "output_namespace": "lab/qualification/artifacts/draft-check",
            "external_interaction": False,
            "run_id": "draft-check",
        }
    )

    assert controller.authorize(diagnostic).diagnostic_only is True
    with pytest.raises(AdmissionDeniedError, match="failed qualification|not qualified"):
        controller.authorize(production)


def test_signed_revalidation_rejects_expiry_and_git_head_after_authorization(tmp_path, monkeypatch):
    from lab.qualification import production_authority

    controller, request, *_rest = _signed_production_setup(tmp_path / "expiry", monkeypatch)
    decision = controller.authorize(request)
    monkeypatch.setattr(production_authority, "_utc_now", lambda: EXPIRES_AT)
    with pytest.raises(AdmissionDeniedError, match="not currently valid|revalidation"):
        controller.revalidate(decision)

    controller, request, *_rest = _signed_production_setup(tmp_path / "head", monkeypatch)
    decision = controller.authorize(request)
    moved = controller.repository_root / "committed-after-authorization.txt"
    moved.write_text("new head", encoding="utf-8")
    subprocess.run(
        ["git", "-C", str(controller.repository_root), "add", moved.name],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-C", str(controller.repository_root), "commit", "-m", "move head"],
        check=True,
        capture_output=True,
    )
    with pytest.raises(AdmissionDeniedError, match="HEAD moved|revalidation"):
        controller.revalidate(decision)


def test_ignored_admitted_output_preserves_cleanliness_but_outside_write_fails(
    tmp_path, monkeypatch
):
    controller, request, *_rest = _signed_production_setup(tmp_path, monkeypatch)
    decision = controller.authorize(request)
    admitted = controller.repository_root / "lab" / "runs" / request.run_id
    assert admitted.is_dir()
    (admitted / "row.jsonl").write_text("{}\n", encoding="utf-8")

    assert controller.revalidate(decision).authorization_digest == decision.authorization_digest
    (controller.repository_root / "outside-authority.txt").write_text("dirty", encoding="utf-8")
    with pytest.raises(AdmissionDeniedError, match="clean worktree|revalidation"):
        controller.revalidate(decision)


def test_signed_bundle_rollover_changes_provenance_and_invalidates_old_decision(
    tmp_path, monkeypatch
):
    from lab.qualification.production_authority import ProductionAuthorityBundle, signing_payload

    controller, request, _components, _records, _events, bundle_path = _signed_production_setup(
        tmp_path, monkeypatch
    )
    old_decision = controller.authorize(request)
    old_bundle = ProductionAuthorityBundle.model_validate_json(bundle_path.read_bytes())
    rolled = old_bundle.model_copy(update={"expires_at": "2098-01-01T00:00:00Z"})
    root_private = _private_key("external production authority root")
    rolled = rolled.model_copy(
        update={"signature_hex": root_private.sign(signing_payload(rolled)).hex()}
    )
    bundle_path.write_bytes(canonical_json_bytes(rolled))

    replacement = AdmissionController.from_signed_authority(
        expected_root_public_key_sha256=controller.expected_root_public_key_sha256
    )
    with pytest.raises(AdmissionDeniedError, match="already exists|reservation"):
        replacement.authorize(request)
    with pytest.raises(AdmissionDeniedError, match="authority moved|revalidation"):
        controller.revalidate(old_decision)


def test_admission_request_rejects_duplicate_input_uri_even_if_metadata_differs(tmp_path):
    _controller, base = _draft_request(tmp_path)
    duplicate_uri = tuple(
        sorted(
            (
                ArtifactRef(uri="same.json", sha256="a" * 64, size_bytes=1),
                ArtifactRef(
                    uri="same.json",
                    sha256="a" * 64,
                    size_bytes=2,
                    media_type="application/octet-stream",
                ),
            ),
            key=lambda item: (item.uri, item.sha256, item.size_bytes, item.media_type),
        )
    )
    with pytest.raises(ValueError, match="URIs must be unique"):
        AdmissionRequest(
            purpose=base.purpose,
            execution_mode=base.execution_mode,
            components=base.components,
            output_namespace=base.output_namespace,
            input_artifacts=duplicate_uri,
            run_id=base.run_id,
        )
