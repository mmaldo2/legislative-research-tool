"""Hermetic test-only authorities for the Round-6 public-wrapper composition proof."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass, replace
from pathlib import Path
from types import SimpleNamespace

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from lab.harness_frame import ROUND6_PAIRWISE_RETRY, ROUND6_PAIRWISE_SCAFFOLD_RETRY
from lab.qualification import admission, production_authority
from lab.qualification.admission import AdmissionController, AdmissionPurpose
from lab.qualification.canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from lab.qualification.experiment_spec import (
    BASE_MODEL_ID,
    ExternalRuntimeBinding,
    compile_request_envelopes,
    compile_round6_plan,
    resolve_execution_environment,
)
from lab.qualification.models import (
    ArtifactRef,
    ComponentIdentity,
    ComponentKind,
    ExecutionMode,
)
from lab.qualification.production_authority import ProductionAuthorityBundle, signing_payload
from lab.qualification.reporting import ConfirmatoryExpectedRequests
from lab.qualification.round6_execution import (
    _REQUIRED_START_AUTHORITIES,
    ExperimentRegistryStart,
    NamedAuthorityRef,
    RunStart,
    expected_request_set_sha256,
)
from lab.qualification.round6_executor import (
    Round6StageArtifacts,
    _smoke_closure_manifest_payload,
)
from tests.test_lab.test_qualification_admission import (
    EVIDENCE_AT,
    EXPIRES_AT,
    _trusted_production_setup,
)
from tests.test_lab.test_qualification_experiment_spec import (
    _authenticate_promotion,
    _binding,
    _promotion_fixture,
    _prompt_payload,
)


@dataclass(frozen=True)
class ConfirmatoryCompositionFixture:
    call_kwargs: dict[str, object]
    expected_request_authority: ConfirmatoryExpectedRequests


def _ref(uri: str, payload: bytes, *, media_type: str = "application/json") -> ArtifactRef:
    return ArtifactRef(
        uri=uri,
        sha256=sha256_bytes(payload),
        size_bytes=len(payload),
        media_type=media_type,
    )


def _materialized_ref(label: str, value: object) -> ArtifactRef:
    payload = canonical_json_bytes(value)
    digest = sha256_bytes(payload)
    return _ref(f"authorities/{label}-{digest}.json", payload)


def _git(repo: Path, *args: str, env: dict[str, str] | None = None) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
        env=env,
    ).stdout.strip()


def _git_bytes(repo: Path, commit: str, path: str) -> bytes:
    return subprocess.run(
        ["git", "show", f"{commit}:{path}"],
        cwd=repo,
        check=True,
        capture_output=True,
    ).stdout


def _external(kind: str, logical_id: str, identity: str, pin) -> ExternalRuntimeBinding:
    return ExternalRuntimeBinding(
        kind=kind,
        logical_id=logical_id,
        immutable_identity_sha256=identity,
        evidence=ArtifactRef(uri=pin.path, sha256=pin.sha256, size_bytes=pin.size_bytes),
        observed_at="2026-07-14T13:00:00Z",
    )


def _dataset_snapshot() -> bytes:
    rows = (
        {
            "table": "sessions",
            "identity": "session-118",
            "values": {"id": "session-118", "identifier": "118"},
        },
        {
            "table": "bills",
            "identity": "bill-1",
            "values": {"id": "bill-1", "session_id": "session-118"},
        },
        {
            "table": "vote_events",
            "identity": "event-1",
            "values": {"id": "event-1", "bill_id": "bill-1", "chamber": "house"},
        },
        {
            "table": "people",
            "identity": "person-1",
            "values": {"id": "person-1", "name": "Test Person"},
        },
        {
            "table": "vote_records",
            "identity": "event-1|person-1",
            "values": {
                "vote_event_id": "event-1",
                "person_id": "person-1",
                "option": "yea",
            },
        },
    )
    return b"".join(canonical_json_bytes(row) + b"\n" for row in rows)


def _smoke_sources() -> Round6StageArtifacts:
    names = (
        "governing_spec",
        "schedule",
        "instance_inventory",
        "dataset_snapshot",
        "compiled_plan",
        "adapter_binding",
        "execution_environment",
        "grader",
        "grounding",
        "health",
        "replay",
        "promotion_authority",
        "promotion_verifier_receipt",
        "request_authority",
    )
    values = {name: _ref(f"smoke/{name}.json", name.encode()) for name in names}
    provisional = Round6StageArtifacts(
        **values,
        role_manifest=_ref("smoke/role-manifest.json", b"placeholder"),
    )
    return replace(
        provisional,
        role_manifest=_ref("smoke/role-manifest.json", provisional.role_manifest_payload()),
    )


def _signed_controller(
    *,
    authority_root: Path,
    repo: Path,
    stage: Round6StageArtifacts,
    spec_ref: ArtifactRef,
    binding,
    monkeypatch,
) -> tuple[AdmissionController, object]:
    components = {
        ComponentKind.BACKEND: ComponentIdentity(
            kind=ComponentKind.BACKEND, name="tinker", version="test-only:backend"
        ),
        ComponentKind.HARNESS_CONFIG: ComponentIdentity(
            kind=ComponentKind.HARNESS_CONFIG,
            name=ROUND6_PAIRWISE_RETRY.config_id,
            version="test-only:retry",
        ),
        "scaffold": ComponentIdentity(
            kind=ComponentKind.HARNESS_CONFIG,
            name=ROUND6_PAIRWISE_SCAFFOLD_RETRY.config_id,
            version="test-only:scaffold-retry",
        ),
        ComponentKind.MODEL: ComponentIdentity(
            kind=ComponentKind.MODEL, name=BASE_MODEL_ID, version="test-only:base-model"
        ),
        "adapter": ComponentIdentity(
            kind=ComponentKind.MODEL_ADAPTER,
            name=binding.adapter_id,
            version="test-only:candidate-adapter",
        ),
        ComponentKind.SUBMISSION_SCHEMA: ComponentIdentity(
            kind=ComponentKind.SUBMISSION_SCHEMA,
            name="lift.pairwise2_118house",
            version="test-only:schema",
        ),
        ComponentKind.TASK: ComponentIdentity(
            kind=ComponentKind.TASK,
            name="lift.pairwise2_118house",
            version="test-only:task",
        ),
        ComponentKind.TOOL_SURFACE: ComponentIdentity(
            kind=ComponentKind.TOOL_SURFACE, name="ours", version="test-only:surface"
        ),
    }
    testing, request, *_ = _trusted_production_setup(
        authority_root / "qualification",
        component_identities=components,
    )
    request = request.model_copy(
        update={
            "purpose": AdmissionPurpose.CONFIRMATORY_EVALUATION,
            "execution_mode": ExecutionMode.PRODUCTION,
            "output_namespace": "lab/runs/test-only-confirmatory-composition",
            "external_interaction": True,
            "experiment_spec_hash": spec_ref.sha256,
            "spec_committed": True,
            "repository_clean": True,
            "input_artifacts": stage.exact_sorted(),
            "run_id": "test-only-confirmatory-composition",
        }
    )
    external = authority_root / "test-only-signed-authority"
    external.mkdir()
    request_path = external / "admission-request-v1.json"
    request_payload = canonical_json_bytes(request)
    request_path.write_bytes(request_payload)
    request_ref = _ref(request_path.name, request_payload)

    # This deterministic key exists only inside the hermetic test fixture.  It is never
    # described or persisted as external reviewer evidence.
    root_private = Ed25519PrivateKey.from_private_bytes(b"\x09" * 32)
    root_public = root_private.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    unsigned = ProductionAuthorityBundle(
        registry_root=str(testing.registry.root.resolve()),
        repository_root=str(repo.resolve()),
        repository_head=_git(repo, "rev-parse", "HEAD"),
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
    bundle_path = external / "bundle.json"
    key_path = external / "root.pub"
    bundle_path.write_bytes(canonical_json_bytes(bundle))
    key_path.write_text(root_public.hex() + "\n", encoding="ascii")
    monkeypatch.setattr(production_authority, "DEFAULT_BUNDLE_PATH", bundle_path)
    monkeypatch.setattr(production_authority, "DEFAULT_ROOT_KEY_PATH", key_path)
    monkeypatch.setattr(production_authority, "DEFAULT_REQUEST_PATH", request_path)
    monkeypatch.setattr(production_authority, "_utc_now", lambda: "2026-07-14T14:00:04Z")
    monkeypatch.setattr(admission, "_utc_now", lambda: "2026-07-14T14:00:04Z")
    controller = AdmissionController.from_signed_authority(
        expected_root_public_key_sha256=sha256_bytes(root_public)
    )
    return controller, controller.authorize(request)


def build_confirmatory_composition_fixture(
    tmp_path: Path, monkeypatch
) -> ConfirmatoryCompositionFixture:
    prompt_payload = _prompt_payload()
    dataset_payload = _dataset_snapshot()
    authority_tmp = tmp_path / "git-authority"
    authority_tmp.mkdir()
    repo, spec, governing, promotion_commit, _promoted = _promotion_fixture(
        authority_tmp,
        monkeypatch,
        prompt_payload=prompt_payload,
        dataset_snapshot_payload=dataset_payload,
    )
    promotion = _authenticate_promotion(repo, spec, governing, promotion_commit)
    binding = _binding()
    schedule_payload = (repo / spec.randomization.schedule.path).read_bytes()
    plan = compile_round6_plan(
        spec,
        schedule_payload=schedule_payload,
        authority=governing,
        base_model_id=BASE_MODEL_ID,
        adapter_binding=binding,
        repo=repo,
        promoted_authority=promotion,
        expected_root_public_key_sha256=promotion.expected_root_public_key_sha256,
    )
    promoted = promotion.authority
    environment = resolve_execution_environment(
        repo,
        spec=spec,
        authority=governing,
        adapter_binding=binding,
        source_snapshot=ArtifactRef(
            uri=spec.population.dataset_snapshot.path,
            sha256=spec.population.dataset_snapshot.sha256,
            size_bytes=spec.population.dataset_snapshot.size_bytes,
            media_type="application/x-ndjson",
        ),
        base_model=_external(
            "base_model_weights",
            spec.base_model_id,
            promoted.base_model_identity_sha256,
            promoted.base_model_evidence,
        ),
        backend_service=_external(
            "backend_service",
            spec.backend_id,
            promoted.backend_service_identity_sha256,
            promoted.backend_service_evidence,
        ),
        database_schema=_external(
            "database_schema",
            spec.database_schema_id,
            promoted.database_schema_identity_sha256,
            promoted.database_schema_evidence,
        ),
        renderer_name=spec.decoding.renderer_name,
        resolved_stop_sequences=spec.decoding.stop_sequences,
        promoted_authority=promotion,
        expected_root_public_key_sha256=promotion.expected_root_public_key_sha256,
    )
    envelopes = compile_request_envelopes(
        spec,
        schedule_payload=schedule_payload,
        prompt_inventory_payload=prompt_payload,
        compiled_plan=plan,
        adapter_binding=binding,
        execution_environment=environment,
        repo=repo,
        authority=governing,
        promoted_authority=promotion,
        expected_root_public_key_sha256=promotion.expected_root_public_key_sha256,
    )
    request_values = {
        "schema_version": "round6-confirmatory-expected-requests/v2",
        "experiment_spec_sha256": spec.digest(),
        "execution_environment_sha256": environment.closure_sha256,
        "request_envelopes": envelopes,
    }
    request_authority = ConfirmatoryExpectedRequests(
        **request_values, authority_digest=sha256_digest(request_values)
    )
    spec_payload = _git_bytes(
        repo, governing.governing_spec_commit_sha, governing.governing_spec_path
    )
    promotion_payload = _git_bytes(repo, promotion_commit, promotion.promotion_authority_path)
    promotion_receipt_payload = _git_bytes(repo, promotion_commit, promotion.verifier_receipt_path)
    plan_payload = canonical_json_bytes(plan)
    binding_payload = canonical_json_bytes(binding)
    environment_payload = canonical_json_bytes(environment)
    request_payload = canonical_json_bytes(request_authority)
    inventory_payload = b"instances"
    roles = {
        "governing_spec": _ref(governing.governing_spec_path, spec_payload),
        "schedule": _ref(spec.randomization.schedule.path, schedule_payload),
        "instance_inventory": _ref(spec.population.instance_inventory.path, inventory_payload),
        "dataset_snapshot": _ref(spec.population.dataset_snapshot.path, dataset_payload),
        "compiled_plan": _ref("authorities/compiled-plan.json", plan_payload),
        "adapter_binding": _ref("authorities/adapter-binding.json", binding_payload),
        "execution_environment": _ref(
            "authorities/execution-environment.json", environment_payload
        ),
        "grader": _ref("authorities/grader.json", b"grader"),
        "grounding": _ref("authorities/grounding.json", b"grounding"),
        "health": _ref("authorities/health.json", b"health"),
        "replay": _ref("authorities/replay.json", b"replay"),
        "promotion_authority": _ref(promotion.promotion_authority_path, promotion_payload),
        "promotion_verifier_receipt": _ref(
            promotion.verifier_receipt_path, promotion_receipt_payload
        ),
        "request_authority": _ref("authorities/request-authority.json", request_payload),
        "prompt_inventory": _ref(spec.population.prompt_inventory.path, prompt_payload),
    }

    smoke_sources = _smoke_sources()
    smoke_audit = SimpleNamespace(
        audit_sha256="3" * 64,
        terminal_ended_at="2026-07-14T14:00:03Z",
    )
    smoke_registry = SimpleNamespace(digest=lambda: "4" * 64)
    smoke_ledger = SimpleNamespace(digest=lambda: "5" * 64)
    smoke_checkpoint = {"checkpoint": "smoke"}
    smoke_receipt = SimpleNamespace(receipt_sha256="6" * 64)
    smoke_bundle = SimpleNamespace(bundle_digest="7" * 64)
    closure_payload = _smoke_closure_manifest_payload(
        stage_artifacts=smoke_sources,
        registry_sha256=smoke_registry.digest(),
        ledger_sha256=smoke_ledger.digest(),
        journal_checkpoint_sha256=sha256_digest(smoke_checkpoint),
        execution_receipt_sha256=smoke_receipt.receipt_sha256,
        artifact_bundle_sha256=smoke_bundle.bundle_digest,
        audit=smoke_audit,
        admission_digest="8" * 64,
    )
    closure_ref = _ref("authorities/prior-smoke-closure.json", closure_payload)
    roles["prior_smoke_closure"] = closure_ref
    provisional = Round6StageArtifacts(
        **roles,
        role_manifest=_ref("authorities/role-manifest.json", b"placeholder"),
    )
    role_manifest_payload = provisional.role_manifest_payload()
    stage = replace(
        provisional,
        role_manifest=_ref("authorities/role-manifest.json", role_manifest_payload),
    )

    (repo / ".gitignore").write_text("lab/runs/\n", encoding="utf-8")
    _git(repo, "add", ".gitignore")
    fixed_env = {
        **os.environ,
        "GIT_AUTHOR_DATE": "2026-07-14T13:30:00+00:00",
        "GIT_COMMITTER_DATE": "2026-07-14T13:30:00+00:00",
    }
    _git(repo, "commit", "-m", "test-only admission output ignore", env=fixed_env)
    controller, decision = _signed_controller(
        authority_root=tmp_path / "signed-admission",
        repo=repo,
        stage=stage,
        spec_ref=stage.governing_spec,
        binding=binding,
        monkeypatch=monkeypatch,
    )

    expected = request_authority.expected_requests
    expected_hash = expected_request_set_sha256(expected)
    registry = ExperimentRegistryStart(
        experiment_id="test-only-confirmatory-composition",
        experiment_spec_sha256=spec.digest(),
        execution_environment_sha256=environment.closure_sha256,
        governing_spec_commit_sha=governing.governing_spec_commit_sha,
        governing_commit_timestamp=governing.governing_commit_timestamp,
        authenticated_spec_authority_sha256=sha256_digest(governing),
        promotion_commit_sha=promotion.promotion_commit_sha,
        promotion_commit_timestamp=promotion.promotion_commit_timestamp,
        promotion_authentication_sha256=promotion.authentication_sha256,
        created_at="2026-07-14T14:00:01Z",
        expected_request_count=381,
        expected_request_set_sha256=expected_hash,
    )
    admission_ref = _materialized_ref("confirmatory-admission", decision)
    governing_ref = _materialized_ref("authenticated-spec-authority", governing)
    promotion_ref = _materialized_ref("authenticated-promotion-authority", promotion)
    start_values = {
        "adapter_binding": stage.adapter_binding,
        "admission_decision": admission_ref,
        "compiled_plan": stage.compiled_plan,
        "experiment_spec": stage.governing_spec,
        "execution_environment": stage.execution_environment,
        "grader": stage.grader,
        "grounding": stage.grounding,
        "health": stage.health,
        "promotion_authority": promotion_ref,
        "replay": stage.replay,
        "schedule": stage.schedule,
        "source_snapshot": stage.dataset_snapshot,
        "spec_authority": governing_ref,
    }
    run_start = RunStart(
        run_id="test-only-confirmatory-composition",
        experiment_id=registry.experiment_id,
        experiment_spec_sha256=registry.experiment_spec_sha256,
        execution_environment_sha256=registry.execution_environment_sha256,
        authenticated_spec_authority_sha256=registry.authenticated_spec_authority_sha256,
        promotion_authentication_sha256=registry.promotion_authentication_sha256,
        registry_start_sha256=registry.digest(),
        created_at="2026-07-14T14:00:05Z",
        expected_request_count=381,
        expected_request_set_sha256=expected_hash,
        authority_refs=tuple(
            NamedAuthorityRef(name=name, artifact=start_values[name])
            for name in _REQUIRED_START_AUTHORITIES
        ),
    )
    smoke_closure = SimpleNamespace(
        spec=spec,
        governing_authority=governing,
        promotion_authority=promotion,
        smoke_authority=SimpleNamespace(),
        semantic_canary_receipt=SimpleNamespace(),
        prompt_payload=b"smoke prompt",
        gold_payload=b"{}",
        registry=smoke_registry,
        instance_inventory_payload=inventory_payload,
        ledgers=(smoke_ledger,),
        journal_payload=b"smoke journal",
        journal_checkpoint=smoke_checkpoint,
        execution_receipt=smoke_receipt,
        artifact_bundle=smoke_bundle,
        u5_root_payload=b"u5 root",
        u5_bundle_payload=b"u5 bundle",
        audit=smoke_audit,
        admission_digest="8" * 64,
        source_artifacts=smoke_sources,
        closure_artifact=closure_ref,
    )
    return ConfirmatoryCompositionFixture(
        call_kwargs={
            "stage_artifacts": stage,
            "role_manifest_payload": role_manifest_payload,
            "request_authority_payload": request_payload,
            "compiled_plan_payload": plan_payload,
            "adapter_binding_payload": binding_payload,
            "execution_environment_payload": environment_payload,
            "schedule_payload": schedule_payload,
            "prompt_inventory_payload": prompt_payload,
            "instance_inventory_payload": inventory_payload,
            "dataset_snapshot_payload": dataset_payload,
            "smoke_source_closure": smoke_closure,
            "governing_spec_commit_sha": governing.governing_spec_commit_sha,
            "governing_spec_path": governing.governing_spec_path,
            "promotion_commit_sha": promotion.promotion_commit_sha,
            "promotion_authority_path": promotion.promotion_authority_path,
            "promotion_verifier_receipt_path": promotion.verifier_receipt_path,
            "registry_start": registry,
            "run_start": run_start,
            "admission_controller": controller,
            "admission_decision": decision,
        },
        expected_request_authority=request_authority,
    )


__all__ = ["ConfirmatoryCompositionFixture", "build_confirmatory_composition_fixture"]
