"""Single fail-closed admission boundary for generation, spend, export, and claims."""

from __future__ import annotations

import json
import subprocess
import warnings
from collections.abc import Callable
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path, PurePosixPath

from pydantic import Field, model_validator

from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from .models import (
    ArtifactRef,
    AuthorityModel,
    ComponentKind,
    ComponentRef,
    ExecutionMode,
    QualificationHeadBinding,
    QualificationState,
    validate_utc_timestamp,
)
from .registry import InvalidTransitionError, QualificationRegistry
from .store import atomic_write


class AdmissionPurpose(StrEnum):
    GENERATION = "generation"
    PAID_EVALUATION = "paid_evaluation"
    APPARATUS_SMOKE = "apparatus_smoke"
    CONFIRMATORY_EVALUATION = "confirmatory_evaluation"
    TRAINING_EXPORT = "training_export"
    TRAINING = "training"
    CONFIRMATORY_ANALYSIS = "confirmatory_analysis"
    CLAIM_GENERATION = "claim_generation"
    QUALIFICATION_EVIDENCE = "qualification_evidence"


_PROVIDER_PURPOSES = {
    AdmissionPurpose.PAID_EVALUATION,
    AdmissionPurpose.APPARATUS_SMOKE,
    AdmissionPurpose.CONFIRMATORY_EVALUATION,
}


class AdmissionDeniedError(RuntimeError):
    pass


class AdmissionRequest(AuthorityModel):
    schema_version: str = "admission-request/v1"
    purpose: AdmissionPurpose
    execution_mode: ExecutionMode
    components: tuple[ComponentRef, ...]
    output_namespace: str = Field(min_length=1)
    external_interaction: bool = False
    experiment_spec_hash: str | None = None
    spec_committed: bool = False
    repository_clean: bool = False
    trusted_heads: tuple[QualificationHeadBinding, ...] = ()
    trust_policy_sha256: str | None = None
    input_artifacts: tuple[ArtifactRef, ...] = ()
    run_id: str | None = None

    @model_validator(mode="after")
    def _canonical_request(self) -> AdmissionRequest:
        keys = [
            (item.component.kind.value, item.component.name, item.component.version)
            for item in self.components
        ]
        if not keys or keys != sorted(set(keys)):
            raise ValueError("admission components must be nonempty, sorted, and unique")
        head_keys = [
            (item.component.kind.value, item.component.name, item.component.version)
            for item in self.trusted_heads
        ]
        if head_keys != sorted(set(head_keys)):
            raise ValueError("trusted heads must be sorted and unique")
        artifact_keys = [
            (item.uri, item.sha256, item.size_bytes, item.media_type)
            for item in self.input_artifacts
        ]
        if artifact_keys != sorted(set(artifact_keys)):
            raise ValueError("input artifacts must be sorted and unique by exact identity")
        artifact_uris = [item.uri for item in self.input_artifacts]
        if len(artifact_uris) != len(set(artifact_uris)):
            raise ValueError("input artifact URIs must be unique")
        if any(item.size_bytes is None for item in self.input_artifacts if "://" not in item.uri):
            raise ValueError("local input artifacts require a declared size")
        for item in self.input_artifacts:
            if "://" in item.uri:
                continue
            local = PurePosixPath(item.uri)
            if (
                local.is_absolute()
                or not local.parts
                or ".." in local.parts
                or "\\" in item.uri
                or ":" in local.parts[0]
                or local.as_posix() != item.uri
            ):
                raise ValueError("local input artifact URIs must be normalized workspace-relative")
        path = PurePosixPath(self.output_namespace)
        if (
            path.is_absolute()
            or ".." in path.parts
            or "\\" in self.output_namespace
            or ":" in path.parts[0]
        ):
            raise ValueError("output_namespace must be a normalized relative POSIX path")
        return self


class AdmissionDecision(AuthorityModel):
    schema_version: str = "admission-decision/v1"
    request: AdmissionRequest
    issued_at: str
    diagnostic_only: bool
    resolved_closure_hashes: tuple[tuple[str, str], ...]
    observed_heads: tuple[QualificationHeadBinding, ...]
    authorization_digest: str
    authority_id: str
    authority_bundle_digest: str
    authority_source: str
    workspace_root: str

    @model_validator(mode="after")
    def _canonical_decision(self) -> AdmissionDecision:
        validate_utc_timestamp(self.issued_at)
        if self.resolved_closure_hashes != tuple(sorted(set(self.resolved_closure_hashes))):
            raise ValueError("resolved closure hashes must be sorted and unique")
        return self


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _git_clean() -> bool:
    result = subprocess.run(
        ["git", "status", "--porcelain"],
        check=False,
        capture_output=True,
        text=True,
    )
    return result.returncode == 0 and not result.stdout.strip()


_CONTROLLER_FACTORY_TOKEN = object()


class AdmissionController:
    _SEALED_AUTHORITY_FIELDS = frozenset(
        {
            "registry",
            "clock",
            "trusted_heads",
            "pinned_trust_policy_sha256",
            "allowed_spec_hashes",
            "repository_clean_check",
            "workspace_root",
            "repository_root",
            "authority_bundle_digest",
            "authority_source",
            "signed_request_ref",
            "expected_root_public_key_sha256",
            "authority_id",
        }
    )

    def __setattr__(self, name, value):
        if getattr(self, "_authority_sealed", False) and name in self._SEALED_AUTHORITY_FIELDS:
            raise AttributeError(f"signed admission authority field {name!r} is immutable")
        object.__setattr__(self, name, value)

    def __init__(
        self,
        registry: QualificationRegistry,
        *,
        clock: Callable[[], str] = _utc_now,
        trusted_heads: tuple[QualificationHeadBinding, ...] = (),
        pinned_trust_policy_sha256: str | None = None,
        allowed_spec_hashes: tuple[str, ...] = (),
        repository_clean_check: Callable[[], bool] = _git_clean,
        workspace_root: Path | None = None,
        repository_root: Path | None = None,
        authority_bundle_digest: str | None = None,
        authority_source: str | None = None,
        signed_request_ref: ArtifactRef | None = None,
        expected_root_public_key_sha256: str | None = None,
        _factory_token=None,
    ):
        if _factory_token is not _CONTROLLER_FACTORY_TOKEN:
            raise RuntimeError(
                "direct AdmissionController construction is disabled; use "
                "from_signed_authority() or explicit for_testing()"
            )
        self.registry = registry
        self.clock = clock
        self.trusted_heads = trusted_heads
        self.pinned_trust_policy_sha256 = pinned_trust_policy_sha256
        self.allowed_spec_hashes = tuple(sorted(set(allowed_spec_hashes)))
        self.repository_clean_check = repository_clean_check
        self.workspace_root = Path(workspace_root or ".").resolve()
        self.repository_root = Path(repository_root or ".").resolve()
        if authority_bundle_digest is None or authority_source not in {"signed", "testing"}:
            raise RuntimeError("controller factory did not provide authority provenance")
        self.authority_bundle_digest = authority_bundle_digest
        self.authority_source = authority_source
        self.signed_request_ref = signed_request_ref
        if authority_source == "signed" and signed_request_ref is None:
            raise RuntimeError("signed controller lacks a bundle-bound admission request")
        if authority_source == "signed":
            from .production_authority import validate_expected_root_public_key_sha256

            if expected_root_public_key_sha256 is None:
                raise RuntimeError("signed controller lacks an external root identity")
            expected_root_public_key_sha256 = validate_expected_root_public_key_sha256(
                expected_root_public_key_sha256
            )
        elif expected_root_public_key_sha256 is not None:
            raise RuntimeError("testing controller cannot claim a production root identity")
        self.expected_root_public_key_sha256 = expected_root_public_key_sha256
        self._diagnostic_reservations: dict[str, Path] = {}
        self._production_reservations: dict[str, tuple[Path, str]] = {}
        self._validated_runtime_launches: set[tuple[str, AdmissionPurpose]] = set()
        self.authority_id = sha256_digest(
            {
                "registry_root": str(registry.root.resolve()),
                "trusted_heads": trusted_heads,
                "pinned_trust_policy_sha256": pinned_trust_policy_sha256,
                "allowed_spec_hashes": self.allowed_spec_hashes,
                "workspace_root": str(self.workspace_root),
                "repository_root": str(self.repository_root),
                "authority_bundle_digest": authority_bundle_digest,
                "authority_source": authority_source,
                "signed_request_ref": signed_request_ref,
                "expected_root_public_key_sha256": expected_root_public_key_sha256,
            }
        )
        self._authority_sealed = True

    @classmethod
    def for_testing(cls, registry: QualificationRegistry, **kwargs) -> AdmissionController:
        """Explicit non-runtime factory; production code must use signed external authority."""
        warnings.warn(
            "AdmissionController.for_testing creates TEST-ONLY authority",
            RuntimeWarning,
            stacklevel=2,
        )
        digest = sha256_digest(
            {
                "testing_only": True,
                "registry_root": str(registry.root.resolve()),
                "trusted_heads": kwargs.get("trusted_heads", ()),
                "allowed_spec_hashes": tuple(sorted(set(kwargs.get("allowed_spec_hashes", ())))),
            }
        )
        return cls(
            registry,
            authority_bundle_digest=digest,
            authority_source="testing",
            _factory_token=_CONTROLLER_FACTORY_TOKEN,
            **kwargs,
        )

    @classmethod
    def from_signed_authority(
        cls,
        *,
        expected_root_public_key_sha256: str,
    ) -> AdmissionController:
        from .production_authority import (
            load_verified_production_authority,
        )

        bundle, digest, repository_root, registry = load_verified_production_authority(
            expected_root_public_key_sha256=expected_root_public_key_sha256
        )
        return cls(
            registry,
            trusted_heads=bundle.trusted_heads,
            pinned_trust_policy_sha256=bundle.trust_policy.sha256,
            allowed_spec_hashes=tuple(item.sha256 for item in bundle.allowed_experiment_specs),
            workspace_root=repository_root,
            repository_root=repository_root,
            authority_bundle_digest=digest,
            authority_source="signed",
            signed_request_ref=bundle.admission_request,
            expected_root_public_key_sha256=expected_root_public_key_sha256,
            _factory_token=_CONTROLLER_FACTORY_TOKEN,
        )

    @staticmethod
    def _is_qualification_namespace(value: str) -> bool:
        path = PurePosixPath(value)
        return path.parts[:3] == ("lab", "qualification", "artifacts")

    @staticmethod
    def _validate_run_binding(request: AdmissionRequest) -> None:
        if request.run_id is None or not request.run_id.strip():
            raise AdmissionDeniedError("admission requires a nonempty run_id")
        if PurePosixPath(request.output_namespace).name != request.run_id:
            raise AdmissionDeniedError("admission run_id must match the output namespace leaf")

    def authorize(self, request: AdmissionRequest) -> AdmissionDecision:
        issued_at = validate_utc_timestamp(
            _utc_now() if self.authority_source == "signed" else self.clock()
        )
        self._validate_run_binding(request)
        if self.authority_source == "signed":
            self._reverify_signed_authority()
            if request.execution_mode == ExecutionMode.PRODUCTION:
                payload = canonical_json_bytes(request)
                if (
                    self.signed_request_ref is None
                    or self.signed_request_ref.sha256 != sha256_bytes(payload)
                    or self.signed_request_ref.size_bytes != len(payload)
                ):
                    raise AdmissionDeniedError("request differs from signed production authority")
        if request.execution_mode == ExecutionMode.QUALIFICATION_ONLY:
            return self._authorize_diagnostic(request, issued_at, reserve_fresh=True)
        return self._authorize_production(request, issued_at, reserve_fresh=True)

    def _authorize_diagnostic(
        self,
        request: AdmissionRequest,
        issued_at: str,
        *,
        reserve_fresh: bool,
        expected_digest: str | None = None,
    ) -> AdmissionDecision:
        self._validate_run_binding(request)
        if request.purpose not in {
            AdmissionPurpose.GENERATION,
            AdmissionPurpose.QUALIFICATION_EVIDENCE,
        }:
            raise AdmissionDeniedError(
                "qualification-only artifacts are ineligible for this purpose"
            )
        if request.external_interaction:
            raise AdmissionDeniedError(
                "qualification-only admission cannot authorize external interaction"
            )
        if not self._is_qualification_namespace(request.output_namespace):
            raise AdmissionDeniedError(
                "qualification-only output must stay under lab/qualification/artifacts"
            )
        observed = []
        record_hashes = []
        for binding in request.components:
            event = self.registry.current(binding.component)
            if (
                event is None
                or event.target_state in {QualificationState.SUSPENDED, QualificationState.RETIRED}
                or event.record.sha256 != binding.record.sha256
            ):
                raise AdmissionDeniedError(
                    f"diagnostic component {binding.component.name!r} is absent, stale, or terminal"
                )
            observed.append(
                QualificationHeadBinding(
                    component=binding.component,
                    event_hash=event.event_hash,
                    record_sha256=event.record.sha256,
                )
            )
            record_hashes.append(
                (self.registry.component_key(binding.component), event.record.sha256)
            )
        digest = sha256_digest(
            {
                "diagnostic_only": True,
                "request": request,
                "records": tuple(sorted(record_hashes)),
                "observed_heads": tuple(observed),
                "authority_bundle_digest": self.authority_bundle_digest,
                "authority_source": self.authority_source,
            }
        )
        output_leaf = _confined_workspace_path(self, request.output_namespace)
        if reserve_fresh:
            output_leaf.parent.mkdir(parents=True, exist_ok=True)
            try:
                output_leaf.mkdir()
            except FileExistsError as exc:
                raise AdmissionDeniedError(
                    "qualification-only output leaf already exists; resume/reuse is forbidden"
                ) from exc
            self._diagnostic_reservations[digest] = output_leaf
        elif (
            expected_digest != digest
            or self._diagnostic_reservations.get(digest) != output_leaf
            or not output_leaf.is_dir()
        ):
            raise AdmissionDeniedError(
                "diagnostic revalidation lacks the original controller reservation"
            )
        return AdmissionDecision(
            request=request,
            issued_at=issued_at,
            diagnostic_only=True,
            resolved_closure_hashes=tuple(sorted(record_hashes)),
            observed_heads=tuple(observed),
            authorization_digest=digest,
            authority_id=self.authority_id,
            authority_bundle_digest=self.authority_bundle_digest,
            authority_source=self.authority_source,
            workspace_root=str(self.workspace_root),
        )

    def _authorize_production(
        self,
        request: AdmissionRequest,
        issued_at: str,
        *,
        reserve_fresh: bool,
        expected_digest: str | None = None,
    ) -> AdmissionDecision:
        if request.purpose == AdmissionPurpose.QUALIFICATION_EVIDENCE:
            raise AdmissionDeniedError("qualification evidence is never a production purpose")
        if request.purpose in _PROVIDER_PURPOSES and not request.external_interaction:
            raise AdmissionDeniedError("provider execution purpose requires external interaction")
        if (
            request.purpose
            in {
                *_PROVIDER_PURPOSES,
                AdmissionPurpose.TRAINING_EXPORT,
                AdmissionPurpose.TRAINING,
                AdmissionPurpose.CONFIRMATORY_ANALYSIS,
                AdmissionPurpose.CLAIM_GENERATION,
            }
            and not request.input_artifacts
        ):
            raise AdmissionDeniedError("this production purpose requires exact input artifacts")
        if self._is_qualification_namespace(request.output_namespace):
            raise AdmissionDeniedError(
                "production output cannot use the diagnostic artifact namespace"
            )
        if (
            request.experiment_spec_hash is None
            or not request.spec_committed
            or not request.repository_clean
            or request.experiment_spec_hash not in self.allowed_spec_hashes
            or not (
                self.repository_clean_check()
                if self.authority_source == "testing"
                else self._signed_repository_is_clean()
            )
        ):
            raise AdmissionDeniedError(
                "production admission requires a committed clean experiment spec"
            )
        if request.purpose == AdmissionPurpose.PAID_EVALUATION:
            self._reject_unpromoted_round6_spec(request)
        active_trust = self.registry._trust_policy_ref
        if (
            active_trust is None
            or self.pinned_trust_policy_sha256 is None
            or active_trust.sha256 != self.pinned_trust_policy_sha256
            or request.trust_policy_sha256 != self.pinned_trust_policy_sha256
        ):
            raise AdmissionDeniedError(
                "production admission trust-policy digest is absent or stale"
            )
        if request.trusted_heads != self.trusted_heads:
            raise AdmissionDeniedError("request trusted heads differ from controller authority")
        trusted = {item.component: item.event_hash for item in self.trusted_heads}
        if not trusted:
            raise AdmissionDeniedError(
                "production admission requires externally retained trusted heads"
            )

        closure_hashes = []
        observed: dict[tuple[str, str, str], QualificationHeadBinding] = {}
        for binding in request.components:
            try:
                closure, closure_hash = self.registry.resolve_effective_closure(
                    binding.component,
                    as_of=issued_at,
                    expected_record_sha256=binding.record.sha256,
                    trusted_heads=trusted,
                )
            except (InvalidTransitionError, RuntimeError, ValueError) as exc:
                raise AdmissionDeniedError(
                    f"component {binding.component.name!r} failed qualification: {exc}"
                ) from exc
            closure_hashes.append((self.registry.component_key(binding.component), closure_hash))
            for head in closure.heads:
                key = (head.component.kind.value, head.component.name, head.component.version)
                observed[key] = head

        kinds = {item.component.kind for item in request.components}
        required = {ComponentKind.TASK}
        if request.purpose in {*_PROVIDER_PURPOSES, AdmissionPurpose.GENERATION}:
            required |= {
                ComponentKind.BACKEND,
                ComponentKind.SUBMISSION_SCHEMA,
                ComponentKind.TOOL_SURFACE,
                ComponentKind.HARNESS_CONFIG,
                ComponentKind.MODEL,
            }
        if request.purpose in {
            AdmissionPurpose.APPARATUS_SMOKE,
            AdmissionPurpose.CONFIRMATORY_EVALUATION,
        }:
            required.add(ComponentKind.MODEL_ADAPTER)
        if request.purpose == AdmissionPurpose.TRAINING_EXPORT:
            required |= {ComponentKind.EVALUATOR, ComponentKind.GROUNDING}
        elif request.purpose == AdmissionPurpose.TRAINING:
            required |= {
                ComponentKind.BACKEND,
                ComponentKind.EVALUATOR,
                ComponentKind.GROUNDING,
                ComponentKind.MODEL,
            }
        elif request.purpose in {
            AdmissionPurpose.CONFIRMATORY_ANALYSIS,
            AdmissionPurpose.CLAIM_GENERATION,
        }:
            required |= {ComponentKind.ANALYZER, ComponentKind.EVALUATOR}
        missing = required - kinds
        if missing:
            raise AdmissionDeniedError(
                "production admission omitted required component kinds: "
                + ", ".join(sorted(item.value for item in missing))
            )
        stable_payload = {
            "request": request,
            "closure_hashes": tuple(sorted(closure_hashes)),
            "observed_heads": tuple(observed[key] for key in sorted(observed)),
            "authority_bundle_digest": self.authority_bundle_digest,
            "authority_source": self.authority_source,
        }
        decision = AdmissionDecision(
            request=request,
            issued_at=issued_at,
            diagnostic_only=False,
            resolved_closure_hashes=tuple(sorted(closure_hashes)),
            observed_heads=tuple(observed[key] for key in sorted(observed)),
            authorization_digest=sha256_digest(stable_payload),
            authority_id=self.authority_id,
            authority_bundle_digest=self.authority_bundle_digest,
            authority_source=self.authority_source,
            workspace_root=str(self.workspace_root),
        )
        self._reserve_production_namespace(
            decision,
            reserve_fresh=reserve_fresh,
            expected_digest=expected_digest,
        )
        return decision

    def _reserve_production_namespace(
        self,
        decision: AdmissionDecision,
        *,
        reserve_fresh: bool,
        expected_digest: str | None,
    ) -> None:
        """Atomically claim the signed output leaf before any production side effect."""

        output_leaf = _confined_workspace_path(self, decision.request.output_namespace)
        marker_payload = (
            canonical_json_bytes(
                {
                    "schema_version": "production-output-reservation/v1",
                    "authorization_digest": decision.authorization_digest,
                    "authority_id": self.authority_id,
                    "authority_bundle_digest": self.authority_bundle_digest,
                    "output_namespace": decision.request.output_namespace,
                    "run_id": decision.request.run_id,
                }
            )
            + b"\n"
        )
        marker_sha256 = sha256_bytes(marker_payload)
        marker_path = output_leaf / ".admission-reservation.json"
        if reserve_fresh:
            output_leaf.parent.mkdir(parents=True, exist_ok=True)
            try:
                output_leaf.mkdir()
            except FileExistsError as exc:
                raise AdmissionDeniedError(
                    "production output namespace already exists; sibling history or reuse is "
                    "forbidden"
                ) from exc
            except OSError as exc:
                raise AdmissionDeniedError(
                    "production output namespace could not be atomically reserved"
                ) from exc
            try:
                atomic_write(marker_path, marker_payload)
            except OSError as exc:
                raise AdmissionDeniedError(
                    "production output namespace reservation marker could not be persisted"
                ) from exc
            self._production_reservations[decision.authorization_digest] = (
                output_leaf,
                marker_sha256,
            )
            return
        reservation = self._production_reservations.get(decision.authorization_digest)
        try:
            persisted_marker = marker_path.read_bytes()
        except OSError as exc:
            raise AdmissionDeniedError(
                "production revalidation lacks the original namespace reservation"
            ) from exc
        if (
            expected_digest != decision.authorization_digest
            or reservation != (output_leaf, marker_sha256)
            or not output_leaf.is_dir()
            or persisted_marker != marker_payload
        ):
            raise AdmissionDeniedError(
                "production revalidation lacks the original controller/decision reservation"
            )

    def _reject_unpromoted_round6_spec(self, request: AdmissionRequest) -> None:
        """Authenticate the paid-evaluation spec and keep U7's draft contract non-runnable."""

        refs = tuple(
            item for item in request.input_artifacts if item.sha256 == request.experiment_spec_hash
        )
        if len(refs) != 1:
            raise AdmissionDeniedError(
                "paid evaluation must bind exactly one local experiment-spec artifact"
            )
        ref = refs[0]
        if "://" in ref.uri or ref.size_bytes is None:
            raise AdmissionDeniedError(
                "paid evaluation requires a local snapshot-verifiable experiment spec"
            )
        path = _confined_workspace_path(self, ref.uri)
        try:
            payload = path.read_bytes()
        except OSError as exc:
            raise AdmissionDeniedError("paid-evaluation experiment spec is unreadable") from exc
        if len(payload) != ref.size_bytes or sha256_bytes(payload) != ref.sha256:
            raise AdmissionDeniedError("paid-evaluation experiment spec bytes moved")
        try:
            decoded = json.loads(payload)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise AdmissionDeniedError("paid-evaluation experiment spec is malformed") from exc
        if not isinstance(decoded, dict) or not isinstance(decoded.get("schema_version"), str):
            raise AdmissionDeniedError("paid-evaluation experiment spec lacks a schema identity")
        if decoded["schema_version"] == "round6-experiment-contract/u7r2":
            raise AdmissionDeniedError(
                "U7r2 is a qualified draft contract, not paid-execution authority; "
                "U8/U9 successor promotion is required"
            )

    def _signed_repository_is_clean(self) -> bool:
        from .production_authority import verify_repository_clean

        try:
            verify_repository_clean(self.repository_root)
        except RuntimeError:
            return False
        return True

    def _reverify_signed_authority(self) -> None:
        from .production_authority import load_verified_production_authority

        try:
            if self.expected_root_public_key_sha256 is None:
                raise RuntimeError("signed controller lost its external root identity")
            bundle, digest, repository_root, registry = load_verified_production_authority(
                expected_root_public_key_sha256=self.expected_root_public_key_sha256
            )
        except RuntimeError as exc:
            raise AdmissionDeniedError(
                f"signed production authority revalidation failed: {exc}"
            ) from exc
        if (
            digest != self.authority_bundle_digest
            or repository_root != self.repository_root
            or repository_root != self.workspace_root
            or registry.root.resolve() != self.registry.root.resolve()
            or bundle.trusted_heads != self.trusted_heads
            or bundle.trust_policy.sha256 != self.pinned_trust_policy_sha256
            or bundle.admission_request != self.signed_request_ref
        ):
            raise AdmissionDeniedError("signed production authority moved after controller load")

    def revalidate(self, decision: AdmissionDecision) -> AdmissionDecision:
        if decision.request.execution_mode == ExecutionMode.QUALIFICATION_ONLY:
            if self.authority_source == "signed":
                self._reverify_signed_authority()
            issued_at = validate_utc_timestamp(
                _utc_now() if self.authority_source == "signed" else self.clock()
            )
            refreshed = self._authorize_diagnostic(
                decision.request,
                issued_at,
                reserve_fresh=False,
                expected_digest=decision.authorization_digest,
            )
        else:
            if self.authority_source == "signed":
                self._reverify_signed_authority()
                payload = canonical_json_bytes(decision.request)
                if (
                    self.signed_request_ref is None
                    or self.signed_request_ref.sha256 != sha256_bytes(payload)
                    or self.signed_request_ref.size_bytes != len(payload)
                ):
                    raise AdmissionDeniedError("request differs from signed production authority")
            issued_at = validate_utc_timestamp(
                _utc_now() if self.authority_source == "signed" else self.clock()
            )
            refreshed = self._authorize_production(
                decision.request,
                issued_at,
                reserve_fresh=False,
                expected_digest=decision.authorization_digest,
            )
        if refreshed.authorization_digest != decision.authorization_digest:
            raise AdmissionDeniedError("admission authority moved after authorization")
        return refreshed


def enforce_admission(
    controller: AdmissionController | None,
    decision: AdmissionDecision | None,
    *,
    purpose: AdmissionPurpose,
) -> AdmissionDecision:
    """Defense-in-depth guard used immediately before an authorized side effect."""
    if controller is None or decision is None:
        raise AdmissionDeniedError(f"{purpose.value} requires an admission decision")
    if not isinstance(controller, AdmissionController) or not isinstance(
        decision, AdmissionDecision
    ):
        raise AdmissionDeniedError("admission guard rejected an untrusted controller or decision")
    if decision.request.purpose != purpose:
        raise AdmissionDeniedError(
            f"admission purpose mismatch: {decision.request.purpose.value} != {purpose.value}"
        )
    if decision.authority_id != controller.authority_id:
        raise AdmissionDeniedError("admission decision came from a different authority")
    if decision.workspace_root != str(controller.workspace_root):
        raise AdmissionDeniedError("admission workspace root moved")
    if decision.request.execution_mode == ExecutionMode.PRODUCTION and (
        not decision.authority_bundle_digest
        or decision.authority_bundle_digest != controller.authority_bundle_digest
        or decision.authority_source != "signed"
        or controller.authority_source != "signed"
    ):
        raise AdmissionDeniedError("production admission lacks factory-verified authority")
    return controller.revalidate(decision)


def enforce_runtime_components(
    controller: AdmissionController,
    decision: AdmissionDecision,
    *,
    purpose: AdmissionPurpose,
    actual: dict[ComponentKind, set[str]],
) -> AdmissionDecision:
    """Validate the complete purpose-specific executable launch envelope.

    Versions remain bound by the signed ComponentRefs and resolved closure. Runtime factories
    provide the names they are actually about to construct, preventing a qualified component
    of the right kind from authorizing a different task/backend/schema/surface/adapter/config.
    """
    decision = enforce_admission(controller, decision, purpose=purpose)
    requested: dict[ComponentKind, set[str]] = {}
    for binding in decision.request.components:
        requested.setdefault(binding.component.kind, set()).add(binding.component.name)
    required = {
        AdmissionPurpose.GENERATION: {
            ComponentKind.TASK,
            ComponentKind.BACKEND,
            ComponentKind.SUBMISSION_SCHEMA,
            ComponentKind.TOOL_SURFACE,
            ComponentKind.HARNESS_CONFIG,
            ComponentKind.MODEL,
        },
        AdmissionPurpose.PAID_EVALUATION: {
            ComponentKind.TASK,
            ComponentKind.BACKEND,
            ComponentKind.SUBMISSION_SCHEMA,
            ComponentKind.TOOL_SURFACE,
            ComponentKind.HARNESS_CONFIG,
            ComponentKind.MODEL,
        },
        AdmissionPurpose.APPARATUS_SMOKE: {
            ComponentKind.TASK,
            ComponentKind.BACKEND,
            ComponentKind.SUBMISSION_SCHEMA,
            ComponentKind.TOOL_SURFACE,
            ComponentKind.HARNESS_CONFIG,
            ComponentKind.MODEL,
            ComponentKind.MODEL_ADAPTER,
        },
        AdmissionPurpose.CONFIRMATORY_EVALUATION: {
            ComponentKind.TASK,
            ComponentKind.BACKEND,
            ComponentKind.SUBMISSION_SCHEMA,
            ComponentKind.TOOL_SURFACE,
            ComponentKind.HARNESS_CONFIG,
            ComponentKind.MODEL,
            ComponentKind.MODEL_ADAPTER,
        },
        AdmissionPurpose.TRAINING: {ComponentKind.BACKEND, ComponentKind.MODEL},
    }.get(purpose, set())
    optional = {ComponentKind.MODEL_ADAPTER}
    actual_kinds = set(actual)
    signed_kinds = (required | optional) & set(requested)
    if not required.issubset(actual_kinds) or actual_kinds != signed_kinds:
        raise AdmissionDeniedError(
            "runtime launch envelope is incomplete or contains unbound kinds: "
            f"actual={sorted(item.value for item in actual_kinds)!r}, "
            f"required={sorted(item.value for item in required)!r}, "
            f"signed={sorted(item.value for item in signed_kinds)!r}"
        )
    for kind, names in actual.items():
        names = set(names)
        authorized = requested.get(kind, set())
        if names != authorized:
            raise AdmissionDeniedError(
                f"runtime {kind.value} identities differ from signed authority: "
                f"actual={sorted(names)!r}, authorized={sorted(authorized)!r}"
            )
    controller._validated_runtime_launches.add((decision.authorization_digest, purpose))
    return decision


def deterministic_runtime_components(
    task_names: set[str], solver_names: set[str]
) -> dict[ComponentKind, set[str]]:
    """Canonical complete launch envelope for local deterministic validation runs."""
    from lab.execution_surfaces import (
        DETERMINISTIC_BACKEND,
        DETERMINISTIC_TOOL_SURFACE,
    )
    from lab.harness_frame import BASELINE

    return {
        ComponentKind.TASK: set(task_names),
        ComponentKind.BACKEND: {DETERMINISTIC_BACKEND},
        ComponentKind.SUBMISSION_SCHEMA: set(task_names),
        ComponentKind.TOOL_SURFACE: {DETERMINISTIC_TOOL_SURFACE},
        ComponentKind.HARNESS_CONFIG: {BASELINE.config_id},
        ComponentKind.MODEL: set(solver_names),
    }


def enforce_runtime_component_subset(
    controller: AdmissionController,
    decision: AdmissionDecision,
    *,
    purpose: AdmissionPurpose,
    actual: dict[ComponentKind, set[str]],
) -> AdmissionDecision:
    """Defense-in-depth check for a stage inside a proven complete launch."""
    decision = enforce_admission(controller, decision, purpose=purpose)
    if (decision.authorization_digest, purpose) not in controller._validated_runtime_launches:
        raise AdmissionDeniedError(
            "runtime component subset check requires a prior complete launch validation"
        )
    requested: dict[ComponentKind, set[str]] = {}
    for binding in decision.request.components:
        requested.setdefault(binding.component.kind, set()).add(binding.component.name)
    for kind, names in actual.items():
        authorized = requested.get(kind, set())
        if not set(names).issubset(authorized):
            raise AdmissionDeniedError(
                f"runtime {kind.value} identities differ from signed authority: "
                f"actual={sorted(names)!r}, authorized={sorted(authorized)!r}"
            )
    return decision


def admitted_output_dir(
    controller: AdmissionController,
    decision: AdmissionDecision,
    *,
    purpose: AdmissionPurpose,
) -> Path:
    decision = enforce_admission(controller, decision, purpose=purpose)
    return _confined_workspace_path(controller, decision.request.output_namespace)


def _confined_workspace_path(
    controller: AdmissionController, value: str | Path, *, allow_absolute: bool = False
) -> Path:
    root = controller.workspace_root.resolve()
    raw = Path(value)
    if raw.is_absolute():
        if not allow_absolute:
            raise AdmissionDeniedError("absolute paths are outside workspace authority")
        lexical = raw
    else:
        posix = PurePosixPath(str(value).replace("\\", "/"))
        if posix.is_absolute() or ".." in posix.parts or not posix.parts:
            raise AdmissionDeniedError("path is not normalized workspace-relative")
        lexical = root.joinpath(*posix.parts)
    try:
        relative = lexical.relative_to(root)
    except ValueError as exc:
        raise AdmissionDeniedError("path escaped the signed workspace root") from exc
    cursor = root
    for part in relative.parts:
        cursor = cursor / part
        if cursor.is_symlink():
            raise AdmissionDeniedError(f"workspace path contains a symlink: {cursor}")
    resolved = lexical.resolve(strict=False)
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise AdmissionDeniedError("resolved path escaped the signed workspace root") from exc
    return resolved


def verify_input_artifacts(
    controller: AdmissionController, decision: AdmissionDecision, paths
) -> None:
    """Bind a purpose decision to the exact local inputs it is about to consume."""
    snapshot_input_artifacts(controller, decision, paths)


def verify_input_artifact_payloads(
    controller: AdmissionController,
    decision: AdmissionDecision,
    payloads: dict[Path, bytes],
) -> dict[Path, bytes]:
    """Verify already-read bytes and return a canonical immutable input snapshot.

    Consumers that parse an artifact after admission must parse these bytes, not reopen the
    path. This closes the verify-then-swap TOCTOU seam at paid/authoritative boundaries.
    """
    from .canonical import sha256_bytes

    expected = [item for item in decision.request.input_artifacts if "://" not in item.uri]
    canonical_payloads: dict[Path, bytes] = {}
    for path, payload in payloads.items():
        canonical = _confined_workspace_path(controller, Path(path), allow_absolute=True)
        if canonical in canonical_payloads:
            raise AdmissionDeniedError("admission input artifact multiplicity mismatch")
        if not isinstance(payload, bytes):
            raise AdmissionDeniedError("admission input artifact snapshot must contain bytes")
        canonical_payloads[canonical] = payload
    actual_paths = tuple(canonical_payloads)
    resolved_expected = tuple(
        (
            _confined_workspace_path(controller, item.uri),
            item,
        )
        for item in expected
    )
    expected_paths = tuple(path for path, _item in resolved_expected)
    if (
        not expected
        or len(actual_paths) != len(expected_paths)
        or len(set(actual_paths)) != len(actual_paths)
    ):
        raise AdmissionDeniedError("admission input artifact multiplicity mismatch")
    by_path = dict(resolved_expected)
    if set(actual_paths) != set(expected_paths):
        raise AdmissionDeniedError("admission input artifact path mismatch")
    for path in actual_paths:
        payload = canonical_payloads[path]
        ref = by_path[path]
        if ref.sha256 != sha256_bytes(payload) or ref.size_bytes != len(payload):
            raise AdmissionDeniedError(f"admission input artifact bytes moved: {path}")
    return canonical_payloads


def snapshot_input_artifacts(
    controller: AdmissionController, decision: AdmissionDecision, paths
) -> dict[Path, bytes]:
    """Read each declared local input once and verify the exact bytes that are returned."""
    payloads: dict[Path, bytes] = {}
    for raw_path in paths:
        path = _confined_workspace_path(controller, Path(raw_path), allow_absolute=True)
        if path in payloads:
            raise AdmissionDeniedError("admission input artifact multiplicity mismatch")
        payloads[path] = path.read_bytes()
    return verify_input_artifact_payloads(controller, decision, payloads)


def snapshot_manifest_artifacts(
    controller: AdmissionController,
    decision: AdmissionDecision,
    manifest_path: Path,
):
    """Read and verify a run manifest and every hash-bound child exactly once.

    The signed request must enumerate the complete local closure. Returned bytes are the only
    bytes authoritative consumers may parse, eliminating manifest/cell verify-then-reopen races.
    """
    import hashlib
    import json

    from lab.manifest import RunManifest

    manifest_path = _confined_workspace_path(controller, Path(manifest_path), allow_absolute=True)
    manifest_payload = manifest_path.read_bytes()
    try:
        manifest = RunManifest.model_validate(json.loads(manifest_payload))
    except (UnicodeDecodeError, ValueError) as exc:
        raise AdmissionDeniedError("admitted run manifest is malformed") from exc
    manifest.verify_qualification_authority()
    payloads = {manifest_path: manifest_payload}
    names = [*manifest.cell_files, *(name for name, _ in manifest.artifact_file_hashes)]
    for name in names:
        child = _confined_workspace_path(
            controller, manifest_path.parent / name, allow_absolute=True
        )
        if child.parent != manifest_path.parent:
            raise AdmissionDeniedError("manifest child escaped its admitted directory")
        payloads[child] = child.read_bytes()
    payloads = verify_input_artifact_payloads(controller, decision, payloads)

    cell_hashes = dict(manifest.cell_file_hashes)
    cell_sizes = dict(manifest.cell_file_sizes)
    artifact_hashes = dict(manifest.artifact_file_hashes)
    artifact_sizes = dict(manifest.artifact_file_sizes)
    if set(cell_hashes) != set(manifest.cell_files):
        raise AdmissionDeniedError("manifest cell files are not exactly hash-bound")
    if set(cell_sizes) != set(cell_hashes) or set(artifact_sizes) != set(artifact_hashes):
        raise AdmissionDeniedError("manifest closure lacks exact size bindings")
    for name, digest in (*manifest.cell_file_hashes, *manifest.artifact_file_hashes):
        payload = payloads[(manifest_path.parent / name).resolve()].replace(b"\r\n", b"\n")
        sizes = cell_sizes if name in cell_hashes else artifact_sizes
        if hashlib.sha256(payload).hexdigest() != digest or len(payload) != sizes[name]:
            raise AdmissionDeniedError(f"manifest child bytes moved: {name}")
    return manifest, payloads
