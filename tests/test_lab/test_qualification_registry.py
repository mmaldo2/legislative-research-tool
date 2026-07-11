"""Proof-first state, integrity, and recovery tests for QualificationRegistry."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from lab.qualification.canonical import (
    canonical_json_bytes,
    sha256_bytes,
    validate_canonical_bytes,
)
from lab.qualification.models import (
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
    QualificationEvent,
    QualificationRecord,
    QualificationState,
    QualificationTrustPolicy,
    ReviewerApproval,
    ReviewerTrust,
    VerifierTrust,
)
from lab.qualification.registry import (
    InvalidTransitionError,
    QualificationRegistry,
    RegistryCorruptionError,
    RegistryLockedError,
    StaleHeadError,
)

TS0 = "2026-07-10T12:00:00Z"
TS1 = "2026-07-10T12:01:00Z"
TS2 = "2026-07-10T12:02:00Z"
TS3 = "2026-07-10T12:03:00Z"


def _reviewer_key(approval_kind: str) -> tuple[Ed25519PrivateKey, bytes]:
    private = Ed25519PrivateKey.from_private_bytes(
        bytes.fromhex(sha256_bytes(f"test-key:{approval_kind}".encode()))
    )
    public = private.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return private, public


def _component() -> ComponentIdentity:
    return ComponentIdentity(
        kind=ComponentKind.TASK,
        name="lift.pairwise2_118house",
        version="v1",
    )


def _evidence(*, status: EvidenceStatus = EvidenceStatus.PRESENT) -> EvidenceBinding:
    artifact = None
    if status == EvidenceStatus.PRESENT:
        artifact = ArtifactRef(
            uri="cas://sha256/" + "c" * 64,
            sha256="c" * 64,
        )
    return EvidenceBinding(key="task_contract", status=status, artifact=artifact)


def _record(*, status: EvidenceStatus = EvidenceStatus.PRESENT) -> QualificationRecord:
    return QualificationRecord(
        component=_component(),
        execution_mode=ExecutionMode.QUALIFICATION_ONLY,
        evidence=(_evidence(status=status),),
    )


def _publish(
    registry: QualificationRegistry,
    record: QualificationRecord,
    state: QualificationState,
    *,
    expected_head: str | None,
    timestamp: str,
    reason: str,
) -> QualificationEvent:
    return registry.publish(
        record,
        target_state=state,
        actor="test-reviewer",
        reason=reason,
        timestamp=timestamp,
        expected_head=expected_head,
    )


def _draft(registry: QualificationRegistry) -> QualificationEvent:
    return _publish(
        registry,
        _complete_record(registry),
        QualificationState.DRAFT,
        expected_head=None,
        timestamp=TS0,
        reason="register exact task version",
    )


def _event_log(root: Path) -> Path:
    logs = sorted(root.rglob("*.jsonl"))
    assert len(logs) == 1, f"expected one public registry event log, found {logs}"
    return logs[0]


def _index_files(root: Path) -> list[Path]:
    return sorted(path for path in root.rglob("*.json") if "index" in path.name.lower())


def _head_files(root: Path) -> list[Path]:
    return sorted(
        path
        for path in root.rglob("*")
        if path.is_file() and "head" in path.name.lower() and "index" not in path.name.lower()
    )


def _fake_ref(token: str = "f") -> ArtifactRef:
    return ArtifactRef(
        uri=f"cas://sha256/{token * 64}",
        sha256=token * 64,
        size_bytes=1,
    )


def _complete_record(
    registry: QualificationRegistry,
    *,
    component: ComponentIdentity | None = None,
    mode: ExecutionMode = ExecutionMode.PRODUCTION,
    evidence_ref: ArtifactRef | None = None,
    approval_ref: ArtifactRef | None = None,
    dependencies: tuple[ComponentRef, ...] = (),
    expires_at: str = "2099-01-01T00:00:00Z",
    supersedes_record: ComponentRef | None = None,
) -> QualificationRecord:
    from lab.qualification.models import ApprovalBinding

    component = component or _component()
    policy = registry.policy_for(component)
    policy_ref = registry.policy_ref(component)
    verifier_ref = registry.stage_bytes(b"test verifier implementation")
    trust_policy = QualificationTrustPolicy(
        verifiers=tuple(
            VerifierTrust(
                component_kind=component.kind,
                dimension=key,
                implementation_sha256=verifier_ref.sha256,
            )
            for key in policy.required_evidence
        ),
        reviewers=tuple(
            ReviewerTrust(
                approval_kind=key,
                reviewer_id=f"reviewer-{key}",
                public_key_hex=_reviewer_key(key)[1].hex(),
            )
            for key in policy.required_approvals
        ),
    )
    trust_ref = registry.configure_trust(trust_policy)
    evidence = []
    for index, key in enumerate(policy.required_evidence):
        if index == 0 and evidence_ref is not None:
            ref = evidence_ref
        else:
            result_ref = registry.stage_bytes(f"{key} result".encode())
            inspected_ref = registry.stage_bytes(f"{key} inspected input".encode())
            attestation = EvidenceAttestation(
                component=component,
                policy=policy_ref,
                dimension=key,
                result=AttestationResult.PASS,
                verifier="test-verifier",
                verifier_implementation=verifier_ref,
                inspected_artifacts=(inspected_ref,),
                result_artifact=result_ref,
                produced_at=TS0,
            )
            ref = registry.stage_bytes(
                canonical_json_bytes(attestation),
                media_type="application/vnd.lab.qualification-evidence-attestation+json",
            )
        evidence.append(EvidenceBinding(key=key, status=EvidenceStatus.PRESENT, artifact=ref))
    candidate = QualificationRecord(
        component=component,
        execution_mode=mode,
        policy=policy_ref,
        trust_policy=trust_ref,
        dependencies=dependencies,
        evidence=tuple(evidence),
        supersedes_record=supersedes_record,
        expires_at=expires_at,
    )
    candidate_digest = registry.qualification_candidate_digest(candidate)
    instructions_ref = registry.stage_bytes(b"independent review instructions")
    placeholder_signature_ref = registry.stage_bytes(b"placeholder signature")
    approvals = []
    for index, key in enumerate(policy.required_approvals):
        if index == 0 and approval_ref is not None:
            ref = approval_ref
        else:
            reviewer_private, reviewer_public = _reviewer_key(key)
            approval = ReviewerApproval(
                component=component,
                policy=policy_ref,
                approval_kind=key,
                candidate_digest=candidate_digest,
                reviewer_id=f"reviewer-{key}",
                reviewer_key_sha256=sha256_bytes(reviewer_public),
                reviewer_role=key,
                independent_from=("implementation", "task-authoring"),
                disclosed_conflicts=(),
                instructions=instructions_ref,
                reviewed_artifacts=tuple(item.artifact for item in evidence if item.artifact),
                decision=ApprovalDecision.APPROVED,
                approved_at=TS0,
                expires_at="2099-01-01T00:00:00Z",
                signature_artifact=placeholder_signature_ref,
            )
            signature_ref = registry.stage_bytes(
                reviewer_private.sign(registry.reviewer_approval_payload(approval)),
                media_type="application/vnd.lab.ed25519-signature",
            )
            approval = approval.model_copy(update={"signature_artifact": signature_ref})
            ref = registry.stage_bytes(
                canonical_json_bytes(approval),
                media_type="application/vnd.lab.qualification-reviewer-approval+json",
            )
        approvals.append(ApprovalBinding(key=key, artifact=ref))
    return candidate.model_copy(update={"approvals": tuple(approvals)})


def _publish_complete_draft(registry: QualificationRegistry) -> QualificationEvent:
    return _publish(
        registry,
        _complete_record(registry),
        QualificationState.DRAFT,
        expected_head=None,
        timestamp=TS0,
        reason="register complete candidate closure",
    )


def test_first_publication_is_a_draft_genesis_event(tmp_path):
    registry = QualificationRegistry(tmp_path)
    event = _draft(registry)

    assert isinstance(event, QualificationEvent)
    assert event.target_state == QualificationState.DRAFT
    assert event.previous_event_hash is None
    assert registry.current(_component()) == event
    registry.verify(_component())


def test_legal_state_transitions_are_append_only(tmp_path):
    registry = QualificationRegistry(tmp_path)
    draft = _draft(registry)
    qualified = _publish(
        registry,
        _complete_record(registry),
        QualificationState.QUALIFIED,
        expected_head=draft.event_hash,
        timestamp=TS1,
        reason="all qualification evidence passed",
    )
    suspended = _publish(
        registry,
        _complete_record(registry),
        QualificationState.SUSPENDED,
        expected_head=qualified.event_hash,
        timestamp=TS2,
        reason="dependency moved",
    )
    with pytest.raises(InvalidTransitionError):
        _publish(
            registry,
            _complete_record(registry),
            QualificationState.QUALIFIED,
            expected_head=suspended.event_hash,
            timestamp=TS3,
            reason="a suspended exact version cannot be revived",
        )

    assert registry.current(_component()) == suspended
    registry.verify(_component())


def test_retired_is_terminal(tmp_path):
    registry = QualificationRegistry(tmp_path)
    draft = _draft(registry)
    retired = _publish(
        registry,
        registry.load_record(draft.record),
        QualificationState.RETIRED,
        expected_head=draft.event_hash,
        timestamp=TS1,
        reason="version permanently retired",
    )

    with pytest.raises(InvalidTransitionError):
        _publish(
            registry,
            _record(),
            QualificationState.DRAFT,
            expected_head=retired.event_hash,
            timestamp=TS2,
            reason="retired versions cannot return",
        )


def test_missing_evidence_cannot_be_promoted_to_qualified(tmp_path):
    registry = QualificationRegistry(tmp_path)
    draft = _draft(registry)
    complete = _complete_record(registry)
    evidence = tuple(
        EvidenceBinding(key=item.key, status=EvidenceStatus.MISSING)
        if item.key == "task_contract"
        else item
        for item in complete.evidence
    )
    incomplete = complete.model_copy(update={"evidence": evidence})

    with pytest.raises(InvalidTransitionError, match="(?i)evidence|missing"):
        _publish(
            registry,
            incomplete,
            QualificationState.QUALIFIED,
            expected_head=draft.event_hash,
            timestamp=TS1,
            reason="must not qualify",
        )
    assert registry.current(_component()) == draft


def test_two_registry_writers_enforce_expected_head_cas(tmp_path):
    first = QualificationRegistry(tmp_path)
    draft = _draft(first)
    second = QualificationRegistry(tmp_path)

    qualified = _publish(
        first,
        _complete_record(first),
        QualificationState.QUALIFIED,
        expected_head=draft.event_hash,
        timestamp=TS1,
        reason="writer one wins",
    )
    with pytest.raises(StaleHeadError):
        _publish(
            second,
            _record(),
            QualificationState.SUSPENDED,
            expected_head=draft.event_hash,
            timestamp=TS2,
            reason="writer two used a stale head",
        )
    assert QualificationRegistry(tmp_path).current(_component()) == qualified


def test_identical_publish_retry_is_idempotent_even_with_original_expected_head(tmp_path):
    registry = QualificationRegistry(tmp_path)
    draft = _draft(registry)
    kwargs = {
        "expected_head": draft.event_hash,
        "timestamp": TS1,
        "reason": "all qualification evidence passed",
    }
    record = _complete_record(registry)
    first = _publish(registry, record, QualificationState.QUALIFIED, **kwargs)
    retry = _publish(registry, record, QualificationState.QUALIFIED, **kwargs)

    assert retry == first
    assert len(_event_log(tmp_path).read_text(encoding="utf-8").splitlines()) == 2


@pytest.mark.parametrize("damage", ["tamper", "reorder", "truncate"])
def test_hash_chain_detects_tamper_reorder_and_truncation(tmp_path, damage):
    registry = QualificationRegistry(tmp_path)
    draft = _draft(registry)
    _publish(
        registry,
        _complete_record(registry),
        QualificationState.QUALIFIED,
        expected_head=draft.event_hash,
        timestamp=TS1,
        reason="all qualification evidence passed",
    )
    log = _event_log(tmp_path)
    lines = log.read_text(encoding="utf-8").splitlines(keepends=True)

    if damage == "tamper":
        lines[0] = lines[0].replace("register exact task version", "altered history")
    elif damage == "reorder":
        lines = [lines[1], lines[0]]
    else:
        lines[-1] = lines[-1][:-8]
    log.write_text("".join(lines), encoding="utf-8")

    with pytest.raises(RegistryCorruptionError):
        QualificationRegistry(tmp_path).verify(_component())


def test_rebuild_index_recovers_a_missing_or_stale_derived_index(tmp_path):
    registry = QualificationRegistry(tmp_path)
    draft = _draft(registry)
    qualified = _publish(
        registry,
        _complete_record(registry),
        QualificationState.QUALIFIED,
        expected_head=draft.event_hash,
        timestamp=TS1,
        reason="all qualification evidence passed",
    )
    indexes = _index_files(tmp_path)
    assert indexes, "registry must expose a rebuildable derived index artifact"
    for index in indexes:
        index.write_text("{}\n", encoding="utf-8")

    QualificationRegistry(tmp_path).rebuild_index()
    reopened = QualificationRegistry(tmp_path)
    assert reopened.current(_component()) == qualified
    reopened.verify(_component())


@pytest.mark.parametrize("dangling", ["evidence", "approval", "dependency"])
def test_qualified_rejects_every_dangling_closure_reference(tmp_path, dangling):
    registry = QualificationRegistry(tmp_path)
    kwargs = {}
    if dangling == "evidence":
        kwargs["evidence_ref"] = _fake_ref("d")
    elif dangling == "approval":
        kwargs["approval_ref"] = _fake_ref("e")
    else:
        dependency = ComponentIdentity(
            kind=ComponentKind.SOURCE,
            name="pairwise2-source",
            version="v1",
        )
        kwargs["dependencies"] = (
            ComponentRef(component=dependency, record=_fake_ref("f")),
        )
    record = _complete_record(registry, **kwargs)
    draft = _publish(
        registry,
        record,
        QualificationState.DRAFT,
        expected_head=None,
        timestamp=TS0,
        reason="draft may retain incomplete candidate evidence",
    )

    with pytest.raises(
        (InvalidTransitionError, RegistryCorruptionError),
        match="(?i)closure|object|evidence|approval|depend",
    ):
        _publish(
            registry,
            record,
            QualificationState.QUALIFIED,
            expected_head=draft.event_hash,
            timestamp=TS1,
            reason="dangling closure must not qualify",
        )


@pytest.mark.parametrize("case", ["missing-required", "arbitrary-substitute"])
def test_qualified_requires_exact_policy_dimensions(tmp_path, case):
    registry = QualificationRegistry(tmp_path)
    record = _complete_record(registry)
    evidence = list(record.evidence)
    if case == "arbitrary-substitute":
        evidence.append(EvidenceBinding(
            key="looks_complete_but_is_not_required",
            status=EvidenceStatus.PRESENT,
            artifact=registry.stage_bytes(b"arbitrary substitute"),
        ))
        evidence.sort(key=lambda item: item.key)
    else:
        evidence.pop()
    record = record.model_copy(update={"evidence": tuple(evidence)})
    draft = _publish(
        registry,
        record,
        QualificationState.DRAFT,
        expected_head=None,
        timestamp=TS0,
        reason="incomplete candidate",
    )

    with pytest.raises(InvalidTransitionError, match="(?i)evidence|required|policy"):
        _publish(
            registry,
            record,
            QualificationState.QUALIFIED,
            expected_head=draft.event_hash,
            timestamp=TS1,
            reason="policy dimensions are not satisfied",
        )


def test_qualification_only_record_cannot_become_qualified(tmp_path):
    registry = QualificationRegistry(tmp_path)
    record = _complete_record(registry, mode=ExecutionMode.QUALIFICATION_ONLY)
    draft = _publish(
        registry,
        record,
        QualificationState.DRAFT,
        expected_head=None,
        timestamp=TS0,
        reason="diagnostic candidate",
    )

    with pytest.raises(InvalidTransitionError, match="(?i)qualification.only|production"):
        _publish(
            registry,
            record,
            QualificationState.QUALIFIED,
            expected_head=draft.event_hash,
            timestamp=TS1,
            reason="diagnostic outputs are permanently non-promotable",
        )


def test_real_complete_policy_evidence_and_approval_closure_can_qualify(tmp_path):
    registry = QualificationRegistry(tmp_path)
    record = _complete_record(registry)
    draft = _publish(
        registry,
        record,
        QualificationState.DRAFT,
        expected_head=None,
        timestamp=TS0,
        reason="complete candidate",
    )

    qualified = _publish(
        registry,
        record,
        QualificationState.QUALIFIED,
        expected_head=draft.event_hash,
        timestamp=TS1,
        reason="verified complete closure",
    )

    assert qualified.target_state == QualificationState.QUALIFIED
    assert registry.policy_ref(_component()) == record.policy
    registry.verify(_component())


def test_complete_final_journal_line_deletion_is_detected_by_anchored_head(tmp_path):
    registry = QualificationRegistry(tmp_path)
    draft = _publish_complete_draft(registry)
    qualified = _publish(
        registry,
        _complete_record(registry),
        QualificationState.QUALIFIED,
        expected_head=draft.event_hash,
        timestamp=TS1,
        reason="qualified before suffix deletion",
    )
    log = _event_log(tmp_path)
    lines = log.read_bytes().splitlines(keepends=True)
    assert len(lines) == 2
    log.write_bytes(lines[0])

    with pytest.raises(RegistryCorruptionError, match="(?i)head|suffix|sequence|journal"):
        QualificationRegistry(tmp_path).current(_component())
    assert qualified.event_hash not in log.read_text(encoding="utf-8")


def test_head_and_journal_disagreement_is_detected(tmp_path):
    registry = QualificationRegistry(tmp_path)
    event = _publish_complete_draft(registry)
    heads = _head_files(tmp_path)
    assert len(heads) == 1, "registry authority needs one externally anchored component head"
    head = heads[0]
    raw = head.read_text(encoding="utf-8")
    assert event.event_hash in raw
    head.write_text(raw.replace(event.event_hash, "0" * 64), encoding="utf-8")

    with pytest.raises(RegistryCorruptionError, match="(?i)head|journal|event"):
        QualificationRegistry(tmp_path).verify(_component())


def test_same_record_and_state_with_different_audit_intent_obeys_stale_head_cas(tmp_path):
    registry = QualificationRegistry(tmp_path)
    record = _complete_record(registry)
    draft = _publish(
        registry,
        record,
        QualificationState.DRAFT,
        expected_head=None,
        timestamp=TS0,
        reason="complete candidate",
    )
    _publish(
        registry,
        record,
        QualificationState.QUALIFIED,
        expected_head=draft.event_hash,
        timestamp=TS1,
        reason="first audit intent",
    )

    with pytest.raises(StaleHeadError):
        _publish(
            registry,
            record,
            QualificationState.QUALIFIED,
            expected_head=draft.event_hash,
            timestamp=TS2,
            reason="different audit intent must not be swallowed as a retry",
        )


def test_cross_component_index_failure_does_not_undo_publication_and_retry_repairs(
    tmp_path, monkeypatch
):
    registry = QualificationRegistry(tmp_path)
    record = _complete_record(registry)
    real_rebuild = registry.rebuild_index
    attempts = 0

    def fail_once():
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RegistryCorruptionError("injected unrelated index scan failure")
        return real_rebuild()

    monkeypatch.setattr(registry, "rebuild_index", fail_once)
    event = _publish(
        registry,
        record,
        QualificationState.DRAFT,
        expected_head=None,
        timestamp=TS0,
        reason="authoritative publication must survive derived-index failure",
    )
    assert registry.current(_component()) == event

    retry = _publish(
        registry,
        record,
        QualificationState.DRAFT,
        expected_head=None,
        timestamp=TS0,
        reason="authoritative publication must survive derived-index failure",
    )
    assert retry == event
    assert attempts == 2
    assert _index_files(tmp_path)


def test_event_append_before_head_publication_supports_explicit_idempotent_recovery(
    tmp_path, monkeypatch
):
    import lab.qualification.registry as registry_module

    registry = QualificationRegistry(tmp_path)
    record = _complete_record(registry)
    real_atomic_write = registry_module.atomic_write
    failed = False

    def fail_first_head(path, payload):
        nonlocal failed
        if "head" in path.name.lower() and not failed:
            failed = True
            raise OSError("injected head publication failure")
        return real_atomic_write(path, payload)

    monkeypatch.setattr(registry_module, "atomic_write", fail_first_head)
    with pytest.raises(OSError, match="head publication failure"):
        _publish(
            registry,
            record,
            QualificationState.DRAFT,
            expected_head=None,
            timestamp=TS0,
            reason="recoverable publication",
        )
    assert failed, "test must fail after event append but before head publication"

    lock = registry._lock_path(_component())
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text("recovery-token\n999999\n", encoding="utf-8")
    with pytest.raises(RegistryLockedError):
        registry.recover(_component(), expected_lock_token="wrong-token")

    recovered = registry.recover(_component(), expected_lock_token="recovery-token")
    assert recovered == registry.current(_component())
    assert registry.recover(_component()) == recovered


def test_qualified_to_draft_is_not_a_legal_backward_transition(tmp_path):
    registry = QualificationRegistry(tmp_path)
    record = _complete_record(registry)
    draft = _publish(
        registry,
        record,
        QualificationState.DRAFT,
        expected_head=None,
        timestamp=TS0,
        reason="candidate",
    )
    qualified = _publish(
        registry,
        record,
        QualificationState.QUALIFIED,
        expected_head=draft.event_hash,
        timestamp=TS1,
        reason="qualified",
    )

    with pytest.raises(InvalidTransitionError):
        _publish(
            registry,
            record,
            QualificationState.DRAFT,
            expected_head=qualified.event_hash,
            timestamp=TS2,
            reason="use suspension or supersession, never roll authority backward",
        )


def test_arbitrary_evidence_bytes_cannot_satisfy_a_required_attestation(tmp_path):
    registry = QualificationRegistry(tmp_path)
    draft = _draft(registry)
    arbitrary = registry.stage_bytes(b"trust me, the canaries passed")
    record = _complete_record(registry, evidence_ref=arbitrary)

    with pytest.raises(InvalidTransitionError, match="typed attestation"):
        _publish(
            registry,
            record,
            QualificationState.QUALIFIED,
            expected_head=draft.event_hash,
            timestamp=TS1,
            reason="opaque bytes are not evidence",
        )


def test_arbitrary_approval_bytes_cannot_satisfy_reviewer_approval(tmp_path):
    registry = QualificationRegistry(tmp_path)
    draft = _draft(registry)
    arbitrary = registry.stage_bytes(b"approved by somebody")
    record = _complete_record(registry, approval_ref=arbitrary)

    with pytest.raises(InvalidTransitionError, match="typed reviewer approval"):
        _publish(
            registry,
            record,
            QualificationState.QUALIFIED,
            expected_head=draft.event_hash,
            timestamp=TS1,
            reason="opaque bytes are not approval",
        )


def test_effective_closure_rejects_expired_record(tmp_path):
    registry = QualificationRegistry(tmp_path)
    record = _complete_record(registry, expires_at="2026-07-10T12:01:30Z")
    draft = _publish(
        registry,
        record,
        QualificationState.DRAFT,
        expected_head=None,
        timestamp=TS0,
        reason="candidate",
    )
    _publish(
        registry,
        record,
        QualificationState.QUALIFIED,
        expected_head=draft.event_hash,
        timestamp=TS1,
        reason="qualified before expiry",
    )

    with pytest.raises(InvalidTransitionError, match="expired"):
        registry.require_qualified(_component(), as_of=TS2)


def test_effective_closure_detects_deleted_evidence_object(tmp_path):
    registry = QualificationRegistry(tmp_path)
    record = _complete_record(registry)
    draft = _publish(
        registry,
        record,
        QualificationState.DRAFT,
        expected_head=None,
        timestamp=TS0,
        reason="candidate",
    )
    _publish(
        registry,
        record,
        QualificationState.QUALIFIED,
        expected_head=draft.event_hash,
        timestamp=TS1,
        reason="qualified",
    )
    registry.store._path(record.evidence[0].artifact.sha256).unlink()

    with pytest.raises(InvalidTransitionError, match="dangling|corrupt"):
        registry.require_qualified(_component(), as_of=TS2)


def test_effective_closure_detects_dependency_suspension(tmp_path):
    registry = QualificationRegistry(tmp_path)
    dependency = ComponentIdentity(kind=ComponentKind.TASK, name="dependency", version="v1")
    dep_record = _complete_record(registry, component=dependency)
    dep_draft = _publish(
        registry,
        dep_record,
        QualificationState.DRAFT,
        expected_head=None,
        timestamp=TS0,
        reason="register dependency",
    )
    dep_qualified = _publish(
        registry,
        dep_record,
        QualificationState.QUALIFIED,
        expected_head=dep_draft.event_hash,
        timestamp=TS1,
        reason="qualify dependency",
    )
    root_record = _complete_record(
        registry,
        dependencies=(ComponentRef(component=dependency, record=dep_qualified.record),),
    )
    root_draft = _publish(
        registry,
        root_record,
        QualificationState.DRAFT,
        expected_head=None,
        timestamp=TS0,
        reason="register root",
    )
    _publish(
        registry,
        root_record,
        QualificationState.QUALIFIED,
        expected_head=root_draft.event_hash,
        timestamp=TS2,
        reason="qualify root",
    )
    registry.require_qualified(_component(), as_of=TS2)

    _publish(
        registry,
        dep_record,
        QualificationState.SUSPENDED,
        expected_head=dep_qualified.event_hash,
        timestamp=TS3,
        reason="dependency invalidated",
    )
    with pytest.raises(InvalidTransitionError, match="dependency.*not qualified"):
        registry.require_qualified(_component(), as_of=TS3)


def test_transitive_dependency_cycle_is_rejected(tmp_path):
    registry = QualificationRegistry(tmp_path)
    component_a = _component()
    component_b = ComponentIdentity(kind=ComponentKind.TASK, name="task-b", version="v1")
    record_b = _complete_record(registry, component=component_b)
    draft_b = _publish(
        registry,
        record_b,
        QualificationState.DRAFT,
        expected_head=None,
        timestamp=TS0,
        reason="register b",
    )
    qualified_b = _publish(
        registry,
        record_b,
        QualificationState.QUALIFIED,
        expected_head=draft_b.event_hash,
        timestamp=TS1,
        reason="qualify b",
    )
    record_a = _complete_record(
        registry,
        component=component_a,
        dependencies=(ComponentRef(component=component_b, record=qualified_b.record),),
    )
    draft_a = _publish(
        registry,
        record_a,
        QualificationState.DRAFT,
        expected_head=None,
        timestamp=TS0,
        reason="register a",
    )
    qualified_a = _publish(
        registry,
        record_a,
        QualificationState.QUALIFIED,
        expected_head=draft_a.event_hash,
        timestamp=TS2,
        reason="qualify a",
    )
    record_b_cycle = _complete_record(
        registry,
        component=component_b,
        dependencies=(ComponentRef(component=component_a, record=qualified_a.record),),
    )

    with pytest.raises(InvalidTransitionError, match="cycle"):
        _publish(
            registry,
            record_b_cycle,
            QualificationState.QUALIFIED,
            expected_head=qualified_b.event_hash,
            timestamp=TS3,
            reason="must reject b to a to b",
        )


def test_divergent_record_for_exact_identity_requires_predecessor_binding(tmp_path):
    registry = QualificationRegistry(tmp_path)
    draft = _draft(registry)
    changed = _complete_record(registry, expires_at="2098-01-01T00:00:00Z")

    with pytest.raises(InvalidTransitionError, match="predecessor supersession"):
        _publish(
            registry,
            changed,
            QualificationState.DRAFT,
            expected_head=draft.event_hash,
            timestamp=TS1,
            reason="cannot replace exact identity silently",
        )

    superseding = _complete_record(
        registry,
        expires_at="2098-01-01T00:00:00Z",
        supersedes_record=ComponentRef(component=_component(), record=draft.record),
    )
    replaced = _publish(
        registry,
        superseding,
        QualificationState.DRAFT,
        expected_head=draft.event_hash,
        timestamp=TS1,
        reason="explicitly supersede candidate record",
    )
    assert replaced.record.sha256 == registry.stage_record(superseding).sha256


def test_effective_closure_digest_is_deterministic_and_head_can_be_externally_anchored(tmp_path):
    registry = QualificationRegistry(tmp_path)
    record = _complete_record(registry)
    draft = _publish(
        registry,
        record,
        QualificationState.DRAFT,
        expected_head=None,
        timestamp=TS0,
        reason="candidate",
    )
    qualified = _publish(
        registry,
        record,
        QualificationState.QUALIFIED,
        expected_head=draft.event_hash,
        timestamp=TS1,
        reason="qualified",
    )

    first = registry.resolve_effective_closure(_component(), as_of=TS2)
    second = registry.resolve_effective_closure(_component(), as_of=TS3)
    assert first[0].as_of != second[0].as_of
    assert first[1] == second[1]
    with pytest.raises(InvalidTransitionError, match="predates"):
        registry.resolve_effective_closure(_component(), as_of=TS0)
    registry.verify(_component(), trusted_head_hash=qualified.event_hash)
    with pytest.raises(RegistryCorruptionError, match="trusted head mismatch"):
        registry.verify(_component(), trusted_head_hash="f" * 64)


def test_explicit_operation_id_cannot_mask_changed_audit_intent(tmp_path):
    registry = QualificationRegistry(tmp_path)
    record = _complete_record(registry)
    operation_id = "a" * 64
    first = registry.publish(
        record,
        target_state=QualificationState.DRAFT,
        actor="reviewer-a",
        reason="first intent",
        timestamp=TS0,
        expected_head=None,
        operation_id=operation_id,
    )
    with pytest.raises(RegistryCorruptionError, match="divergent intent"):
        registry.publish(
            record,
            target_state=QualificationState.DRAFT,
            actor="reviewer-b",
            reason="changed intent",
            timestamp=TS1,
            expected_head=first.event_hash,
            operation_id=operation_id,
        )


def test_qualified_is_disabled_without_the_explicit_trust_root(tmp_path):
    configured = QualificationRegistry(tmp_path)
    record = _complete_record(configured)
    draft = _publish(
        configured,
        record,
        QualificationState.DRAFT,
        expected_head=None,
        timestamp=TS0,
        reason="candidate",
    )
    untrusted = QualificationRegistry(tmp_path)

    with pytest.raises(InvalidTransitionError, match="disabled without.*trust"):
        _publish(
            untrusted,
            record,
            QualificationState.QUALIFIED,
            expected_head=draft.event_hash,
            timestamp=TS1,
            reason="cannot self-certify",
        )


def test_forged_reviewer_signature_is_rejected(tmp_path):
    registry = QualificationRegistry(tmp_path)
    record = _complete_record(registry)
    draft = _publish(
        registry,
        record,
        QualificationState.DRAFT,
        expected_head=None,
        timestamp=TS0,
        reason="candidate",
    )
    first = record.approvals[0]
    approval = validate_canonical_bytes(
        registry.store.get_bytes(first.artifact), ReviewerApproval
    )
    forged_signature = registry.stage_bytes(b"0" * 64)
    forged_approval = approval.model_copy(update={"signature_artifact": forged_signature})
    forged_ref = registry.stage_bytes(canonical_json_bytes(forged_approval))
    forged_record = record.model_copy(
        update={
            "approvals": (
                first.model_copy(update={"artifact": forged_ref}),
                *record.approvals[1:],
            )
        }
    )

    with pytest.raises(InvalidTransitionError, match="invalid signature"):
        _publish(
            registry,
            forged_record,
            QualificationState.QUALIFIED,
            expected_head=draft.event_hash,
            timestamp=TS1,
            reason="forgery",
        )


def test_adopted_exact_identity_cannot_replace_its_record_bytes(tmp_path):
    registry = QualificationRegistry(tmp_path)
    record = _complete_record(registry)
    draft = _publish(
        registry,
        record,
        QualificationState.DRAFT,
        expected_head=None,
        timestamp=TS0,
        reason="candidate",
    )
    qualified = _publish(
        registry,
        record,
        QualificationState.QUALIFIED,
        expected_head=draft.event_hash,
        timestamp=TS1,
        reason="qualified",
    )
    replacement = _complete_record(
        registry,
        expires_at="2098-01-01T00:00:00Z",
        supersedes_record=ComponentRef(component=_component(), record=qualified.record),
    )

    with pytest.raises(InvalidTransitionError, match="adopted exact.*cannot change"):
        _publish(
            registry,
            replacement,
            QualificationState.QUALIFIED,
            expected_head=qualified.event_hash,
            timestamp=TS2,
            reason="must use a new component version",
        )


def test_atomic_journal_failure_preserves_the_prior_authority(tmp_path, monkeypatch):
    import lab.qualification.registry as registry_module

    registry = QualificationRegistry(tmp_path)
    record = _complete_record(registry)
    original = registry_module.atomic_write

    def fail_journal(path, payload):
        if path.suffix == ".jsonl":
            raise OSError("injected atomic journal failure")
        return original(path, payload)

    monkeypatch.setattr(registry_module, "atomic_write", fail_journal)
    with pytest.raises(OSError, match="journal failure"):
        _publish(
            registry,
            record,
            QualificationState.DRAFT,
            expected_head=None,
            timestamp=TS0,
            reason="must remain unpublished",
        )
    assert registry.current(_component()) is None


def test_concurrent_divergent_publish_has_one_cas_winner(tmp_path):
    first = QualificationRegistry(tmp_path)
    record = _complete_record(first)
    second = QualificationRegistry(tmp_path, trust_policy=first._trust_policy)
    barrier = Barrier(2)

    def publish(registry, actor):
        barrier.wait()
        return registry.publish(
            record,
            target_state=QualificationState.DRAFT,
            actor=actor,
            reason=f"intent from {actor}",
            timestamp=TS0,
            expected_head=None,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(publish, first, "a"), pool.submit(publish, second, "b")]
        outcomes = []
        for future in futures:
            try:
                outcomes.append(future.result())
            except StaleHeadError as exc:
                outcomes.append(exc)

    assert sum(isinstance(item, QualificationEvent) for item in outcomes) == 1
    assert sum(isinstance(item, StaleHeadError) for item in outcomes) == 1
