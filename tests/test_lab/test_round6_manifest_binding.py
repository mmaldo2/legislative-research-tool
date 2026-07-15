"""Must-fire tests for manifest binding of Round-6 execution authority."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

pytest.skip(
    "pre-U7r2 draft manifest fixture; active manifest and authority binding is covered "
    "by the v2 executor, production-driver, and row-verification tests",
    allow_module_level=True,
)

from lab.manifest import RunManifest
from lab.qualification import production_authority
from lab.qualification.admission import AdmissionController
from lab.qualification.canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from lab.qualification.experiment_spec import (
    ExecutionEnvironmentClosure,
    ExternalRuntimeBinding,
)
from lab.qualification.models import ArtifactRef, ExecutionMode
from lab.qualification.production_authority import ProductionAuthorityBundle, signing_payload
from lab.qualification.round6_execution import (
    ExecutionValidationReceipt,
    ExpectedRequestEnvelope,
    ExperimentAttemptRegistry,
    ExperimentRegistryStart,
    RunLedger,
    RunStart,
    append_event_journal,
    create_event_journal,
    event_journal_path,
    validate_round6_execution,
)
from tests.test_lab.test_qualification_admission import (
    EVIDENCE_AT,
    EXPIRES_AT,
    NOW,
    _private_key,
    _public_key_bytes,
    _trusted_production_setup,
)
from tests.test_lab.test_qualification_round6_execution import (
    _aborted_ledger as _fixture_aborted_ledger,
)
from tests.test_lab.test_qualification_round6_execution import (
    _expected,
    _registry,
    _registry_start,
)
from tests.test_lab.test_qualification_round6_execution import (
    _success_ledger as _fixture_success_ledger,
)

RUN_ID = "r6-qualified"
SPEC_BYTES = (
    canonical_json_bytes(
        {
            "qualification_state": "promoted",
            "round6_execution_authorized": True,
            "schema_version": "round6-experiment-contract/promoted-test-v1",
        }
    )
    + b"\n"
)
SPEC_SHA256 = sha256_bytes(SPEC_BYTES)


def _canonical_file_bytes(model: object) -> bytes:
    return canonical_json_bytes(model) + b"\n"


def _noncanonical_file_bytes(model: object) -> bytes:
    payload = model.model_dump(mode="json")  # type: ignore[union-attr]
    return (json.dumps(payload, indent=1, sort_keys=False) + "\n").encode()


def _ref(name: str, payload: bytes) -> ArtifactRef:
    return ArtifactRef(
        uri=f"cas://round6-manifest-test/{name}",
        sha256=sha256_bytes(payload),
        size_bytes=len(payload),
        media_type="application/json",
    )


def _write(path: Path, payload: bytes) -> Path:
    path.write_bytes(payload)
    return path


def _external_runtime(kind: str, logical_id: str, marker: str) -> ExternalRuntimeBinding:
    return ExternalRuntimeBinding(
        kind=kind,
        logical_id=logical_id,
        immutable_identity_sha256=marker * 64,
        evidence=ArtifactRef(
            uri=f"runtime/{kind}.json",
            sha256=marker * 64,
            size_bytes=1,
        ),
        observed_at="2026-07-13T11:59:00Z",
    )


def _environment(**updates: object) -> ExecutionEnvironmentClosure:
    values = {
        "schema_version": "round6-execution-environment/u7r2",
        "experiment_spec_sha256": SPEC_SHA256,
        "governing_spec_commit_sha": "1" * 40,
        "governing_repository_tree_sha": "2" * 40,
        "executing_head_sha": "3" * 40,
        "executing_tree_sha": "4" * 40,
        "implementation_commit_sha": "5" * 40,
        "runtime_dependency_set_sha256": "6" * 64,
        "u7_runtime_dependency_set_sha256": None,
        "promotion_authority_sha256": None,
        "python_runtime": "CPython-3.12.0|win32|AMD64",
        "source_snapshot": ArtifactRef(
            uri="runtime/source-snapshot.bin",
            sha256="7" * 64,
            size_bytes=1,
        ),
        "base_model": _external_runtime("base_model_weights", "base", "8"),
        "backend_service": _external_runtime("backend_service", "backend", "9"),
        "database_schema": _external_runtime("database_schema", "database", "a"),
        "renderer_name": "qwen3_5_disable_thinking",
        "resolved_stop_sequences": (248046,),
        "adapter_binding_sha256": "b" * 64,
        "verified_at": "2026-07-13T12:00:00Z",
    }
    values.update(updates)
    return ExecutionEnvironmentClosure(**values, closure_sha256=sha256_digest(values))


def _run_start(
    registry_start: ExperimentRegistryStart,
    *,
    run_id: str = RUN_ID,
    created_at: str = "2026-07-13T12:00:01Z",
    predecessor_run_id: str | None = None,
    predecessor_terminal_sha256: str | None = None,
    successor_authority: ArtifactRef | None = None,
) -> RunStart:
    authorities = tuple(
        {
            "name": name,
            "artifact": ArtifactRef(
                uri=f"authority/{name}.json",
                sha256=marker * 64,
                size_bytes=1,
            ),
        }
        for name, marker in (
            ("adapter_binding", "1"),
            ("admission_decision", "2"),
            ("compiled_plan", "3"),
            ("experiment_spec", "4"),
            ("execution_environment", "5"),
            ("grader", "6"),
            ("grounding", "7"),
            ("health", "8"),
            ("replay", "9"),
            ("schedule", "a"),
        )
    )
    return RunStart(
        run_id=run_id,
        experiment_id=registry_start.experiment_id,
        experiment_spec_sha256=registry_start.experiment_spec_sha256,
        execution_environment_sha256=registry_start.execution_environment_sha256,
        registry_start_sha256=registry_start.digest(),
        created_at=created_at,
        expected_request_count=registry_start.expected_request_count,
        expected_request_set_sha256=registry_start.expected_request_set_sha256,
        authority_refs=authorities,
        predecessor_run_id=predecessor_run_id,
        predecessor_terminal_sha256=predecessor_terminal_sha256,
        successor_authority=successor_authority,
    )


def _success_ledger(*args, **kwargs) -> RunLedger:
    with patch("tests.test_lab.test_qualification_round6_execution._run_start", _run_start):
        return _fixture_success_ledger(*args, **kwargs)


def _aborted_ledger(*args, **kwargs) -> RunLedger:
    with patch("tests.test_lab.test_qualification_round6_execution._run_start", _run_start):
        return _fixture_aborted_ledger(*args, **kwargs)


def _starts(
    *,
    environment: ExecutionEnvironmentClosure | None = None,
    registry: ExperimentRegistryStart | None = None,
    run_start: RunStart | None = None,
) -> tuple[ExperimentRegistryStart, RunStart]:
    environment = environment or _environment()
    registry = registry or _registry_start(_expected()).model_copy(
        update={
            "experiment_spec_sha256": SPEC_SHA256,
            "execution_environment_sha256": environment.closure_sha256,
        }
    )
    run_start = run_start or _run_start(registry, run_id=RUN_ID)
    return registry, run_start


def _signed_controller(
    authority_root: Path,
    input_artifacts: tuple[ArtifactRef, ...],
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[AdmissionController, object]:
    testing, request, *_ = _trusted_production_setup(authority_root)
    repository = authority_root / "repository"
    repository.mkdir()
    spec = repository / "experiment-spec.json"
    spec.write_bytes(SPEC_BYTES)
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
        uri=spec.name,
        sha256=SPEC_SHA256,
        size_bytes=len(SPEC_BYTES),
    )
    admitted = tuple(
        sorted(
            (*input_artifacts, spec_ref),
            key=lambda item: (item.uri, item.sha256, item.size_bytes, item.media_type),
        )
    )
    request = request.model_copy(
        update={
            "experiment_spec_hash": SPEC_SHA256,
            "input_artifacts": admitted,
        }
    )
    authority_dir = authority_root / "external-authority"
    authority_dir.mkdir()
    request_path = authority_dir / "admission-request-v1.json"
    request_payload = canonical_json_bytes(request)
    request_path.write_bytes(request_payload)
    request_ref = ArtifactRef(
        uri=request_path.name,
        sha256=sha256_bytes(request_payload),
        size_bytes=len(request_payload),
    )
    root_private = _private_key("round6 manifest binding authority root")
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
    public_key = _public_key_bytes(root_private)
    key_path.write_text(public_key.hex() + "\n", encoding="ascii")
    monkeypatch.setattr(production_authority, "DEFAULT_BUNDLE_PATH", bundle_path)
    monkeypatch.setattr(production_authority, "DEFAULT_ROOT_KEY_PATH", key_path)
    monkeypatch.setattr(production_authority, "DEFAULT_REQUEST_PATH", request_path)
    monkeypatch.setattr(production_authority, "_utc_now", lambda: NOW)
    return (
        AdmissionController.from_signed_authority(
            expected_root_public_key_sha256=sha256_bytes(public_key)
        ),
        request,
    )


def _start_files(
    runs_dir: Path,
    *,
    environment: ExecutionEnvironmentClosure | None = None,
    registry: ExperimentRegistryStart | None = None,
    run_start: RunStart | None = None,
    registry_payload: bytes | None = None,
    run_payload: bytes | None = None,
) -> tuple[Path, Path, ExperimentRegistryStart, RunStart, bytes, bytes]:
    registry, run_start = _starts(environment=environment, registry=registry, run_start=run_start)
    registry_payload = registry_payload or _canonical_file_bytes(registry)
    run_payload = run_payload or _canonical_file_bytes(run_start)
    registry_path = _write(runs_dir / "round6-registry-start.json", registry_payload)
    run_path = _write(runs_dir / "round6-run-start.json", run_payload)
    return registry_path, run_path, registry, run_start, registry_payload, run_payload


def _environment_file(
    runs_dir: Path,
    *,
    environment: ExecutionEnvironmentClosure | None = None,
    payload: bytes | None = None,
) -> tuple[Path, ExecutionEnvironmentClosure, bytes]:
    environment = environment or _environment()
    payload = payload or _canonical_file_bytes(environment)
    return (
        _write(runs_dir / "round6-execution-environment.json", payload),
        environment,
        payload,
    )


def _admitted_manifest(
    runs_dir: Path,
    admitted: tuple[tuple[str, bytes], ...],
    monkeypatch: pytest.MonkeyPatch,
) -> RunManifest:
    refs = tuple(
        sorted((_ref(name, payload) for name, payload in admitted), key=lambda item: item.uri)
    )
    controller, request = _signed_controller(runs_dir / "admission-authority", refs, monkeypatch)
    decision = controller.authorize(request)
    manifest = RunManifest(run_id=RUN_ID, params={}, rollout_seed=8675309)
    manifest.bind_admission(controller, decision, runs_dir)
    return manifest


def _prepared_pre_request(
    runs_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    admitted_payloads: tuple[tuple[str, bytes], ...] | None = None,
) -> tuple[
    RunManifest,
    Path,
    Path,
    Path,
    ExperimentRegistryStart,
    RunStart,
    ExecutionEnvironmentClosure,
]:
    environment = _environment()
    registry_path, run_path, registry, run_start, registry_payload, run_payload = _start_files(
        runs_dir, environment=environment
    )
    environment_path, _, environment_payload = _environment_file(runs_dir, environment=environment)
    admitted_payloads = admitted_payloads or (
        ("registry-start", registry_payload),
        ("run-start", run_payload),
        ("execution-environment", environment_payload),
    )
    manifest = _admitted_manifest(runs_dir, admitted_payloads, monkeypatch)
    return (
        manifest,
        registry_path,
        run_path,
        environment_path,
        registry,
        run_start,
        environment,
    )


def _bind_pre_request(runs_dir: Path, monkeypatch: pytest.MonkeyPatch):
    manifest, registry_path, run_path, environment_path, registry, run_start, _ = (
        _prepared_pre_request(runs_dir, monkeypatch)
    )
    manifest.bind_round6_pre_request_authority(registry_path, run_path, environment_path, runs_dir)
    return manifest, registry, run_start


def _closure_files(
    runs_dir: Path,
    registry_start: ExperimentRegistryStart,
    *,
    ledger: RunLedger | None = None,
    ledgers: tuple[RunLedger, ...] | None = None,
    registry: ExperimentAttemptRegistry | None = None,
    receipt: ExecutionValidationReceipt | None = None,
    expected: tuple[ExpectedRequestEnvelope, ...] | None = None,
) -> tuple[
    Path,
    tuple[Path, ...],
    tuple[Path, ...],
    Path,
    tuple[ExpectedRequestEnvelope, ...],
]:
    expected = expected or _expected()
    if ledger is not None and ledgers is not None:
        raise ValueError("use ledger or ledgers, not both")
    ledgers = ledgers or ((ledger,) if ledger is not None else None)
    ledgers = ledgers or (_success_ledger(registry_start, run_id=RUN_ID),)
    registry = registry or _registry(registry_start, ledgers)
    receipt = receipt or validate_round6_execution(registry, ledgers, expected)
    registry_path = _write(
        runs_dir / "round6-attempt-registry.json", _canonical_file_bytes(registry)
    )
    ledger_paths = tuple(
        _write(
            runs_dir / f"round6-run-ledger-{index}.json",
            _canonical_file_bytes(item),
        )
        for index, item in enumerate(ledgers)
    )
    journal_paths = []
    for item in ledgers:
        journal_path = event_journal_path(runs_dir, item.start)
        checkpoint = create_event_journal(journal_path, item.start)
        for event in item.events:
            checkpoint = append_event_journal(journal_path, event, checkpoint)
        journal_paths.append(journal_path)
    receipt_path = _write(
        runs_dir / "round6-execution-receipt.json", _canonical_file_bytes(receipt)
    )
    return registry_path, ledger_paths, tuple(journal_paths), receipt_path, expected


def test_pre_request_binding_requires_retained_production_admission(tmp_path: Path) -> None:
    environment = _environment()
    registry_path, run_path, *_ = _start_files(tmp_path, environment=environment)
    environment_path, *_ = _environment_file(tmp_path, environment=environment)
    manifest = RunManifest(run_id=RUN_ID, params={}, rollout_seed=1)
    manifest.bind_qualification_authority(
        execution_mode=ExecutionMode.PRODUCTION,
        qualification_record_hashes={"task:test@v1": "1" * 64},
        experiment_spec_hash=SPEC_SHA256,
        resolved_qualification_closure_hash="2" * 64,
        runs_dir=tmp_path,
    )

    with pytest.raises(RuntimeError, match="lacks retained admission"):
        manifest.bind_round6_pre_request_authority(
            registry_path, run_path, environment_path, tmp_path
        )


@pytest.mark.parametrize("missing", ["registry", "run-start", "environment"])
def test_pre_request_binding_requires_all_exact_admitted_inputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    environment = _environment()
    registry_path, run_path, _, _, registry_payload, run_payload = _start_files(
        tmp_path, environment=environment
    )
    environment_path, _, environment_payload = _environment_file(tmp_path, environment=environment)
    all_inputs = {
        "registry": ("registry-start", registry_payload),
        "run-start": ("run-start", run_payload),
        "environment": ("execution-environment", environment_payload),
    }
    admitted = tuple(value for name, value in all_inputs.items() if name != missing)
    manifest = _admitted_manifest(tmp_path, admitted, monkeypatch)

    with pytest.raises(RuntimeError, match="was not retained by production admission"):
        manifest.bind_round6_pre_request_authority(
            registry_path, run_path, environment_path, tmp_path
        )


@pytest.mark.parametrize("target", ["registry", "run-start", "environment"])
def test_pre_request_binding_rejects_bytes_changed_after_admission(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    environment = _environment()
    registry_path, run_path, registry, run_start, registry_payload, run_payload = _start_files(
        tmp_path, environment=environment
    )
    environment_path, _, environment_payload = _environment_file(tmp_path, environment=environment)
    manifest = _admitted_manifest(
        tmp_path,
        (
            ("registry-start", registry_payload),
            ("run-start", run_payload),
            ("execution-environment", environment_payload),
        ),
        monkeypatch,
    )
    if target == "environment":
        environment_path.write_bytes(
            _canonical_file_bytes(_environment(python_runtime="CPython-3.13|win32|AMD64"))
        )
    elif target == "run-start":
        moved_run = run_start.model_copy(update={"created_at": "2026-07-13T12:00:02Z"})
        run_path.write_bytes(_canonical_file_bytes(moved_run))
    else:
        moved_registry = registry.model_copy(update={"created_at": "2026-07-13T11:59:59Z"})
        moved_run = _run_start(moved_registry, run_id=RUN_ID)
        registry_path.write_bytes(_canonical_file_bytes(moved_registry))
        run_path.write_bytes(_canonical_file_bytes(moved_run))

    match = (
        "differs from the manifest or spec"
        if target == "environment"
        else "was not retained by production admission"
    )
    with pytest.raises(RuntimeError, match=match):
        manifest.bind_round6_pre_request_authority(
            registry_path, run_path, environment_path, tmp_path
        )


@pytest.mark.parametrize("target", ["registry", "run-start", "environment"])
def test_pre_request_binding_rejects_noncanonical_start_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    environment = _environment()
    registry, run_start = _starts(environment=environment)
    registry_payload = (
        _noncanonical_file_bytes(registry)
        if target == "registry"
        else _canonical_file_bytes(registry)
    )
    run_payload = (
        _noncanonical_file_bytes(run_start)
        if target == "run-start"
        else _canonical_file_bytes(run_start)
    )
    registry_path, run_path, *_ = _start_files(
        tmp_path,
        environment=environment,
        registry=registry,
        run_start=run_start,
        registry_payload=registry_payload,
        run_payload=run_payload,
    )
    environment_payload = (
        _noncanonical_file_bytes(environment)
        if target == "environment"
        else _canonical_file_bytes(environment)
    )
    environment_path, *_ = _environment_file(
        tmp_path, environment=environment, payload=environment_payload
    )
    manifest = _admitted_manifest(
        tmp_path,
        (
            ("registry-start", registry_payload),
            ("run-start", run_payload),
            ("execution-environment", environment_payload),
        ),
        monkeypatch,
    )

    with pytest.raises(ValueError, match="not canonical JSON"):
        manifest.bind_round6_pre_request_authority(
            registry_path, run_path, environment_path, tmp_path
        )


@pytest.mark.parametrize("mutation", ["wrong-run", "wrong-spec", "wrong-request-set"])
def test_pre_request_binding_rejects_wrong_run_spec_or_request_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mutation: str
) -> None:
    environment = _environment()
    registry, run_start = _starts(environment=environment)
    if mutation == "wrong-run":
        run_start = run_start.model_copy(update={"run_id": "another-run"})
    elif mutation == "wrong-spec":
        registry = registry.model_copy(update={"experiment_spec_sha256": "9" * 64})
        run_start = _run_start(registry, run_id=RUN_ID)
    else:
        run_start = run_start.model_copy(update={"expected_request_set_sha256": "9" * 64})
    registry_payload = _canonical_file_bytes(registry)
    run_payload = _canonical_file_bytes(run_start)
    registry_path, run_path, *_ = _start_files(
        tmp_path,
        environment=environment,
        registry=registry,
        run_start=run_start,
        registry_payload=registry_payload,
        run_payload=run_payload,
    )
    environment_path, _, environment_payload = _environment_file(tmp_path, environment=environment)
    manifest = _admitted_manifest(
        tmp_path,
        (
            ("registry-start", registry_payload),
            ("run-start", run_payload),
            ("execution-environment", environment_payload),
        ),
        monkeypatch,
    )

    with pytest.raises(RuntimeError, match="differs from the manifest or spec"):
        manifest.bind_round6_pre_request_authority(
            registry_path, run_path, environment_path, tmp_path
        )


@pytest.mark.parametrize("boundary", ["spend", "row"])
def test_pre_request_authority_cannot_be_reconstructed_after_spend_or_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, boundary: str
) -> None:
    manifest, registry_path, run_path, environment_path, *_ = _prepared_pre_request(
        tmp_path, monkeypatch
    )
    if boundary == "spend":
        (tmp_path / "spend_r6.jsonl").write_text('{"reserved":1}\n', encoding="utf-8")
        match = "spend reservation"
    else:
        manifest.cell_files.append("observed-row.jsonl")
        match = "persisted row"

    with pytest.raises(RuntimeError, match=match):
        manifest.bind_round6_pre_request_authority(
            registry_path, run_path, environment_path, tmp_path
        )


def test_pre_request_start_cannot_move_even_when_reconstructed_bytes_are_identical(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    environment = _environment()
    registry_path, run_path, _, _, registry_payload, run_payload = _start_files(
        tmp_path, environment=environment
    )
    environment_path, _, environment_payload = _environment_file(tmp_path, environment=environment)
    reconstructed = _write(tmp_path / "reconstructed-run-start.json", run_payload)
    manifest = _admitted_manifest(
        tmp_path,
        (
            ("registry-start", registry_payload),
            ("run-start", run_payload),
            ("reconstructed-run-start", run_payload),
            ("execution-environment", environment_payload),
        ),
        monkeypatch,
    )
    manifest.bind_round6_pre_request_authority(registry_path, run_path, environment_path, tmp_path)

    with pytest.raises(RuntimeError, match="authority moved"):
        manifest.bind_round6_pre_request_authority(
            registry_path, reconstructed, environment_path, tmp_path
        )


def test_pre_request_environment_cannot_move_even_with_identical_admitted_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (
        manifest,
        registry_path,
        run_path,
        environment_path,
        _,
        _,
        environment,
    ) = _prepared_pre_request(tmp_path, monkeypatch)
    environment_payload = _canonical_file_bytes(environment)
    reconstructed = _write(tmp_path / "reconstructed-environment.json", environment_payload)
    manifest.bind_round6_pre_request_authority(registry_path, run_path, environment_path, tmp_path)

    with pytest.raises(RuntimeError, match="authority moved"):
        manifest.bind_round6_pre_request_authority(registry_path, run_path, reconstructed, tmp_path)


def test_execution_closure_rejects_environment_moved_after_pre_request_binding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest, registry_start, _ = _bind_pre_request(tmp_path, monkeypatch)
    registry_path, ledger_paths, journal_paths, receipt_path, expected = _closure_files(
        tmp_path, registry_start
    )
    environment_path = tmp_path / manifest.round6_execution_environment_file
    environment_path.write_bytes(
        _canonical_file_bytes(_environment(python_runtime="CPython-3.13|win32|AMD64"))
    )

    with pytest.raises(RuntimeError, match="environment moved after pre-request binding"):
        manifest.bind_round6_execution_closure(
            registry_path,
            ledger_paths,
            journal_paths,
            receipt_path,
            expected,
            tmp_path,
        )


@pytest.mark.parametrize("projection", ["missing", "duplicate"])
def test_execution_closure_rejects_incomplete_or_caller_selected_ledger_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, projection: str
) -> None:
    manifest, registry_start, _ = _bind_pre_request(tmp_path, monkeypatch)
    registry_path, ledger_paths, journal_paths, receipt_path, expected = _closure_files(
        tmp_path, registry_start
    )
    selected = () if projection == "missing" else (ledger_paths[0], ledger_paths[0])
    match = "must live beside|caller-selected ledger projection"

    with pytest.raises(ValueError, match=match):
        manifest.bind_round6_execution_closure(
            registry_path,
            selected,
            journal_paths,
            receipt_path,
            expected,
            tmp_path,
        )


def test_execution_closure_rejects_wrong_compiler_request_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest, registry_start, _ = _bind_pre_request(tmp_path, monkeypatch)
    registry_path, ledger_paths, journal_paths, receipt_path, expected = _closure_files(
        tmp_path, registry_start
    )
    substituted = expected[:-1]

    with pytest.raises(ValueError, match="compiler request population"):
        manifest.bind_round6_execution_closure(
            registry_path,
            ledger_paths,
            journal_paths,
            receipt_path,
            substituted,
            tmp_path,
        )


def test_execution_closure_rejects_run_different_from_pre_request_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest, registry_start, _ = _bind_pre_request(tmp_path, monkeypatch)
    expected = _expected()
    other_ledger = _success_ledger(registry_start, run_id="another-run")
    other_registry = _registry(registry_start, (other_ledger,))
    other_receipt = validate_round6_execution(other_registry, (other_ledger,), expected)
    registry_path, ledger_paths, journal_paths, receipt_path, _ = _closure_files(
        tmp_path,
        registry_start,
        ledger=other_ledger,
        registry=other_registry,
        receipt=other_receipt,
        expected=expected,
    )

    with pytest.raises(RuntimeError, match="differs from pre-request authority"):
        manifest.bind_round6_execution_closure(
            registry_path,
            ledger_paths,
            journal_paths,
            receipt_path,
            expected,
            tmp_path,
        )


@pytest.mark.parametrize("target", ["registry", "ledger", "receipt"])
def test_execution_closure_rejects_noncanonical_member_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    manifest, registry_start, _ = _bind_pre_request(tmp_path, monkeypatch)
    registry_path, ledger_paths, journal_paths, receipt_path, expected = _closure_files(
        tmp_path, registry_start
    )
    target_path = {
        "registry": registry_path,
        "ledger": ledger_paths[0],
        "receipt": receipt_path,
    }[target]
    model = {
        "registry": ExperimentAttemptRegistry,
        "ledger": RunLedger,
        "receipt": ExecutionValidationReceipt,
    }[target].model_validate_json(target_path.read_bytes())
    target_path.write_bytes(_noncanonical_file_bytes(model))

    with pytest.raises(ValueError, match="noncanonical JSON"):
        manifest.bind_round6_execution_closure(
            registry_path,
            ledger_paths,
            journal_paths,
            receipt_path,
            expected,
            tmp_path,
        )


def test_execution_closure_rejects_valid_but_mismatched_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest, registry_start, _ = _bind_pre_request(tmp_path, monkeypatch)
    expected = _expected()
    ledger = _success_ledger(registry_start, run_id=RUN_ID)
    registry = _registry(registry_start, (ledger,))
    receipt = validate_round6_execution(registry, (ledger,), expected)
    base = receipt.model_dump(mode="json", exclude={"receipt_sha256"})
    base["run_id"] = "another-run"
    mismatched = ExecutionValidationReceipt(**base, receipt_sha256=sha256_digest(base))
    registry_path, ledger_paths, journal_paths, receipt_path, _ = _closure_files(
        tmp_path,
        registry_start,
        ledger=ledger,
        registry=registry,
        receipt=mismatched,
        expected=expected,
    )

    with pytest.raises(RuntimeError, match="receipt differs from the complete attempt history"):
        manifest.bind_round6_execution_closure(
            registry_path,
            ledger_paths,
            journal_paths,
            receipt_path,
            expected,
            tmp_path,
        )


def test_execution_closure_requires_journal_and_checkpoint_for_every_ledger(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest, registry_start, _ = _bind_pre_request(tmp_path, monkeypatch)
    registry_path, ledger_paths, journal_paths, receipt_path, expected = _closure_files(
        tmp_path, registry_start
    )

    with pytest.raises(ValueError, match="must live beside"):
        manifest.bind_round6_execution_closure(
            registry_path,
            ledger_paths,
            (),
            receipt_path,
            expected,
            tmp_path,
        )

    checkpoint = journal_paths[0].with_name(journal_paths[0].name + ".checkpoint.json")
    checkpoint.unlink()
    with pytest.raises(FileNotFoundError):
        manifest.bind_round6_execution_closure(
            registry_path,
            ledger_paths,
            journal_paths,
            receipt_path,
            expected,
            tmp_path,
        )


@pytest.mark.parametrize("target", ["journal", "checkpoint"])
def test_execution_closure_rejects_tampered_journal_or_checkpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    manifest, registry_start, _ = _bind_pre_request(tmp_path, monkeypatch)
    registry_path, ledger_paths, journal_paths, receipt_path, expected = _closure_files(
        tmp_path, registry_start
    )
    target_path = journal_paths[0]
    if target == "checkpoint":
        target_path = target_path.with_name(target_path.name + ".checkpoint.json")
    target_path.write_bytes(target_path.read_bytes() + b" ")

    with pytest.raises(ValueError, match="journal|checkpoint"):
        manifest.bind_round6_execution_closure(
            registry_path,
            ledger_paths,
            journal_paths,
            receipt_path,
            expected,
            tmp_path,
        )


def test_terminal_execution_closure_is_idempotent_but_cannot_move(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest, registry_start, _ = _bind_pre_request(tmp_path, monkeypatch)
    registry_path, ledger_paths, journal_paths, receipt_path, expected = _closure_files(
        tmp_path, registry_start
    )
    manifest.bind_round6_execution_closure(
        registry_path,
        ledger_paths,
        journal_paths,
        receipt_path,
        expected,
        tmp_path,
    )
    manifest.bind_round6_execution_closure(
        registry_path,
        ledger_paths,
        journal_paths,
        receipt_path,
        expected,
        tmp_path,
    )

    moved_registry = _write(tmp_path / "moved-attempt-registry.json", registry_path.read_bytes())
    moved_ledgers = tuple(
        _write(tmp_path / f"moved-ledger-{index}.json", path.read_bytes())
        for index, path in enumerate(ledger_paths)
    )
    moved_journals = []
    for index, path in enumerate(journal_paths):
        moved = _write(tmp_path / f"moved-journal-{index}.jsonl", path.read_bytes())
        checkpoint = path.with_name(path.name + ".checkpoint.json")
        _write(
            moved.with_name(moved.name + ".checkpoint.json"),
            checkpoint.read_bytes(),
        )
        moved_journals.append(moved)
    moved_receipt = _write(tmp_path / "moved-receipt.json", receipt_path.read_bytes())

    with pytest.raises(RuntimeError, match="terminal execution closure cannot be rebound"):
        manifest.bind_round6_execution_closure(
            moved_registry,
            moved_ledgers,
            tuple(moved_journals),
            moved_receipt,
            expected,
            tmp_path,
        )


def test_zero_row_apparatus_abort_accepts_exact_authorized_successor_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest, registry_start, bound_start = _bind_pre_request(tmp_path, monkeypatch)
    apparatus = _aborted_ledger(registry_start, run_id=RUN_ID, reason="apparatus_failure")
    assert apparatus.start == bound_start
    successor = _success_ledger(
        registry_start,
        run_id="r6-qualified-successor",
        request_id_prefix="successor",
        artifact_offset=48,
        predecessor_run_id=apparatus.start.run_id,
        predecessor_terminal_sha256=apparatus.events[-1].event_sha256,
        successor_authority=_ref("successor-authority", b"authorized"),
        start_second=4,
    )
    registry_path, ledger_paths, journal_paths, receipt_path, expected = _closure_files(
        tmp_path,
        registry_start,
        ledgers=(apparatus, successor),
    )

    manifest.bind_round6_execution_closure(
        registry_path,
        ledger_paths,
        journal_paths,
        receipt_path,
        expected,
        tmp_path,
    )
    assert manifest.round6_run_ledger_sha256 == sha256_bytes(ledger_paths[-1].read_bytes())
    assert RunLedger.model_validate_json(ledger_paths[-1].read_bytes()) == successor


def test_exact_execution_closure_binds_and_roundtrips_all_authority(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest, registry_start, run_start = _bind_pre_request(tmp_path, monkeypatch)
    registry_path, ledger_paths, journal_paths, receipt_path, expected = _closure_files(
        tmp_path, registry_start
    )
    manifest.bind_round6_execution_closure(
        registry_path,
        ledger_paths,
        journal_paths,
        receipt_path,
        expected,
        tmp_path,
    )

    assert manifest.round6_registry_start_sha256 == sha256_bytes(
        (tmp_path / manifest.round6_registry_start_file).read_bytes()
    )
    assert manifest.round6_run_start_sha256 == sha256_bytes(
        (tmp_path / manifest.round6_run_start_file).read_bytes()
    )
    assert manifest.round6_attempt_registry_sha256 == sha256_bytes(registry_path.read_bytes())
    assert manifest.round6_run_ledger_sha256 == sha256_bytes(ledger_paths[-1].read_bytes())
    assert dict(manifest.round6_event_journal_hashes) == {
        path.name: sha256_bytes(path.read_bytes()) for path in journal_paths
    }
    assert dict(manifest.round6_event_checkpoint_hashes) == {
        f"{path.name}.checkpoint.json": sha256_bytes(
            path.with_name(path.name + ".checkpoint.json").read_bytes()
        )
        for path in journal_paths
    }
    assert manifest.round6_execution_receipt_sha256 == sha256_bytes(receipt_path.read_bytes())
    assert (
        RunStart.model_validate_json((tmp_path / manifest.round6_run_start_file).read_bytes())
        == run_start
    )

    loaded = RunManifest.load(RUN_ID, tmp_path)
    assert loaded.round6_attempt_registry_file == registry_path.name
    assert loaded.round6_run_ledger_file == ledger_paths[-1].name
    assert loaded.round6_execution_receipt_file == receipt_path.name
