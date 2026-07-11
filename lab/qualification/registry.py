"""Append-only, hash-chained qualification registry with expected-head CAS."""

from __future__ import annotations

import json
import os
import time
import uuid
from collections.abc import Iterator, Mapping
from contextlib import ExitStack, contextmanager
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest, validate_canonical_bytes
from .models import (
    ApprovalDecision,
    ArtifactRef,
    AttestationResult,
    ComponentIdentity,
    ComponentKind,
    ComponentRef,
    EvidenceAttestation,
    EvidenceStatus,
    ExecutionMode,
    QualificationEvent,
    QualificationHeadBinding,
    QualificationPolicy,
    QualificationRecord,
    QualificationState,
    QualificationTrustPolicy,
    RegistryHead,
    RegistryIndexEntry,
    ResolvedQualificationClosure,
    ReviewerApproval,
    validate_utc_timestamp,
)
from .store import ArtifactCorruptionError, LocalAuthorityStore, atomic_write


class QualificationRegistryError(RuntimeError):
    pass


class RegistryCorruptionError(QualificationRegistryError):
    pass


class StaleHeadError(QualificationRegistryError):
    pass


class InvalidTransitionError(QualificationRegistryError):
    pass


class RegistryLockedError(QualificationRegistryError):
    pass


_ALLOWED_TRANSITIONS = {
    None: {QualificationState.DRAFT},
    QualificationState.DRAFT: {
        QualificationState.DRAFT,
        QualificationState.QUALIFIED,
        QualificationState.RETIRED,
    },
    QualificationState.QUALIFIED: {
        QualificationState.QUALIFIED,
        QualificationState.SUSPENDED,
        QualificationState.RETIRED,
    },
    QualificationState.SUSPENDED: {
        QualificationState.SUSPENDED,
        QualificationState.RETIRED,
    },
    QualificationState.RETIRED: {QualificationState.RETIRED},
}


def _event_payload(event: QualificationEvent) -> dict:
    return event.model_dump(mode="json", exclude={"event_hash"}, exclude_none=False)


_TASK_EVIDENCE = tuple(
    sorted(
        (
            "canaries",
            "challenges",
            "evaluator_seams",
            "experiment_spec",
            "gold_triangulation",
            "grounding_coverage",
            "portable_evidence",
            "replay_health",
            "same_tool_oracle",
            "source_snapshot",
            "task_contract",
        )
    )
)

_KIND_EVIDENCE = {
    ComponentKind.SOURCE: ("canonical_export", "schema_identity", "upstream_provenance"),
    ComponentKind.GOLD: ("boundary_checks", "independent_recomputation", "lineage_audit"),
    ComponentKind.TOOL: ("handler_contract", "pagination_and_limits", "replay_health"),
    ComponentKind.TOOL_SURFACE: ("public_surface_parity", "same_tool_oracle"),
    ComponentKind.SUBMISSION_SCHEMA: ("evaluator_seams", "mutation_kills"),
    ComponentKind.EVALUATOR: ("canaries", "mutation_kills", "trace_replay"),
    ComponentKind.GROUNDING: ("coverage_completeness", "removal_sensitivity"),
    ComponentKind.ANALYZER: ("independent_recomputation", "population_health", "statistical_unit"),
    ComponentKind.BACKEND: ("end_to_end_canaries", "provider_interaction_authenticity"),
    ComponentKind.MODEL: ("artifact_identity", "provider_probe"),
    ComponentKind.MODEL_ADAPTER: ("artifact_identity", "base_model_identity", "provider_probe"),
    ComponentKind.HARNESS_CONFIG: ("config_identity", "gold_isolation", "replay_health"),
}


class QualificationRegistry:
    """The journals are authority. ``registry_index.json`` is a rebuildable cache only."""

    def __init__(self, root: Path, *, trust_policy: QualificationTrustPolicy | None = None):
        self.root = Path(root)
        self.events_dir = self.root / "events"
        self.heads_dir = self.root / "heads"
        self.locks_dir = self.root / "locks"
        self.index_path = self.root / "registry_index.json"
        self.store = LocalAuthorityStore(self.root / "objects")
        self._trust_policy: QualificationTrustPolicy | None = None
        self._trust_policy_ref: ArtifactRef | None = None
        if trust_policy is not None:
            self.configure_trust(trust_policy)

    def configure_trust(self, trust_policy: QualificationTrustPolicy) -> ArtifactRef:
        """Install an explicit trust root; a registry with history cannot switch roots."""
        ref = self.store.put_bytes(
            canonical_json_bytes(trust_policy),
            media_type="application/vnd.lab.qualification-trust-policy+json",
        )
        if self._trust_policy_ref is not None and self._trust_policy_ref.sha256 != ref.sha256:
            raise InvalidTransitionError("qualification trust policy cannot move in-process")
        if self.events_dir.exists() and any(self.events_dir.glob("*.jsonl")):
            bound = {
                self._load_record(event.record).trust_policy.sha256
                for path in self.events_dir.glob("*.jsonl")
                for event in self._read_journal(
                    QualificationEvent.model_validate_json(path.read_bytes().splitlines()[-1]).component
                )[-1:]
                if self._load_record(event.record).trust_policy is not None
            }
            if bound and bound != {ref.sha256}:
                raise InvalidTransitionError("qualification trust policy conflicts with history")
        self._trust_policy = trust_policy
        self._trust_policy_ref = ref
        return ref

    @staticmethod
    def reviewer_approval_payload(approval: ReviewerApproval) -> bytes:
        return canonical_json_bytes(
            approval.model_dump(mode="json", exclude={"signature_artifact"}, exclude_none=False)
        )

    @staticmethod
    def _aggregate_key(component: ComponentIdentity) -> str:
        return sha256_digest(component)

    @staticmethod
    def component_key(component: ComponentIdentity) -> str:
        return f"{component.kind.value}:{component.name}@{component.version}"

    @staticmethod
    def _pid_alive(pid: int) -> bool:
        try:
            os.kill(pid, 0)
        except (OSError, ValueError):
            return False
        return True

    def _journal_path(self, component: ComponentIdentity) -> Path:
        return self.events_dir / f"{self._aggregate_key(component)}.jsonl"

    def _lock_path(self, component: ComponentIdentity) -> Path:
        return self.locks_dir / f"{self._aggregate_key(component)}.lock"

    def _head_path(self, component: ComponentIdentity) -> Path:
        return self.heads_dir / f"head_{self._aggregate_key(component)}.json"

    @contextmanager
    def _lock(self, component: ComponentIdentity, timeout_s: float = 5.0) -> Iterator[None]:
        path = self._lock_path(component)
        path.parent.mkdir(parents=True, exist_ok=True)
        token = uuid.uuid4().hex
        deadline = time.monotonic() + timeout_s
        while True:
            try:
                with path.open("x", encoding="utf-8") as fh:
                    fh.write(f"{token}\n{os.getpid()}\n")
                    fh.flush()
                    os.fsync(fh.fileno())
                break
            except FileExistsError as exc:
                if time.monotonic() >= deadline:
                    raise RegistryLockedError(
                        f"qualification registry is locked for {component.name!r}; "
                        "locks are never stolen automatically"
                    ) from exc
                time.sleep(0.01)
        try:
            yield
        finally:
            try:
                owner = path.read_text(encoding="utf-8").splitlines()[0]
            except (FileNotFoundError, IndexError):
                owner = None
            if owner == token:
                path.unlink()

    def stage_record(self, record: QualificationRecord) -> ArtifactRef:
        return self.store.put_bytes(
            canonical_json_bytes(record), media_type="application/vnd.lab.qualification-record+json"
        )

    def stage_bytes(
        self, payload: bytes, *, media_type: str = "application/octet-stream"
    ) -> ArtifactRef:
        return self.store.put_bytes(payload, media_type=media_type)

    @staticmethod
    def policy_for(component: ComponentIdentity) -> QualificationPolicy:
        evidence = (
            _TASK_EVIDENCE
            if component.kind == ComponentKind.TASK
            else tuple(sorted(_KIND_EVIDENCE[component.kind]))
        )
        approvals = (
            ("task_data_approval", "technical_approval")
            if component.kind == ComponentKind.TASK
            else ("technical_approval",)
        )
        return QualificationPolicy(
            component_kind=component.kind,
            required_evidence=evidence,
            required_approvals=approvals,
        )

    def policy_ref(self, component: ComponentIdentity) -> ArtifactRef:
        return self.store.put_bytes(
            canonical_json_bytes(self.policy_for(component)),
            media_type="application/vnd.lab.qualification-policy+json",
        )

    def _load_record(self, ref: ArtifactRef) -> QualificationRecord:
        try:
            payload = self.store.get_bytes(ref)
            return validate_canonical_bytes(payload, QualificationRecord)  # type: ignore[return-value]
        except (ArtifactCorruptionError, ValueError) as exc:
            raise RegistryCorruptionError(
                f"qualification record {ref.sha256} is invalid: {exc}"
            ) from exc

    def load_record(self, ref: ArtifactRef) -> QualificationRecord:
        """Load and verify an immutable record referenced by registry authority."""
        return self._load_record(ref)

    def _read_journal(self, component: ComponentIdentity) -> list[QualificationEvent]:
        path = self._journal_path(component)
        if not path.exists():
            return []
        payload = path.read_bytes()
        if payload and not payload.endswith(b"\n"):
            raise RegistryCorruptionError(f"torn qualification journal tail at {path}")
        events: list[QualificationEvent] = []
        previous_hash: str | None = None
        for sequence, raw in enumerate(payload.splitlines()):
            if not raw:
                raise RegistryCorruptionError(f"blank event line {sequence + 1} at {path}")
            try:
                json.loads(raw)  # loud JSON diagnostics before strict model validation
                event = QualificationEvent.model_validate_json(raw)
            except Exception as exc:
                raise RegistryCorruptionError(
                    f"malformed event line {sequence + 1} at {path}: {exc}"
                ) from exc
            if canonical_json_bytes(event) != raw:
                raise RegistryCorruptionError(f"noncanonical event line {sequence + 1} at {path}")
            if event.sequence != sequence:
                raise RegistryCorruptionError(
                    f"event sequence mismatch at line {sequence + 1}: "
                    f"{event.sequence} != {sequence}"
                )
            if event.component != component:
                raise RegistryCorruptionError(f"event component mismatch at line {sequence + 1}")
            if event.previous_event_hash != previous_hash:
                raise RegistryCorruptionError(
                    f"event predecessor mismatch at line {sequence + 1}: "
                    f"{event.previous_event_hash!r} != {previous_hash!r}"
                )
            calculated = sha256_digest(_event_payload(event))
            if event.event_hash != calculated:
                raise RegistryCorruptionError(
                    f"event hash mismatch at line {sequence + 1}: "
                    f"{event.event_hash} != {calculated}"
                )
            prior_state = events[-1].target_state if events else None
            if event.target_state not in _ALLOWED_TRANSITIONS[prior_state]:
                raise RegistryCorruptionError(
                    f"illegal historical transition {prior_state!r} -> {event.target_state!r}"
                )
            self._load_record(event.record)
            events.append(event)
            previous_hash = event.event_hash
        return events

    def _read_head(self, component: ComponentIdentity) -> RegistryHead | None:
        path = self._head_path(component)
        if not path.exists():
            return None
        try:
            payload = path.read_bytes()
            head = validate_canonical_bytes(payload, RegistryHead)
            assert isinstance(head, RegistryHead)
            if head.component != component:
                raise ValueError("head component mismatch")
            event_payload = self.store.get_bytes(head.event_object)
            event = validate_canonical_bytes(event_payload, QualificationEvent)
            assert isinstance(event, QualificationEvent)
            if event.event_hash != head.event_hash or event.sequence != head.sequence:
                raise ValueError("head does not match immutable event object")
            return head
        except (ArtifactCorruptionError, ValueError, AssertionError) as exc:
            raise RegistryCorruptionError(
                f"qualification head for {component.name!r} is invalid: {exc}"
            ) from exc

    def _read_events(self, component: ComponentIdentity) -> list[QualificationEvent]:
        events = self._read_journal(component)
        head = self._read_head(component)
        if not events and head is None:
            return []
        if not events or head is None:
            raise RegistryCorruptionError(
                f"journal/head mismatch for {component.name!r}; explicit recovery required"
            )
        current = events[-1]
        if head.event_hash != current.event_hash or head.sequence != current.sequence:
            raise RegistryCorruptionError(
                f"journal/head disagreement for {component.name!r}: "
                f"journal={current.event_hash} head={head.event_hash}"
            )
        if self.store.get_bytes(head.event_object) != canonical_json_bytes(current):
            raise RegistryCorruptionError("head event object differs from journal event")
        return events

    def current(self, component: ComponentIdentity) -> QualificationEvent | None:
        events = self._read_events(component)
        return events[-1] if events else None

    def verify(self, component: ComponentIdentity, *, trusted_head_hash: str | None = None) -> None:
        events = self._read_events(component)
        if trusted_head_hash is not None:
            actual = events[-1].event_hash if events else None
            if actual != trusted_head_hash:
                raise RegistryCorruptionError(
                    f"trusted head mismatch for {component.name!r}: {actual!r}"
                )

    @staticmethod
    def qualification_candidate_digest(record: QualificationRecord) -> str:
        """Digest the candidate closure without the approvals that sign that digest."""
        return sha256_digest(record.model_copy(update={"approvals": ()}))

    def _verify_artifact_ref(self, ref: ArtifactRef, *, label: str) -> None:
        if not self.store.exists(ref):
            raise InvalidTransitionError(f"{label} is dangling or corrupt")

    def _verify_qualification_closure(
        self,
        record: QualificationRecord,
        *,
        active_components: tuple[ComponentIdentity, ...] = (),
        as_of: str,
        resolved_records: dict[ComponentIdentity, ArtifactRef] | None = None,
    ) -> None:
        if record.component in active_components:
            cycle = " -> ".join(item.name for item in (*active_components, record.component))
            raise InvalidTransitionError(f"qualification dependency cycle: {cycle}")
        active_components = (*active_components, record.component)
        if resolved_records is not None:
            resolved_records[record.component] = self.stage_record(record)
        if record.expires_at is None or record.expires_at <= as_of:
            raise InvalidTransitionError("qualification record is missing expiry or has expired")
        if record.execution_mode != ExecutionMode.PRODUCTION:
            raise InvalidTransitionError("qualified records must declare production execution mode")
        if record.policy is None:
            raise InvalidTransitionError("qualified records require the versioned registry policy")
        if self._trust_policy is None or self._trust_policy_ref is None:
            raise InvalidTransitionError("QUALIFIED is disabled without an explicit trust policy")
        if (
            record.trust_policy is None
            or record.trust_policy.sha256 != self._trust_policy_ref.sha256
        ):
            raise InvalidTransitionError(
                "qualification record does not bind the active trust policy"
            )
        try:
            loaded_trust = validate_canonical_bytes(
                self.store.get_bytes(record.trust_policy), QualificationTrustPolicy
            )
        except (ArtifactCorruptionError, ValueError) as exc:
            raise InvalidTransitionError(
                f"qualification trust policy is unavailable: {exc}"
            ) from exc
        if loaded_trust != self._trust_policy:
            raise InvalidTransitionError(
                "qualification trust policy bytes do not match active trust"
            )
        expected_policy = self.policy_ref(record.component)
        if record.policy.sha256 != expected_policy.sha256:
            raise InvalidTransitionError("qualification policy does not match the registry policy")
        try:
            policy_payload = self.store.get_bytes(record.policy)
            policy = validate_canonical_bytes(policy_payload, QualificationPolicy)
        except (ArtifactCorruptionError, ValueError) as exc:
            raise InvalidTransitionError(f"qualification policy is unavailable: {exc}") from exc
        assert isinstance(policy, QualificationPolicy)

        evidence = {item.key: item for item in record.evidence}
        if tuple(evidence) != policy.required_evidence:
            raise InvalidTransitionError(
                "evidence dimensions do not exactly match policy: "
                f"expected={policy.required_evidence!r} actual={tuple(evidence)!r}"
            )
        for key, binding in evidence.items():
            if binding.status != EvidenceStatus.PRESENT or binding.artifact is None:
                raise InvalidTransitionError(f"required evidence {key!r} is not present")
            self._verify_artifact_ref(binding.artifact, label=f"required evidence {key!r}")
            try:
                attestation = validate_canonical_bytes(
                    self.store.get_bytes(binding.artifact), EvidenceAttestation
                )
            except (ArtifactCorruptionError, ValueError) as exc:
                raise InvalidTransitionError(
                    f"required evidence {key!r} is not a typed attestation: {exc}"
                ) from exc
            assert isinstance(attestation, EvidenceAttestation)
            if (
                attestation.component != record.component
                or attestation.policy.sha256 != record.policy.sha256
                or attestation.dimension != key
                or attestation.result != AttestationResult.PASS
                or attestation.produced_at > as_of
            ):
                raise InvalidTransitionError(f"required evidence {key!r} attestation is invalid")
            trusted_verifier = any(
                item.component_kind == record.component.kind
                and item.dimension == key
                and item.implementation_sha256 == attestation.verifier_implementation.sha256
                for item in self._trust_policy.verifiers
            )
            if not trusted_verifier:
                raise InvalidTransitionError(
                    f"required evidence {key!r} used an untrusted verifier"
                )
            for inspected in (
                attestation.verifier_implementation,
                *attestation.inspected_artifacts,
                attestation.result_artifact,
            ):
                self._verify_artifact_ref(inspected, label=f"evidence {key!r} dependency")

        approvals = {item.key: item for item in record.approvals}
        if tuple(approvals) != policy.required_approvals:
            raise InvalidTransitionError(
                "approval dimensions do not exactly match policy: "
                f"expected={policy.required_approvals!r} actual={tuple(approvals)!r}"
            )
        reviewer_authorities: list[tuple[str, str]] = []
        for key, binding in approvals.items():
            self._verify_artifact_ref(binding.artifact, label=f"required approval {key!r}")
            try:
                approval = validate_canonical_bytes(
                    self.store.get_bytes(binding.artifact), ReviewerApproval
                )
            except (ArtifactCorruptionError, ValueError) as exc:
                raise InvalidTransitionError(
                    f"required approval {key!r} is not a typed reviewer approval: {exc}"
                ) from exc
            assert isinstance(approval, ReviewerApproval)
            if (
                approval.component != record.component
                or approval.policy.sha256 != record.policy.sha256
                or approval.approval_kind != key
                or approval.candidate_digest != self.qualification_candidate_digest(record)
                or approval.decision != ApprovalDecision.APPROVED
                or approval.approved_at > as_of
                or approval.expires_at <= as_of
            ):
                raise InvalidTransitionError(f"required approval {key!r} is invalid or expired")
            reviewer = next(
                (
                    item
                    for item in self._trust_policy.reviewers
                    if item.approval_kind == key and item.reviewer_id == approval.reviewer_id
                ),
                None,
            )
            if reviewer is None:
                raise InvalidTransitionError(
                    f"required approval {key!r} used an untrusted reviewer"
                )
            public_key = bytes.fromhex(reviewer.public_key_hex)
            reviewer_authorities.append((approval.reviewer_id, reviewer.public_key_hex))
            if approval.reviewer_key_sha256 != sha256_bytes(public_key):
                raise InvalidTransitionError(f"required approval {key!r} reviewer key moved")
            try:
                signature = self.store.get_bytes(approval.signature_artifact)
                Ed25519PublicKey.from_public_bytes(public_key).verify(
                    signature,
                    self.reviewer_approval_payload(approval),
                )
            except (ArtifactCorruptionError, InvalidSignature, ValueError) as exc:
                raise InvalidTransitionError(
                    f"required approval {key!r} has an invalid signature"
                ) from exc
            for reviewed in (
                approval.instructions,
                *approval.reviewed_artifacts,
                approval.signature_artifact,
            ):
                self._verify_artifact_ref(reviewed, label=f"approval {key!r} dependency")
        if record.component.kind == ComponentKind.TASK:
            reviewer_ids = {item[0] for item in reviewer_authorities}
            reviewer_keys = {item[1] for item in reviewer_authorities}
            if len(reviewer_ids) != len(reviewer_authorities) or len(reviewer_keys) != len(
                reviewer_authorities
            ):
                raise InvalidTransitionError(
                    "task-data and technical approvals require distinct reviewer identities "
                    "and keys"
                )

        for dependency in record.dependencies:
            if dependency.component == record.component:
                raise InvalidTransitionError("qualification dependency cycle includes itself")
            try:
                dependency_record = self._load_record(dependency.record)
                current = self.current(dependency.component)
            except RegistryCorruptionError as exc:
                raise InvalidTransitionError(f"dependency closure is corrupt: {exc}") from exc
            if (
                current is None
                or current.target_state != QualificationState.QUALIFIED
                or current.record.sha256 != dependency.record.sha256
                or current.timestamp > as_of
            ):
                raise InvalidTransitionError(
                    f"dependency {dependency.component.name!r} is not qualified at the bound record"
                )
            if dependency_record.component != dependency.component:
                raise InvalidTransitionError(
                    f"dependency record identity does not match {dependency.component.name!r}"
                )
            self._verify_qualification_closure(
                dependency_record,
                active_components=active_components,
                as_of=as_of,
                resolved_records=resolved_records,
            )

    def require_qualified(
        self,
        component: ComponentIdentity,
        *,
        expected_record_sha256: str | None = None,
        as_of: str,
    ) -> QualificationRecord:
        """Resolve and verify the current transitive qualification closure."""
        validate_utc_timestamp(as_of)
        current = self.current(component)
        if current is None or current.target_state != QualificationState.QUALIFIED:
            raise InvalidTransitionError(f"component {component.name!r} is not qualified")
        if as_of < current.timestamp:
            raise InvalidTransitionError("qualification check time predates the current event")
        if expected_record_sha256 is not None and current.record.sha256 != expected_record_sha256:
            raise InvalidTransitionError(
                f"component {component.name!r} moved from the expected qualification record"
            )
        record = self._load_record(current.record)
        self._verify_qualification_closure(record, as_of=as_of)
        return record

    def resolve_effective_closure(
        self,
        component: ComponentIdentity,
        *,
        as_of: str,
        expected_record_sha256: str | None = None,
        trusted_heads: Mapping[ComponentIdentity, str] | None = None,
    ) -> tuple[ResolvedQualificationClosure, str]:
        validate_utc_timestamp(as_of)
        current = self.current(component)
        if current is None or current.target_state != QualificationState.QUALIFIED:
            raise InvalidTransitionError(f"component {component.name!r} is not qualified")
        if as_of < current.timestamp:
            raise InvalidTransitionError("qualification check time predates the current event")
        if expected_record_sha256 is not None and current.record.sha256 != expected_record_sha256:
            raise InvalidTransitionError(
                f"component {component.name!r} moved from the expected qualification record"
            )
        record = self._load_record(current.record)
        preliminary: dict[ComponentIdentity, ArtifactRef] = {}
        self._verify_qualification_closure(
            record,
            as_of=as_of,
            resolved_records=preliminary,
        )
        components = sorted(
            preliminary,
            key=lambda value: (value.kind.value, value.name, value.version),
        )
        with ExitStack() as locks:
            for item in components:
                locks.enter_context(self._lock(item))
            locked_current = self.current(component)
            if (
                locked_current is None
                or locked_current.target_state != QualificationState.QUALIFIED
                or locked_current.record.sha256 != current.record.sha256
            ):
                raise StaleHeadError("qualification root moved during closure resolution")
            resolved: dict[ComponentIdentity, ArtifactRef] = {}
            self._verify_qualification_closure(
                self._load_record(locked_current.record),
                as_of=as_of,
                resolved_records=resolved,
            )
            if set(resolved) != set(components):
                raise StaleHeadError("qualification dependency set moved during resolution")
            heads = []
            for item in components:
                event = self.current(item)
                if (
                    event is None
                    or event.target_state != QualificationState.QUALIFIED
                    or event.record.sha256 != resolved[item].sha256
                    or event.timestamp > as_of
                ):
                    raise StaleHeadError(
                        f"qualification component {item.name!r} moved during resolution"
                    )
                if trusted_heads is not None and trusted_heads.get(item) != event.event_hash:
                    raise RegistryCorruptionError(
                        f"trusted qualification head mismatch for {item.name!r}"
                    )
                heads.append(
                    QualificationHeadBinding(
                        component=item,
                        event_hash=event.event_hash,
                        record_sha256=event.record.sha256,
                    )
                )
        refs = tuple(ComponentRef(component=item, record=resolved[item]) for item in components)
        closure = ResolvedQualificationClosure(
            root=component,
            as_of=as_of,
            records=refs,
            heads=tuple(heads),
        )
        return closure, sha256_digest(
            {"root": closure.root, "records": closure.records, "heads": closure.heads}
        )

    def publish(
        self,
        record: QualificationRecord,
        *,
        target_state: QualificationState,
        actor: str,
        reason: str,
        timestamp: str,
        expected_head: str | None,
        operation_id: str | None = None,
    ) -> QualificationEvent:
        record_ref = self.stage_record(record)
        component = record.component
        intended_operation = operation_id or sha256_digest(
            {
                "actor": actor,
                "component": component,
                "reason": reason,
                "record_sha256": record_ref.sha256,
                "target_state": target_state,
                "timestamp": timestamp,
            }
        )
        with self._lock(component):
            events = self._read_events(component)
            current = events[-1] if events else None

            if current is not None and current.operation_id == intended_operation:
                if (
                    current.target_state != target_state
                    or current.record.sha256 != record_ref.sha256
                    or current.actor != actor
                    or current.reason != reason
                    or current.timestamp != timestamp
                ):
                    raise RegistryCorruptionError(
                        f"operation id {intended_operation} was reused for divergent intent"
                    )
                try:
                    self.rebuild_index()
                except (QualificationRegistryError, OSError, ValueError):
                    pass
                return current

            actual_head = current.event_hash if current else None
            if expected_head != actual_head:
                raise StaleHeadError(
                    f"stale qualification head for {component.name!r}: "
                    f"expected {expected_head!r}, actual {actual_head!r}"
                )

            prior_state = current.target_state if current else None
            if current is not None and timestamp <= current.timestamp:
                raise InvalidTransitionError(
                    "qualification event timestamps must increase monotonically"
                )
            if target_state not in _ALLOWED_TRANSITIONS[prior_state]:
                raise InvalidTransitionError(
                    f"illegal qualification transition {prior_state!r} -> {target_state!r}"
                )
            if prior_state == QualificationState.RETIRED:
                raise InvalidTransitionError("retired component versions are terminal")
            if target_state == QualificationState.QUALIFIED:
                self._verify_qualification_closure(record, as_of=timestamp)
            if current is None:
                if record.supersedes_record is not None:
                    predecessor = record.supersedes_record
                    predecessor_record = self._load_record(predecessor.record)
                    predecessor_event = self.current(predecessor.component)
                    if (
                        predecessor_record.component != predecessor.component
                        or predecessor.component.kind != component.kind
                        or predecessor.component.name != component.name
                        or predecessor.component.version == component.version
                        or predecessor_event is None
                        or predecessor_event.record.sha256 != predecessor.record.sha256
                        or predecessor_event.target_state
                        not in {QualificationState.SUSPENDED, QualificationState.RETIRED}
                    ):
                        raise InvalidTransitionError(
                            "new-version supersession must bind the current terminal predecessor"
                        )
            elif record_ref.sha256 != current.record.sha256:
                if prior_state != QualificationState.DRAFT:
                    raise InvalidTransitionError(
                        "an adopted exact component identity cannot change record bytes"
                    )
                predecessor = record.supersedes_record
                if (
                    predecessor is None
                    or predecessor.component != component
                    or predecessor.record.sha256 != current.record.sha256
                ):
                    raise InvalidTransitionError(
                        "divergent record bytes require exact predecessor supersession"
                    )

            draft = QualificationEvent(
                sequence=len(events),
                component=component,
                target_state=target_state,
                record=record_ref,
                actor=actor,
                reason=reason,
                timestamp=timestamp,
                operation_id=intended_operation,
                previous_event_hash=actual_head,
                event_hash="0" * 64,
            )
            event = draft.model_copy(update={"event_hash": sha256_digest(_event_payload(draft))})
            event_object = self.store.put_bytes(
                canonical_json_bytes(event),
                media_type="application/vnd.lab.qualification-event+json",
            )
            path = self._journal_path(component)
            path.parent.mkdir(parents=True, exist_ok=True)
            prior_journal = path.read_bytes() if path.exists() else b""
            atomic_write(path, prior_journal + canonical_json_bytes(event) + b"\n")
            head = RegistryHead(
                component=component,
                sequence=event.sequence,
                event_hash=event.event_hash,
                event_object=event_object,
            )
            atomic_write(self._head_path(component), canonical_json_bytes(head))
        # Index publication is deliberately outside the authority transaction. Failure leaves a
        # stale rebuildable cache, not a failed/ambiguous qualification publication.
        try:
            self.rebuild_index()
        except (QualificationRegistryError, OSError, ValueError):
            pass
        return event

    def recover(
        self,
        component: ComponentIdentity,
        *,
        expected_lock_token: str | None = None,
    ) -> QualificationEvent | None:
        """Complete one uniquely determined head publication; never guess or edit history."""
        lock_path = self._lock_path(component)
        if lock_path.exists():
            lines = lock_path.read_text(encoding="utf-8").splitlines()
            token = lines[0] if lines else None
            try:
                owner_pid = int(lines[1])
            except (IndexError, ValueError):
                owner_pid = None
            if expected_lock_token is None or token != expected_lock_token:
                raise RegistryLockedError(
                    "abandoned registry lock requires its exact token for audited recovery"
                )
            if owner_pid is not None and self._pid_alive(owner_pid):
                raise RegistryLockedError("refusing recovery while the lock owner is alive")
            quarantine = self.locks_dir / "recovered" / f"{self._aggregate_key(component)}.lock"
            quarantine.parent.mkdir(parents=True, exist_ok=True)
            os.replace(lock_path, quarantine)

        with self._lock(component):
            events = self._read_journal(component)
            head = self._read_head(component)
            if not events:
                if head is not None:
                    raise RegistryCorruptionError("head exists without a qualification journal")
                recovered = None
            elif head is not None and head.event_hash == events[-1].event_hash:
                recovered = events[-1]
            else:
                prior_hash = events[-2].event_hash if len(events) > 1 else None
                head_hash = head.event_hash if head is not None else None
                if head_hash != prior_hash:
                    raise RegistryCorruptionError(
                        "journal is more than one event ahead of its head; recovery is ambiguous"
                    )
                event = events[-1]
                event_ref = self.store.put_bytes(
                    canonical_json_bytes(event),
                    media_type="application/vnd.lab.qualification-event+json",
                )
                atomic_write(
                    self._head_path(component),
                    canonical_json_bytes(
                        RegistryHead(
                            component=component,
                            sequence=event.sequence,
                            event_hash=event.event_hash,
                            event_object=event_ref,
                        )
                    ),
                )
                recovered = event

        self.rebuild_index()
        return recovered

    def rebuild_index(self) -> None:
        entries: dict[str, dict] = {}
        if self.events_dir.exists():
            for journal in sorted(self.events_dir.glob("*.jsonl")):
                payload = journal.read_bytes()
                if not payload or not payload.endswith(b"\n"):
                    raise RegistryCorruptionError(f"empty/torn qualification journal at {journal}")
                try:
                    last = QualificationEvent.model_validate_json(payload.splitlines()[-1])
                    events = self._read_events(last.component)
                except Exception as exc:
                    raise RegistryCorruptionError(f"cannot index {journal}: {exc}") from exc
                current = events[-1]
                entry = RegistryIndexEntry(
                    component=current.component,
                    event_hash=current.event_hash,
                    state=current.target_state,
                    record_sha256=current.record.sha256,
                )
                entries[self._aggregate_key(current.component)] = entry.model_dump(mode="json")
        atomic_write(self.index_path, canonical_json_bytes(entries) + b"\n")
