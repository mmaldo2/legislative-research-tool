"""Adversarial tests for the authenticated U7r2 Round-6 experiment contract."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import subprocess
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pydantic import ValidationError

from lab.qualification.canonical import sha256_digest
from lab.qualification.experiment_spec import (
    BASE_MODEL_ID,
    EXTERNAL_RUNTIME_ATTESTATION_BLOCKER,
    INSTALLED_ENVIRONMENT_ATTESTATION_BLOCKER,
    ROUND6_PAIRWISE_RETRY_HASH,
    ROUND6_PAIRWISE_SCAFFOLD_RETRY_HASH,
    ROUND6_RUNTIME_DEPENDENCY_PATHS,
    U8_BLOCKER,
    U9_BLOCKER,
    AdapterBinding,
    AdapterLineagePromotionReceipt,
    CellCoefficient,
    ClaimLicense,
    ConfirmatoryRow,
    ContrastContract,
    CounterbalancedScheduleProtocol,
    DecodingContract,
    EndpointContract,
    ExecutionBoundary,
    ExecutionEnvironmentClosure,
    ExposureAxisPolicy,
    ExposureContract,
    ExternalRuntimeBinding,
    FactorialCell,
    HistoricalEvidencePolicy,
    IdentityPin,
    IncidentContract,
    InterleavingCacheContract,
    LocalTokenizerAuthority,
    MultiplicityContract,
    PopulationContract,
    PromotedRuntimeAuthority,
    PromotionTrustAnchor,
    PromotionVerifierReceipt,
    RandomizationContract,
    RequestEnvelopeIdentity,
    RetryStoppingContract,
    Round6ExperimentSpec,
    RuntimeDependencyContract,
    RuntimeDependencyPin,
    SpendContract,
    StageContract,
    ToolSurfaceContract,
    authenticate_experiment_authority,
    authenticate_promoted_runtime_authority,
    authenticate_runtime_dependency_contract,
    build_runtime_dependency_contract,
    compile_counterbalanced_schedule,
    compile_request_envelopes,
    compile_round6_plan,
    execution_request_identities,
    load_counterbalanced_schedule_protocol,
    load_frozen_confirmatory_instances,
    promotion_trust_anchor_signing_payload,
    resolve_execution_environment,
    validate_confirmatory_rows,
)
from lab.qualification.models import ArtifactRef
from lab.qualification.semantic_canary import (
    SEMANTIC_CANARY_ARTIFACT_PATH,
    SEMANTIC_CANARY_ARTIFACT_SHA256,
    SEMANTIC_CANARY_ARTIFACT_SIZE_BYTES,
)

ANSWERABLE_IDS = tuple(f"answerable-{index:02d}" for index in range(30))
TWIN_IDS = tuple(f"twin-{index:02d}" for index in range(7))
HOLDOUT_IDS = tuple(f"holdout-{index:02d}" for index in range(23))
FIXED_GIT_TIME = "2026-07-13T12:00:00+00:00"
CORPUS_MANIFEST_PAYLOAD = b'{"corpus":"complete"}\n'
EXPOSURE_AUDIT_PAYLOAD = b'{"forbidden_overlap_count":0,"passed":true}\n'
EXPOSURE_INVENTORY_PAYLOAD = b'{"inventory":"complete"}\n'


def _canonical_bytes(value: object) -> bytes:
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json", exclude_none=False)  # type: ignore[union-attr]
    return (json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _pin(path: str, payload: bytes) -> IdentityPin:
    return IdentityPin(path=path, sha256=_sha256(payload), size_bytes=len(payload))


def _runtime_contract() -> RuntimeDependencyContract:
    dependencies = tuple(
        RuntimeDependencyPin(
            path=path,
            sha256=_sha256(path.encode()),
            size_bytes=len(path.encode()),
        )
        for path in ROUND6_RUNTIME_DEPENDENCY_PATHS
    )
    return RuntimeDependencyContract(
        implementation_commit_sha="1" * 40,
        implementation_tree_sha="2" * 40,
        dependencies=dependencies,
        dependency_set_sha256=sha256_digest(dependencies),
    )


def _schedule_payload(**updates: object) -> bytes:
    payload = CounterbalancedScheduleProtocol().model_dump(mode="json")
    payload.update(updates)
    return _canonical_bytes(payload)


def _surface(runtime: RuntimeDependencyContract) -> ToolSurfaceContract:
    return ToolSurfaceContract(
        tool_schema_sha256="a" * 64,
        observation_encoding_sha256="b" * 64,
        harness_apparatus_sha256=runtime.harness_apparatus_digest(),
        tool_implementation_sha256="d" * 64,
        tool_executor_sha256="e" * 64,
        max_turns=20,
        timeout_seconds=450,
    )


def _coefficients(*pairs: tuple[str, int]) -> tuple[CellCoefficient, ...]:
    return tuple(
        CellCoefficient(cell_id=cell_id, coefficient=coefficient)  # type: ignore[arg-type]
        for cell_id, coefficient in pairs
    )


def _contrasts() -> tuple[ContrastContract, ...]:
    return (
        ContrastContract(
            name="candidate_with_scaffold_vs_base_with_scaffold",
            coefficients=_coefficients(("B", -1), ("D", 1)),
            role="primary",
            estimator="paired_instance_mean_difference",
            test="mcnemar_exact_one_sided",
            direction="greater",
            isolated_effect=True,
        ),
        ContrastContract(
            name="base_scaffold_effect",
            coefficients=_coefficients(("A", -1), ("B", 1)),
            role="secondary",
            estimator="paired_instance_mean_difference",
            test="mcnemar_exact_two_sided",
            direction="two_sided",
            isolated_effect=True,
        ),
        ContrastContract(
            name="candidate_scaffold_effect",
            coefficients=_coefficients(("C", -1), ("D", 1)),
            role="secondary",
            estimator="paired_instance_mean_difference",
            test="mcnemar_exact_two_sided",
            direction="two_sided",
            isolated_effect=True,
        ),
        ContrastContract(
            name="candidate_without_scaffold_vs_base_without_scaffold",
            coefficients=_coefficients(("A", -1), ("C", 1)),
            role="secondary",
            estimator="paired_instance_mean_difference",
            test="mcnemar_exact_two_sided",
            direction="two_sided",
            isolated_effect=True,
        ),
        ContrastContract(
            name="weights_by_scaffold_interaction",
            coefficients=_coefficients(("A", 1), ("B", -1), ("C", -1), ("D", 1)),
            role="descriptive",
            estimator="paired_instance_difference_in_differences",
            test="descriptive_only",
            direction="two_sided",
            isolated_effect=False,
        ),
    )


def _exposure() -> ExposureContract:
    return ExposureContract(
        axis_policies=tuple(
            ExposureAxisPolicy(axis=axis, policy=policy)  # type: ignore[arg-type]
            for axis, policy in (
                ("model_visible_member_id", "permitted_and_enumerated"),
                ("vote_event_id", "permitted_and_enumerated"),
                ("supervised_target_member_id", "forbidden_zero"),
                ("unordered_pair_construction", "forbidden_zero"),
                ("normalized_prompt", "forbidden_zero"),
                ("pair_bound_gold", "forbidden_zero"),
                ("fictional_component", "forbidden_zero"),
            )
        )
    )


def _prompt_payload() -> bytes:
    rows: list[dict[str, object]] = []
    for is_refusal, identities in ((False, ANSWERABLE_IDS), (True, TWIN_IDS)):
        for candidate_id in identities:
            rows.append(
                {
                    "candidate_id": candidate_id,
                    "template_id": "lift.pairwise2_118house",
                    "is_refusal": is_refusal,
                    "grader": "refusal_correct" if is_refusal else "fields",
                    "prompt": f"prompt {candidate_id}",
                    "params": {
                        "person_a": f"{candidate_id}-a",
                        "person_b": f"{candidate_id}-b",
                        "congress": "118",
                        "chamber": "house",
                    },
                    "gold": (
                        "not_in_the_data" if is_refusal else {"agreements": 1, "shared_events": 1}
                    ),
                    "refusal_reason": "person_ambiguous" if is_refusal else None,
                }
            )
    return json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()


def _spec(
    *,
    schedule_path: str = "schedule.json",
    schedule_payload: bytes | None = None,
    prompt_payload: bytes | None = None,
    dataset_snapshot_payload: bytes = b"dataset",
    runtime_dependencies: RuntimeDependencyContract | None = None,
) -> Round6ExperimentSpec:
    schedule_payload = schedule_payload or _schedule_payload()
    prompt_payload = prompt_payload or b"frozen-prompt-inventory-placeholder"
    runtime_dependencies = runtime_dependencies or _runtime_contract()
    surface = _surface(runtime_dependencies)
    return Round6ExperimentSpec(
        population=PopulationContract(
            instance_inventory=_pin("cas://instances", b"instances"),
            prompt_inventory=_pin("cas://prompts", prompt_payload),
            dataset_snapshot=_pin("cas://dataset", dataset_snapshot_payload),
            answerable_instance_ids=ANSWERABLE_IDS,
            ambiguity_twin_instance_ids=TWIN_IDS,
            answerable_holdout_instance_ids=HOLDOUT_IDS,
        ),
        cells=(
            FactorialCell(
                cell_id="A",
                weights="base",
                scaffold_enabled=False,
                harness_config_sha256=ROUND6_PAIRWISE_RETRY_HASH,
                tool_surface=surface,
            ),
            FactorialCell(
                cell_id="B",
                weights="base",
                scaffold_enabled=True,
                harness_config_sha256=ROUND6_PAIRWISE_SCAFFOLD_RETRY_HASH,
                tool_surface=surface,
            ),
            FactorialCell(
                cell_id="C",
                weights="round6_candidate_adapter",
                scaffold_enabled=False,
                harness_config_sha256=ROUND6_PAIRWISE_RETRY_HASH,
                tool_surface=surface,
            ),
            FactorialCell(
                cell_id="D",
                weights="round6_candidate_adapter",
                scaffold_enabled=True,
                harness_config_sha256=ROUND6_PAIRWISE_SCAFFOLD_RETRY_HASH,
                tool_surface=surface,
            ),
        ),
        contrasts=_contrasts(),
        endpoint=EndpointContract(),
        historical_evidence=HistoricalEvidencePolicy(),
        exposure=_exposure(),
        runtime_dependencies=runtime_dependencies,
        decoding=DecodingContract(stop_sequences_sha256=sha256_digest((248046,))),
        stages=StageContract(
            apparatus_smoke_instance_id=HOLDOUT_IDS[0],
            apparatus_smoke_prompt_authority=_pin("smoke-prompt.json", b"smoke-prompt"),
            apparatus_smoke_gold_authority=_pin("smoke-gold.json", b"smoke-gold"),
        ),
        randomization=RandomizationContract(
            seed=8675309,
            schedule=_pin(schedule_path, schedule_payload),
        ),
        retry_stopping=RetryStoppingContract(),
        spend=SpendContract(),
        incidents=IncidentContract(),
        multiplicity=MultiplicityContract(),
        interleaving_cache=InterleavingCacheContract(),
        claim_license=ClaimLicense(),
    )


def test_stage_contract_fail_closes_the_semantic_canary_and_paid_stage_boundary():
    stages = StageContract(
        apparatus_smoke_instance_id=HOLDOUT_IDS[0],
        apparatus_smoke_prompt_authority=_pin("smoke-prompt.json", b"smoke-prompt"),
        apparatus_smoke_gold_authority=_pin("smoke-gold.json", b"smoke-gold"),
    )

    assert stages.deterministic_semantic_canary_required_before_paid_smoke is True
    assert stages.deterministic_semantic_canary_provider_calls == 0
    assert stages.deterministic_semantic_canary_exact_full_replay_required is True
    assert stages.deterministic_semantic_canary_authority == IdentityPin(
        path=SEMANTIC_CANARY_ARTIFACT_PATH,
        sha256=SEMANTIC_CANARY_ARTIFACT_SHA256,
        size_bytes=SEMANTIC_CANARY_ARTIFACT_SIZE_BYTES,
    )
    assert stages.apparatus_smoke_purpose == "service_and_accounting_only"
    assert stages.apparatus_smoke_performance_gate_permitted is False
    assert stages.apparatus_smoke_exact_full_replay_required is True
    assert stages.confirmatory_exact_full_replay_required is True
    assert stages.fresh_post_smoke_confirmatory_admission_required is True
    assert stages.apparatus_smoke_admission_reusable_for_confirmatory is False
    assert stages.confirmatory_stage_rows == 381

    for field, unsafe_value in (
        ("deterministic_semantic_canary_required_before_paid_smoke", False),
        ("deterministic_semantic_canary_provider_calls", 1),
        ("deterministic_semantic_canary_exact_full_replay_required", False),
        ("apparatus_smoke_purpose", "model_performance_gate"),
        ("apparatus_smoke_performance_gate_permitted", True),
        ("apparatus_smoke_exact_full_replay_required", False),
        ("confirmatory_exact_full_replay_required", False),
        ("fresh_post_smoke_confirmatory_admission_required", False),
        ("apparatus_smoke_admission_reusable_for_confirmatory", True),
        ("confirmatory_stage_rows", 444),
    ):
        with pytest.raises(ValidationError):
            StageContract.model_validate(stages.model_dump(mode="json") | {field: unsafe_value})


def _binding(**changes: object) -> AdapterBinding:
    values: dict[str, object] = {
        "adapter_id": "r6-interleaved-candidate-v1",
        "base_model_id": BASE_MODEL_ID,
        "immutable_weight_identity": "0" * 64,
        "provider_sampler_path": "tinker://round6/adapters/r6-interleaved-candidate-v1",
        "lineage_manifest_sha256": _sha256(CORPUS_MANIFEST_PAYLOAD),
        "exposure_audit_sha256": _sha256(EXPOSURE_AUDIT_PAYLOAD),
        "exposure_inventory_sha256": _sha256(EXPOSURE_INVENTORY_PAYLOAD),
        "model_visible_member_overlap_count": 8,
        "vote_event_overlap_count": 4,
    }
    values.update(changes)
    return AdapterBinding(**values)


def _external(kind: str, logical_id: str, marker: str) -> ExternalRuntimeBinding:
    return ExternalRuntimeBinding(
        kind=kind,
        logical_id=logical_id,
        immutable_identity_sha256=marker * 64,
        evidence=ArtifactRef(
            uri=f"evidence/{kind}.json",
            sha256=marker * 64,
            size_bytes=1,
        ),
        observed_at="2026-07-13T12:00:00Z",
    )


def _environment(spec: Round6ExperimentSpec, authority, binding: AdapterBinding):
    base_model = _external("base_model_weights", spec.base_model_id, "4")
    service = _external("backend_service", spec.backend_id, "5")
    database = _external("database_schema", spec.database_schema_id, "6")
    source = ArtifactRef(
        uri=spec.population.dataset_snapshot.path,
        sha256=spec.population.dataset_snapshot.sha256,
        size_bytes=spec.population.dataset_snapshot.size_bytes,
    )
    values = {
        "schema_version": "round6-execution-environment/u7r2",
        "experiment_spec_sha256": spec.digest(),
        "governing_spec_commit_sha": authority.governing_spec_commit_sha,
        "governing_repository_tree_sha": authority.repository_tree_sha,
        "executing_head_sha": authority.governing_spec_commit_sha,
        "executing_tree_sha": authority.repository_tree_sha,
        "implementation_commit_sha": spec.runtime_dependencies.implementation_commit_sha,
        "runtime_dependency_set_sha256": spec.runtime_dependencies.dependency_set_sha256,
        "u7_runtime_dependency_set_sha256": None,
        "promotion_authority_sha256": None,
        "python_runtime": "CPython-3.12.0|win32|AMD64",
        "source_snapshot": source,
        "base_model": base_model,
        "backend_service": service,
        "database_schema": database,
        "renderer_name": spec.decoding.renderer_name,
        "resolved_stop_sequences": spec.decoding.stop_sequences,
        "prefill_usd_per_million_tokens": spec.spend.prefill_usd_per_million_tokens,
        "sample_usd_per_million_tokens": spec.spend.sample_usd_per_million_tokens,
        "pricing_authority_sha256": spec.spend.pricing_authority_sha256,
        "local_tokenizer_authority_sha256": "f" * 64,
        "production_root_public_key_sha256": None,
        "adapter_binding_sha256": sha256_digest(binding.model_dump(mode="json")),
        "verified_at": "2026-07-13T12:00:01Z",
    }
    return ExecutionEnvironmentClosure(**values, closure_sha256=sha256_digest(values))


def _mutate(model: Round6ExperimentSpec, path: tuple[str | int, ...], value: object) -> dict:
    payload = copy.deepcopy(model.model_dump(mode="python"))
    cursor: object = payload
    for key in path[:-1]:
        cursor = cursor[key]  # type: ignore[index]
    cursor[path[-1]] = value  # type: ignore[index]
    return payload


def _git(repo: Path, *args: str, env: dict[str, str] | None = None) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    return result.stdout.strip()


def _authority_repo(
    tmp_path: Path,
    *,
    spec: Round6ExperimentSpec | None = None,
    schedule_payload: bytes | None = None,
    spec_path: str = "experiment.json",
) -> tuple[Path, str, str, Round6ExperimentSpec, bytes]:
    repo = tmp_path / "authority-repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.name", "U7 Test")
    _git(repo, "config", "user.email", "u7@example.invalid")

    pre_authority_paths = (
        "README.md",
        "alembic.ini",
        "docker-compose.yml",
        "lab/experiments/requirements-tinker.txt",
        "lab/harness.py",
        "lab/harness_frame.py",
        "lab/harness_mechanisms.py",
        "lab/solvers.py",
        "lab/trace.py",
        "migrations/env.py",
        "pyproject.toml",
        "src/config.py",
        "src/ingestion/data/clerk_party_boundaries.json",
        "uv.lock",
    )
    for path in pre_authority_paths:
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f"pre-authority: {path}\n", encoding="utf-8")
    _git(repo, "add", *pre_authority_paths)
    first_env = {
        **os.environ,
        "GIT_AUTHOR_DATE": "2026-07-13T11:59:00+00:00",
        "GIT_COMMITTER_DATE": "2026-07-13T11:59:00+00:00",
    }
    _git(repo, "commit", "-m", "pre-authority", env=first_env)
    wrong_commit = _git(repo, "rev-parse", "HEAD")
    runtime = build_runtime_dependency_contract(repo, wrong_commit)

    schedule_payload = schedule_payload or _schedule_payload()
    if spec is None:
        spec = _spec(
            schedule_path="schedule.json",
            schedule_payload=schedule_payload,
            runtime_dependencies=runtime,
        )
    else:
        payload = spec.model_dump(mode="python")
        payload["runtime_dependencies"] = runtime.model_dump(mode="python")
        apparatus_digest = runtime.harness_apparatus_digest()
        for cell in payload["cells"]:
            cell["tool_surface"]["harness_apparatus_sha256"] = apparatus_digest
        spec = Round6ExperimentSpec.model_validate(payload)
    spec_target = repo / spec_path
    schedule_target = repo / spec.randomization.schedule.path
    spec_target.parent.mkdir(parents=True, exist_ok=True)
    schedule_target.parent.mkdir(parents=True, exist_ok=True)
    spec_target.write_bytes(_canonical_bytes(spec))
    schedule_target.write_bytes(schedule_payload)
    _git(repo, "add", spec_path, spec.randomization.schedule.path)
    authority_env = {
        **os.environ,
        "GIT_AUTHOR_DATE": FIXED_GIT_TIME,
        "GIT_COMMITTER_DATE": FIXED_GIT_TIME,
    }
    _git(repo, "commit", "-m", "freeze authority", env=authority_env)
    authority_commit = _git(repo, "rev-parse", "HEAD")
    return repo, wrong_commit, authority_commit, spec, schedule_payload


def _authenticated(tmp_path: Path):
    repo, _, commit, _, _ = _authority_repo(tmp_path)
    authenticated = authenticate_experiment_authority(
        repo,
        governing_spec_commit_sha=commit,
        governing_spec_path="experiment.json",
    )
    return repo, commit, authenticated


def _runtime_authority_repo(
    tmp_path: Path,
    *,
    prompt_payload: bytes | None = None,
    dataset_snapshot_payload: bytes = b"dataset",
):
    repo = tmp_path / "runtime-authority-repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.name", "U7 Runtime Test")
    _git(repo, "config", "user.email", "u7-runtime@example.invalid")
    payloads: dict[str, bytes] = {}
    for path in ROUND6_RUNTIME_DEPENDENCY_PATHS:
        payload = f"frozen runtime dependency: {path}\n".encode()
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
        payloads[path] = payload
    for path in (
        "alembic.ini",
        "docker-compose.yml",
        "lab/experiments/requirements-tinker.txt",
        "migrations/env.py",
        "pyproject.toml",
        "src/config.py",
        "src/ingestion/data/clerk_party_boundaries.json",
        "uv.lock",
    ):
        if path in payloads:
            continue
        payload = f"frozen runtime dependency: {path}\n".encode()
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
        payloads[path] = payload
    coverage_path = "lab/qualification/coverage.py"
    coverage_payload = b""
    coverage_target = repo / coverage_path
    coverage_target.parent.mkdir(parents=True, exist_ok=True)
    coverage_target.write_bytes(coverage_payload)
    payloads[coverage_path] = coverage_payload
    _git(repo, "add", *payloads)
    runtime_env = {
        **os.environ,
        "GIT_AUTHOR_DATE": "2026-07-13T10:00:00+00:00",
        "GIT_COMMITTER_DATE": "2026-07-13T10:00:00+00:00",
    }
    _git(repo, "commit", "-m", "freeze runtime implementation", env=runtime_env)
    implementation_commit = _git(repo, "rev-parse", "HEAD")
    runtime = build_runtime_dependency_contract(repo, implementation_commit)
    schedule_payload = _schedule_payload()
    spec_kwargs = {
        "schedule_payload": schedule_payload,
        "dataset_snapshot_payload": dataset_snapshot_payload,
        "runtime_dependencies": runtime,
    }
    if prompt_payload is not None:
        spec_kwargs["prompt_payload"] = prompt_payload
    spec = _spec(**spec_kwargs)
    (repo / "experiment.json").write_bytes(_canonical_bytes(spec))
    (repo / "schedule.json").write_bytes(schedule_payload)
    _git(repo, "add", "experiment.json", "schedule.json")
    authority_env = {
        **os.environ,
        "GIT_AUTHOR_DATE": "2026-07-13T11:00:00+00:00",
        "GIT_COMMITTER_DATE": "2026-07-13T11:00:00+00:00",
    }
    _git(repo, "commit", "-m", "freeze experiment authority", env=authority_env)
    authority_commit = _git(repo, "rev-parse", "HEAD")
    _, _, _, authority = authenticate_experiment_authority(
        repo,
        governing_spec_commit_sha=authority_commit,
        governing_spec_path="experiment.json",
    )
    return repo, spec, authority


def _promotion_fixture(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    science_drift: bool = False,
    bad_signature: bool = False,
    non_descendant_runtime: bool = False,
    self_signed_anchor: bool = False,
    missing_lineage_inventory: bool = False,
    tampered_lineage_audit: bool = False,
    prompt_payload: bytes | None = None,
    dataset_snapshot_payload: bytes = b"dataset",
):
    production_private = Ed25519PrivateKey.from_private_bytes(b"\x09" * 32)
    production_public = production_private.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    repo, spec, u7_authority = _runtime_authority_repo(
        tmp_path,
        prompt_payload=prompt_payload,
        dataset_snapshot_payload=dataset_snapshot_payload,
    )
    if non_descendant_runtime:
        promoted_runtime = spec.runtime_dependencies
    else:
        promoted_code = repo / "lab/qualification/promoted_runtime.py"
        promoted_code.write_text("# U8/U9 verifier implementation\n", encoding="utf-8")
        _git(repo, "add", "lab/qualification/promoted_runtime.py")
        env = {
            **os.environ,
            "GIT_AUTHOR_DATE": "2026-07-13T12:00:00+00:00",
            "GIT_COMMITTER_DATE": "2026-07-13T12:00:00+00:00",
        }
        _git(repo, "commit", "-m", "implement promoted verifier", env=env)
        promoted_runtime = build_runtime_dependency_contract(repo, _git(repo, "rev-parse", "HEAD"))

    binding = _binding()
    evidence_payloads = {
        "promotion/evidence/base-model.json": b'{"verified":"base-model"}\n',
        "promotion/evidence/backend.json": b'{"verified":"backend"}\n',
        "promotion/evidence/database.json": b'{"verified":"database"}\n',
        "promotion/evidence/installed-lock.json": b'{"verified":"uv-lock"}\n',
        "promotion/evidence/corpus-manifest.json": CORPUS_MANIFEST_PAYLOAD,
        "promotion/evidence/exposure-audit.json": EXPOSURE_AUDIT_PAYLOAD,
        "promotion/evidence/exposure-inventory.json": EXPOSURE_INVENTORY_PAYLOAD,
        "promotion/tokenizer/tokenizer.json": b'{"model":"qwen3.5"}\n',
        "promotion/tokenizer/tokenizer_config.json": b'{"revision":"frozen"}\n',
    }
    pins = {}
    for path, payload in evidence_payloads.items():
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
        pins[path] = _pin(path, payload)
    lineage_values = {
        "adapter_binding": binding,
        "corpus_manifest": pins["promotion/evidence/corpus-manifest.json"],
        "exposure_audit": pins["promotion/evidence/exposure-audit.json"],
        "exposure_inventory": pins["promotion/evidence/exposure-inventory.json"],
        "verifier_implementation_commit_sha": promoted_runtime.implementation_commit_sha,
        "verified_at": "2026-07-13T12:10:00Z",
    }
    unsigned_lineage = AdapterLineagePromotionReceipt.model_construct(
        **lineage_values,
        receipt_sha256="0" * 64,
    )
    lineage_receipt = AdapterLineagePromotionReceipt(
        **lineage_values,
        receipt_sha256=sha256_digest(
            unsigned_lineage.model_dump(mode="json", exclude={"receipt_sha256"})
        ),
    )
    lineage_path = "promotion/evidence/adapter-lineage.json"
    lineage_payload = _canonical_bytes(lineage_receipt)
    (repo / lineage_path).write_bytes(lineage_payload)
    pins[lineage_path] = _pin(lineage_path, lineage_payload)
    if missing_lineage_inventory:
        (repo / "promotion/evidence/exposure-inventory.json").unlink()
    if tampered_lineage_audit:
        (repo / "promotion/evidence/exposure-audit.json").write_bytes(b'{"passed":false}\n')
    tokenizer_files = tuple(
        ArtifactRef(
            uri=pins[path].path,
            sha256=pins[path].sha256,
            size_bytes=pins[path].size_bytes,
        )
        for path in (
            "promotion/tokenizer/tokenizer.json",
            "promotion/tokenizer/tokenizer_config.json",
        )
    )
    tokenizer_authority = LocalTokenizerAuthority(
        snapshot_path="promotion/tokenizer",
        upstream_revision="test-frozen-revision",
        files=tokenizer_files,
        directory_fingerprint_sha256=sha256_digest(tokenizer_files),
    )
    from lab.qualification import production_authority

    external_root_path = tmp_path / "external-production-root.pub"
    external_root_path.write_text(production_public.hex(), encoding="ascii")
    monkeypatch.setattr(production_authority, "DEFAULT_ROOT_KEY_PATH", external_root_path)
    promotion_private = Ed25519PrivateKey.from_private_bytes(b"\x07" * 32)
    promotion_public = promotion_private.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    signer_path = "promotion/trust/promotion-signer.pub"
    anchor_path = "promotion/trust/anchor.json"
    signer_target = repo / signer_path
    signer_target.parent.mkdir(parents=True, exist_ok=True)
    signer_target.write_bytes(promotion_public)
    unsigned_anchor = {
        "schema_version": "round6-promotion-trust-anchor/v1",
        "u7_governing_spec_commit_sha": u7_authority.governing_spec_commit_sha,
        "u7_spec_file_sha256": u7_authority.experiment_spec_file_sha256,
        "u7_spec_semantic_sha256": u7_authority.experiment_spec_semantic_sha256,
        "promotion_signer_public_key": _pin(signer_path, promotion_public),
        "issued_at": "2026-07-13T12:20:00Z",
    }
    placeholder = PromotionTrustAnchor(**unsigned_anchor, production_root_signature_hex="0" * 128)
    anchor_signer = promotion_private if self_signed_anchor else production_private
    anchor = PromotionTrustAnchor(
        **unsigned_anchor,
        production_root_signature_hex=anchor_signer.sign(
            promotion_trust_anchor_signing_payload(placeholder)
        ).hex(),
    )
    anchor_payload = _canonical_bytes(anchor)
    (repo / anchor_path).write_bytes(anchor_payload)
    _git(repo, "add", "promotion/trust")
    anchor_env = {
        **os.environ,
        "GIT_AUTHOR_DATE": "2026-07-13T12:30:00+00:00",
        "GIT_COMMITTER_DATE": "2026-07-13T12:30:00+00:00",
    }
    _git(repo, "commit", "-m", "seal promotion trust anchor", env=anchor_env)
    anchor_commit = _git(repo, "rev-parse", "HEAD")
    promotion_path = "promotion/authority.json"
    receipt_path = "promotion/receipt.json"
    signature_path = "promotion/receipt.sig"
    promoted = PromotedRuntimeAuthority(
        u7_governing_spec_commit_sha=u7_authority.governing_spec_commit_sha,
        u7_governing_spec_path=u7_authority.governing_spec_path,
        u7_spec_file_sha256=u7_authority.experiment_spec_file_sha256,
        u7_spec_semantic_sha256=u7_authority.experiment_spec_semantic_sha256,
        u7_schedule_sha256=("f" * 64 if science_drift else u7_authority.schedule_sha256),
        promoted_runtime_dependencies=promoted_runtime,
        base_model_identity_sha256="4" * 64,
        backend_service_identity_sha256="5" * 64,
        database_schema_identity_sha256="6" * 64,
        base_model_evidence=pins["promotion/evidence/base-model.json"],
        backend_service_evidence=pins["promotion/evidence/backend.json"],
        database_schema_evidence=pins["promotion/evidence/database.json"],
        installed_lock_attestation=pins["promotion/evidence/installed-lock.json"],
        local_tokenizer_authority=tokenizer_authority,
        adapter_lineage_root=pins[lineage_path],
        adapter_binding_sha256=sha256_digest(binding.model_dump(mode="json")),
        provider_sampler_path=binding.provider_sampler_path,
        trust_anchor_commit_sha=anchor_commit,
        trust_anchor_path=anchor_path,
        trust_anchor_file_sha256=_sha256(anchor_payload),
        verifier_receipt_path=receipt_path,
        signature_path=signature_path,
    )
    promoted_payload = _canonical_bytes(promoted)
    receipt = PromotionVerifierReceipt(
        promotion_authority_file_sha256=_sha256(promoted_payload),
        u7_governing_spec_commit_sha=promoted.u7_governing_spec_commit_sha,
        u7_spec_file_sha256=promoted.u7_spec_file_sha256,
        u7_spec_semantic_sha256=promoted.u7_spec_semantic_sha256,
        promoted_implementation_commit_sha=promoted_runtime.implementation_commit_sha,
        promoted_runtime_dependency_set_sha256=promoted_runtime.dependency_set_sha256,
        evidence_set_sha256=promoted.evidence_set_sha256(),
        provider_sampler_path=promoted.provider_sampler_path,
        trust_root_sha256=anchor.promotion_signer_public_key.sha256,
        verifier_implementation_commit_sha=promoted_runtime.implementation_commit_sha,
        verified_at="2026-07-13T13:00:00Z",
    )
    receipt_payload = _canonical_bytes(receipt)
    signature = promotion_private.sign(receipt_payload)
    if bad_signature:
        signature = b"x" * len(signature)
    (repo / promotion_path).write_bytes(promoted_payload)
    (repo / receipt_path).write_bytes(receipt_payload)
    (repo / signature_path).write_bytes(signature)
    _git(repo, "add", "promotion")
    env = {
        **os.environ,
        "GIT_AUTHOR_DATE": "2026-07-13T13:01:00+00:00",
        "GIT_COMMITTER_DATE": "2026-07-13T13:01:00+00:00",
    }
    _git(repo, "commit", "-m", "promote verified runtime", env=env)
    return repo, spec, u7_authority, _git(repo, "rev-parse", "HEAD"), promoted


def _authenticate_promotion(repo, spec, authority, commit, **kwargs):
    if "expected_root_public_key_sha256" not in kwargs:
        from lab.qualification.production_authority import DEFAULT_ROOT_KEY_PATH

        root_bytes = bytes.fromhex(DEFAULT_ROOT_KEY_PATH.read_text(encoding="ascii").strip())
        kwargs["expected_root_public_key_sha256"] = _sha256(root_bytes)
    return authenticate_promoted_runtime_authority(
        repo,
        u7_spec=spec,
        u7_authority=authority,
        promotion_commit_sha=commit,
        promotion_authority_path="promotion/authority.json",
        verifier_receipt_path="promotion/receipt.json",
        **kwargs,
    )


def _resolve_runtime(repo: Path, spec: Round6ExperimentSpec, authority):
    binding = _binding()
    return resolve_execution_environment(
        repo,
        spec=spec,
        authority=authority,
        adapter_binding=binding,
        source_snapshot=ArtifactRef(
            uri=spec.population.dataset_snapshot.path,
            sha256=spec.population.dataset_snapshot.sha256,
            size_bytes=spec.population.dataset_snapshot.size_bytes,
        ),
        base_model=_external("base_model_weights", spec.base_model_id, "4"),
        backend_service=_external("backend_service", spec.backend_id, "5"),
        database_schema=_external("database_schema", spec.database_schema_id, "6"),
        renderer_name=spec.decoding.renderer_name,
        resolved_stop_sequences=spec.decoding.stop_sequences,
    )


def test_execution_environment_cannot_self_attest_external_runtime_or_lock_match(tmp_path):
    repo, spec, authority = _runtime_authority_repo(tmp_path)

    with pytest.raises(
        ValueError,
        match=(
            f"{EXTERNAL_RUNTIME_ATTESTATION_BLOCKER}.*{INSTALLED_ENVIRONMENT_ATTESTATION_BLOCKER}"
        ),
    ):
        _resolve_runtime(repo, spec, authority)


def test_execution_environment_rejects_resolved_stop_sequence_drift(tmp_path):
    repo, spec, authority = _runtime_authority_repo(tmp_path)
    with pytest.raises(ValueError, match="renderer or stop sequences"):
        resolve_execution_environment(
            repo,
            spec=spec,
            authority=authority,
            adapter_binding=_binding(),
            source_snapshot=ArtifactRef(
                uri=spec.population.dataset_snapshot.path,
                sha256=spec.population.dataset_snapshot.sha256,
                size_bytes=spec.population.dataset_snapshot.size_bytes,
            ),
            base_model=_external("base_model_weights", spec.base_model_id, "4"),
            backend_service=_external("backend_service", spec.backend_id, "5"),
            database_schema=_external("database_schema", spec.database_schema_id, "6"),
            renderer_name=spec.decoding.renderer_name,
            resolved_stop_sequences=(248047,),
        )


def test_external_runtime_binding_rejects_caller_claim_of_verified_authority():
    payload = _external("backend_service", "tinker", "5").model_dump(mode="json")
    payload["authority_status"] = "verified"

    with pytest.raises(ValidationError, match="unverified_claim"):
        ExternalRuntimeBinding.model_validate(payload)


def test_promoted_runtime_rejects_signed_science_or_predicate_drift(tmp_path, monkeypatch):
    repo, spec, authority, commit, _ = _promotion_fixture(tmp_path, monkeypatch, science_drift=True)

    with pytest.raises(ValueError, match="frozen U7 science authority"):
        _authenticate_promotion(repo, spec, authority, commit)


def test_promoted_runtime_rejects_stale_or_alternate_u7_base(tmp_path, monkeypatch):
    repo, spec, authority, commit, _ = _promotion_fixture(tmp_path, monkeypatch)
    alternate = spec.model_copy(
        update={
            "population": spec.population.model_copy(
                update={
                    "dataset_snapshot": spec.population.dataset_snapshot.model_copy(
                        update={"sha256": "f" * 64}
                    )
                }
            )
        }
    )

    with pytest.raises(ValueError, match="frozen U7 science authority"):
        _authenticate_promotion(repo, alternate, authority, commit)


def test_promoted_runtime_rejects_unsigned_self_asserted_verifier_receipt(tmp_path, monkeypatch):
    repo, spec, authority, commit, _ = _promotion_fixture(tmp_path, monkeypatch, bad_signature=True)

    with pytest.raises(ValueError, match="signature is invalid"):
        _authenticate_promotion(repo, spec, authority, commit)


@pytest.mark.parametrize(
    ("fixture_flag", "message"),
    [
        ("missing_lineage_inventory", "cannot authenticate committed adapter exposure inventory"),
        ("tampered_lineage_audit", "adapter exposure audit differs"),
    ],
)
def test_promoted_runtime_rejects_missing_or_substituted_lineage_evidence(
    tmp_path, monkeypatch, fixture_flag, message
):
    repo, spec, authority, commit, _ = _promotion_fixture(
        tmp_path,
        monkeypatch,
        **{fixture_flag: True},
    )

    with pytest.raises(ValueError, match=message):
        _authenticate_promotion(repo, spec, authority, commit)


def test_same_commit_self_signed_promotion_key_cannot_become_trust_authority(tmp_path, monkeypatch):
    repo, spec, authority, commit, _ = _promotion_fixture(
        tmp_path, monkeypatch, self_signed_anchor=True
    )

    with pytest.raises(ValueError, match="production-root signature is invalid"):
        _authenticate_promotion(repo, spec, authority, commit)


def test_descendant_code_pin_cannot_provision_an_unpinned_u7_root(tmp_path, monkeypatch):
    repo, spec, authority, commit, _ = _promotion_fixture(tmp_path, monkeypatch)

    with pytest.raises(
        ValueError,
        match="promotion trust anchor lacks externally pinned production authority",
    ):
        _authenticate_promotion(
            repo,
            spec,
            authority,
            commit,
            expected_root_public_key_sha256="f" * 64,
        )


def test_compiler_and_request_projection_require_reauthenticated_promotion(tmp_path, monkeypatch):
    repo, spec, authority, commit, _ = _promotion_fixture(tmp_path, monkeypatch)
    promotion = _authenticate_promotion(repo, spec, authority, commit)
    binding = _binding()
    schedule_payload = (repo / spec.randomization.schedule.path).read_bytes()

    plan = compile_round6_plan(
        spec,
        schedule_payload=schedule_payload,
        authority=authority,
        base_model_id=BASE_MODEL_ID,
        adapter_binding=binding,
        repo=repo,
        promoted_authority=promotion,
        expected_root_public_key_sha256=promotion.expected_root_public_key_sha256,
    )
    assert plan.blockers == (U9_BLOCKER,)
    assert plan.promotion_authority_sha256 == promotion.authentication_sha256

    counterfeit = promotion.model_copy(update={"promotion_commit_sha": "f" * 40})
    with pytest.raises(ValueError, match="authenticate committed promotion authority"):
        compile_round6_plan(
            spec,
            schedule_payload=schedule_payload,
            authority=authority,
            base_model_id=BASE_MODEL_ID,
            adapter_binding=binding,
            repo=repo,
            promoted_authority=counterfeit,
            expected_root_public_key_sha256=promotion.expected_root_public_key_sha256,
        )

    with pytest.raises(ValueError, match="authenticated promotion authority"):
        compile_request_envelopes(
            spec,
            schedule_payload=schedule_payload,
            prompt_inventory_payload=_prompt_payload(),
            compiled_plan=plan,
            adapter_binding=binding,
            execution_environment=_environment(spec, authority, binding),
        )


def test_promoted_runtime_rejects_non_descendant_implementation(tmp_path, monkeypatch):
    repo, spec, authority, commit, _ = _promotion_fixture(
        tmp_path, monkeypatch, non_descendant_runtime=True
    )

    with pytest.raises(ValueError, match="must descend from U7"):
        _authenticate_promotion(repo, spec, authority, commit)


def test_promoted_runtime_rejects_authority_committed_after_first_row(tmp_path, monkeypatch):
    repo, spec, authority, commit, _ = _promotion_fixture(tmp_path, monkeypatch)

    with pytest.raises(ValueError, match="must predate the first governed row"):
        _authenticate_promotion(
            repo,
            spec,
            authority,
            commit,
            first_row_timestamp="2026-07-13T13:00:30Z",
        )


def test_signed_descendant_promotion_can_resolve_without_mutating_u7_spec(tmp_path, monkeypatch):
    repo, spec, authority, commit, promoted = _promotion_fixture(tmp_path, monkeypatch)
    receipt = _authenticate_promotion(repo, spec, authority, commit)

    def external(kind: str, logical_id: str, identity: str, pin: IdentityPin):
        return ExternalRuntimeBinding(
            kind=kind,
            logical_id=logical_id,
            immutable_identity_sha256=identity,
            evidence=ArtifactRef(uri=pin.path, sha256=pin.sha256, size_bytes=pin.size_bytes),
            observed_at="2026-07-13T13:00:00Z",
        )

    closure = resolve_execution_environment(
        repo,
        spec=spec,
        authority=authority,
        adapter_binding=_binding(),
        source_snapshot=ArtifactRef(
            uri=spec.population.dataset_snapshot.path,
            sha256=spec.population.dataset_snapshot.sha256,
            size_bytes=spec.population.dataset_snapshot.size_bytes,
        ),
        base_model=external(
            "base_model_weights",
            spec.base_model_id,
            promoted.base_model_identity_sha256,
            promoted.base_model_evidence,
        ),
        backend_service=external(
            "backend_service",
            spec.backend_id,
            promoted.backend_service_identity_sha256,
            promoted.backend_service_evidence,
        ),
        database_schema=external(
            "database_schema",
            spec.database_schema_id,
            promoted.database_schema_identity_sha256,
            promoted.database_schema_evidence,
        ),
        renderer_name=spec.decoding.renderer_name,
        resolved_stop_sequences=spec.decoding.stop_sequences,
        promoted_authority=receipt,
        expected_root_public_key_sha256=receipt.expected_root_public_key_sha256,
    )

    assert closure.governing_spec_commit_sha == authority.governing_spec_commit_sha
    assert closure.experiment_spec_sha256 == spec.digest()
    assert (
        closure.implementation_commit_sha
        == promoted.promoted_runtime_dependencies.implementation_commit_sha
    )
    assert closure.promotion_authority_sha256 == receipt.authentication_sha256


@pytest.mark.parametrize(
    ("role", "kind", "logical_id", "marker"),
    [
        ("base_model", "base_model_weights", BASE_MODEL_ID, "4"),
        ("backend_service", "backend_service", "tinker", "5"),
        ("database_schema", "database_schema", "phase1-frozen-source-schema", "6"),
    ],
)
def test_fabricated_external_hashes_and_evidence_refs_never_verify_closure(
    tmp_path, role, kind, logical_id, marker
):
    repo, spec, authority = _runtime_authority_repo(tmp_path)
    bindings = {
        "base_model": _external("base_model_weights", spec.base_model_id, "a"),
        "backend_service": _external("backend_service", spec.backend_id, "b"),
        "database_schema": _external("database_schema", spec.database_schema_id, "c"),
    }
    bindings[role] = _external(kind, logical_id, marker)

    with pytest.raises(ValueError, match=EXTERNAL_RUNTIME_ATTESTATION_BLOCKER):
        resolve_execution_environment(
            repo,
            spec=spec,
            authority=authority,
            adapter_binding=_binding(),
            source_snapshot=ArtifactRef(
                uri=spec.population.dataset_snapshot.path,
                sha256=spec.population.dataset_snapshot.sha256,
                size_bytes=spec.population.dataset_snapshot.size_bytes,
            ),
            renderer_name=spec.decoding.renderer_name,
            resolved_stop_sequences=spec.decoding.stop_sequences,
            **bindings,
        )


@pytest.mark.parametrize("path", ["uv.lock", "lab/manifest.py"])
def test_execution_environment_rejects_lock_or_runtime_code_drift(tmp_path, path):
    repo, spec, authority = _runtime_authority_repo(tmp_path)
    with (repo / path).open("ab") as handle:
        handle.write(b"drift\n")

    with pytest.raises(ValueError, match="not frozen|moved after preregistration"):
        _resolve_runtime(repo, spec, authority)


def test_execution_environment_rejects_clean_post_spec_runtime_commit(tmp_path):
    repo, spec, authority = _runtime_authority_repo(tmp_path)
    target = repo / "lab/manifest.py"
    target.write_bytes(target.read_bytes() + b"post-spec drift\n")
    _git(repo, "add", "lab/manifest.py")
    _git(repo, "commit", "-m", "post-spec runtime drift")

    with pytest.raises(ValueError, match="not frozen"):
        _resolve_runtime(repo, spec, authority)


def test_execution_environment_rejects_clean_post_spec_drift_in_transitive_runtime_file(tmp_path):
    repo, spec, authority = _runtime_authority_repo(tmp_path)
    target = repo / "lab/qualification/coverage.py"
    target.write_bytes(target.read_bytes() + b"post-spec drift\n")
    _git(repo, "add", "lab/qualification/coverage.py")
    _git(repo, "commit", "-m", "post-spec transitive runtime drift")

    with pytest.raises(ValueError, match="not frozen"):
        _resolve_runtime(repo, spec, authority)


def test_runtime_dependency_authentication_rejects_omitted_closure_member(tmp_path):
    repo, spec, _ = _runtime_authority_repo(tmp_path)
    runtime = spec.runtime_dependencies
    dependencies = tuple(
        pin for pin in runtime.dependencies if pin.path != "lab/qualification/coverage.py"
    )
    partial = runtime.model_copy(
        update={
            "dependencies": dependencies,
            "dependency_set_sha256": sha256_digest(dependencies),
        }
    )

    with pytest.raises(ValueError, match="partial, reordered, or substituted"):
        authenticate_runtime_dependency_contract(repo, partial)


def test_runtime_dependency_contract_authenticates_empty_tracked_file(tmp_path):
    repo, spec, _ = _runtime_authority_repo(tmp_path)
    marker = next(
        pin
        for pin in spec.runtime_dependencies.dependencies
        if pin.path == "lab/qualification/coverage.py"
    )

    assert marker.size_bytes == 0
    assert "lab/qualification/coverage.py" in authenticate_runtime_dependency_contract(
        repo, spec.runtime_dependencies
    )


def test_runtime_dependency_authentication_rejects_substituted_closure_member(tmp_path):
    repo, spec, _ = _runtime_authority_repo(tmp_path)
    runtime = spec.runtime_dependencies
    dependencies = tuple(
        pin.model_copy(update={"path": "lab/qualification/substitute.py"})
        if pin.path == "lab/qualification/coverage.py"
        else pin
        for pin in runtime.dependencies
    )
    dependencies = tuple(sorted(dependencies, key=lambda pin: pin.path))
    substituted = runtime.model_copy(
        update={
            "dependencies": dependencies,
            "dependency_set_sha256": sha256_digest(dependencies),
        }
    )

    with pytest.raises(ValueError, match="partial, reordered, or substituted"):
        authenticate_runtime_dependency_contract(repo, substituted)


@pytest.mark.parametrize(
    ("role", "logical_id", "message"),
    [
        ("base_model", "substituted/model", "base-model"),
        ("backend_service", "substituted-service", "backend-service"),
        ("database_schema", "substituted-schema", "database-schema"),
    ],
)
def test_execution_environment_rejects_external_runtime_identity_drift(
    tmp_path, role, logical_id, message
):
    repo, spec, authority = _runtime_authority_repo(tmp_path)
    bindings = {
        "base_model": _external("base_model_weights", spec.base_model_id, "4"),
        "backend_service": _external("backend_service", spec.backend_id, "5"),
        "database_schema": _external("database_schema", spec.database_schema_id, "6"),
    }
    bindings[role] = bindings[role].model_copy(update={"logical_id": logical_id})

    with pytest.raises(ValueError, match=message):
        resolve_execution_environment(
            repo,
            spec=spec,
            authority=authority,
            adapter_binding=_binding(),
            source_snapshot=ArtifactRef(
                uri=spec.population.dataset_snapshot.path,
                sha256=spec.population.dataset_snapshot.sha256,
                size_bytes=spec.population.dataset_snapshot.size_bytes,
            ),
            renderer_name=spec.decoding.renderer_name,
            resolved_stop_sequences=spec.decoding.stop_sequences,
            **bindings,
        )


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("schema_version",), "round6-experiment-contract/u7r1"),
        (("population", "statistical_unit"), "rollout"),
        (("population", "pairing_keys"), ("instance_id", "family")),
        (("population", "family_pooling_permitted"), True),
        (("historical_evidence", "statistical_weight"), 1),
        (("exposure", "axis_policies", 2, "policy"), "permitted_and_enumerated"),
        (("exposure", "external_lineage_completeness_required"), False),
        (("decoding", "temperature"), 0.0),
        (("decoding", "stop_sequence_identity_status"), "caller_attested"),
        (("stages", "apparatus_smoke_statistical_weight"), 1),
        (("retry_stopping", "favorable_efficacy_stopping_permitted"), True),
        (("retry_stopping", "selective_row_retry_permitted"), True),
        (("spend", "provider_calls_authorized"), True),
        (("incidents", "post_hoc_exclusions_permitted"), True),
        (("multiplicity", "secondary_adjustment"), "none"),
        (("interleaving_cache", "cache_enabled"), True),
        (("claim_license", "treatment_cell"), "A"),
    ],
)
def test_u7r2_contract_rejects_semantic_mutations(path, value):
    with pytest.raises(ValidationError):
        Round6ExperimentSpec.model_validate(_mutate(_spec(), path, value))


def test_contract_rejects_tool_implementation_or_executor_asymmetry():
    for identity in ("tool_implementation_sha256", "tool_executor_sha256"):
        payload = _mutate(_spec(), ("cells", 3, "tool_surface", identity), "0" * 64)
        with pytest.raises(ValidationError, match="identical product tool surface"):
            Round6ExperimentSpec.model_validate(payload)


def test_contract_rejects_unexplained_harness_apparatus_aggregate():
    spec = _spec()
    payload = spec.model_dump(mode="python")
    for cell in payload["cells"]:
        cell["tool_surface"]["harness_apparatus_sha256"] = "c" * 64

    with pytest.raises(ValidationError, match="exact pinned component tuple"):
        Round6ExperimentSpec.model_validate(payload)


def test_interaction_cannot_collapse_to_a_d_vs_b_difference():
    with pytest.raises(ValidationError, match=r"exact A-B-C\+D contrast"):
        ContrastContract(
            name="weights_by_scaffold_interaction",
            coefficients=_coefficients(("B", -1), ("D", 1)),
            role="secondary",
            estimator="paired_instance_difference_in_differences",
            test="descriptive_only",
            direction="two_sided",
            isolated_effect=False,
        )

    payload = _mutate(
        _spec(),
        ("contrasts", 4, "coefficients"),
        ({"cell_id": "B", "coefficient": -1}, {"cell_id": "D", "coefficient": 1}),
    )
    payload["contrasts"][4]["estimator"] = "paired_instance_mean_difference"
    payload["contrasts"][4]["test"] = "mcnemar_exact_two_sided"
    with pytest.raises(ValidationError, match="contrast table drifted"):
        Round6ExperimentSpec.model_validate(payload)


def test_schedule_protocol_compiles_21_d_only_twins_before_360_answerable_rows():
    payload = _schedule_payload()
    spec = _spec(schedule_payload=payload)
    protocol = load_counterbalanced_schedule_protocol(spec, payload)
    assert protocol.schema_version == "round6-counterbalanced-schedule/u7r2"
    assert spec.randomization.schedule.sha256 == _sha256(payload)
    assert spec.randomization.schedule.size_bytes == len(payload)
    schedule = compile_counterbalanced_schedule(spec, payload)
    assert len(schedule) == 381
    assert tuple(item.schedule_position for item in schedule) == tuple(range(381))
    assert len({item.row_rng_sha256 for item in schedule}) == 381
    twins, answerable = schedule[:21], schedule[21:]
    assert all(item.population_kind == "ambiguity_twin" for item in twins)
    assert all(item.cell_id == "D" for item in twins)
    assert {(item.instance_id, item.repetition) for item in twins} == {
        (instance_id, repetition) for instance_id in TWIN_IDS for repetition in range(3)
    }
    assert all(item.population_kind == "answerable" for item in answerable)
    for block_start in range(0, 360, 4):
        block = answerable[block_start : block_start + 4]
        assert len({(item.instance_id, item.repetition) for item in block}) == 1
        assert {item.cell_id for item in block} == {"A", "B", "C", "D"}

    with pytest.raises(ValueError, match="frozen identity"):
        load_counterbalanced_schedule_protocol(spec, payload + b" ")


def test_schedule_protocol_rejects_noncanonical_and_semantically_substituted_bytes():
    canonical = _schedule_payload()
    compact = json.dumps(json.loads(canonical), sort_keys=True).encode()
    compact_spec = _spec(schedule_payload=compact)
    with pytest.raises(ValueError, match="not canonical"):
        load_counterbalanced_schedule_protocol(compact_spec, compact)

    substituted = _schedule_payload(request_context_isolation=False)
    substituted_spec = _spec(schedule_payload=substituted)
    with pytest.raises(ValidationError):
        load_counterbalanced_schedule_protocol(substituted_spec, substituted)


def test_execution_request_projection_preserves_the_exact_provider_seed():
    envelope = RequestEnvelopeIdentity(
        schedule_position=0,
        cell_id="D",
        population_kind="ambiguity_twin",
        instance_id=TWIN_IDS[0],
        repetition=0,
        request_nonce_sha256="a" * 64,
        provider_seed=0xA1B2C3D4,
        prompt_record_sha256="b" * 64,
        prompt_sha256="c" * 64,
        params_sha256="d" * 64,
        gold_sha256="e" * 64,
        model_identity="candidate",
        adapter_binding_sha256="f" * 64,
        backend_identity="tinker",
        service_version_sha256="1" * 64,
        execution_environment_sha256="2" * 64,
        harness_config_sha256="3" * 64,
        tool_surface_sha256="4" * 64,
        tool_schema_sha256="5" * 64,
        tool_implementation_sha256="6" * 64,
        tool_executor_sha256="7" * 64,
        observation_encoding_sha256="8" * 64,
        decoding_sha256="9" * 64,
        prefill_usd_per_million_tokens=0.22,
        sample_usd_per_million_tokens=0.67,
        pricing_authority_sha256="a" * 64,
        local_tokenizer_authority_sha256="b" * 64,
    )

    projected = execution_request_identities((envelope,))

    assert projected[0].provider_seed == envelope.provider_seed
    assert projected[0].request_nonce_sha256 == envelope.request_nonce_sha256
    assert projected[0].request_envelope_sha256 == envelope.digest()


def test_authenticate_authority_derives_git_time_and_exact_current_bytes(tmp_path):
    repo, _, commit, expected_spec, expected_schedule = _authority_repo(tmp_path)
    spec, spec_payload, schedule_payload, authority = authenticate_experiment_authority(
        repo,
        governing_spec_commit_sha=commit,
        governing_spec_path="experiment.json",
    )
    assert spec == expected_spec
    assert spec_payload == (repo / "experiment.json").read_bytes()
    assert schedule_payload == expected_schedule
    assert authority.governing_spec_commit_sha == commit
    assert authority.governing_commit_timestamp == "2026-07-13T12:00:00Z"
    assert authority.experiment_spec_file_sha256 == _sha256(spec_payload)
    assert authority.experiment_spec_semantic_sha256 == spec.digest()
    assert authority.schedule_sha256 == _sha256(schedule_payload)
    assert len(authority.repository_tree_sha) == 40

    with pytest.raises(TypeError):
        authenticate_experiment_authority(
            repo,
            governing_spec_commit_sha=commit,
            governing_spec_path="experiment.json",
            governing_commit_timestamp="1900-01-01T00:00:00Z",  # type: ignore[call-arg]
        )


def test_authenticate_authority_rejects_nonexistent_or_wrong_commit(tmp_path):
    repo, wrong_commit, _, _, _ = _authority_repo(tmp_path)
    for commit in ("f" * 40, wrong_commit):
        with pytest.raises(ValueError, match="cannot authenticate"):
            authenticate_experiment_authority(
                repo,
                governing_spec_commit_sha=commit,
                governing_spec_path="experiment.json",
            )


@pytest.mark.parametrize("target", ["experiment.json", "schedule.json"])
def test_authenticate_authority_rejects_runtime_spec_or_schedule_substitution(tmp_path, target):
    repo, _, commit, _, _ = _authority_repo(tmp_path)
    path = repo / target
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ValueError, match="runtime spec or schedule bytes"):
        authenticate_experiment_authority(
            repo,
            governing_spec_commit_sha=commit,
            governing_spec_path="experiment.json",
        )


def test_authenticate_authority_rejects_committed_schedule_hash_or_size_substitution(tmp_path):
    actual_schedule = _schedule_payload()
    falsely_pinned = _spec(schedule_payload=actual_schedule + b" ")
    repo, _, commit, _, _ = _authority_repo(
        tmp_path,
        spec=falsely_pinned,
        schedule_payload=actual_schedule,
    )
    with pytest.raises(ValueError, match="frozen identity"):
        authenticate_experiment_authority(
            repo,
            governing_spec_commit_sha=commit,
            governing_spec_path="experiment.json",
        )


def test_compiler_requires_authenticated_schedule_and_authority(tmp_path):
    _, _, authenticated = _authenticated(tmp_path)
    spec, spec_payload, schedule_payload, authority = authenticated
    plan = compile_round6_plan(
        spec,
        schedule_payload=schedule_payload,
        authority=authority,
        base_model_id=BASE_MODEL_ID,
    )
    assert plan.runnable is plan.claim_eligible is False
    assert plan.blockers == tuple(sorted((U8_BLOCKER, U9_BLOCKER)))
    assert plan.experiment_spec_file_sha256 == _sha256(spec_payload)
    assert plan.governing_spec_commit_sha == authority.governing_spec_commit_sha
    assert plan.schedule_sha256 == _sha256(schedule_payload)
    assert plan.schedule_entry_count == 381
    assert len(plan.semantic_canary_receipt_sha256) == 64

    with pytest.raises(TypeError):
        compile_round6_plan(spec, base_model_id=BASE_MODEL_ID)  # type: ignore[call-arg]
    with pytest.raises(ValueError, match="frozen identity"):
        compile_round6_plan(
            spec,
            schedule_payload=schedule_payload + b" ",
            authority=authority,
            base_model_id=BASE_MODEL_ID,
        )
    substituted_authority = authority.model_copy(
        update={"experiment_spec_semantic_sha256": "0" * 64}
    )
    with pytest.raises(ValueError, match="authority differs"):
        compile_round6_plan(
            spec,
            schedule_payload=schedule_payload,
            authority=substituted_authority,
            base_model_id=BASE_MODEL_ID,
        )


def test_shape_valid_adapter_binding_cannot_remove_u8_without_promotion(tmp_path):
    _, _, authenticated = _authenticated(tmp_path)
    spec, _, schedule_payload, authority = authenticated
    plan = compile_round6_plan(
        spec,
        schedule_payload=schedule_payload,
        authority=authority,
        base_model_id=BASE_MODEL_ID,
        adapter_binding=_binding(),
    )
    assert plan.blockers == tuple(sorted((U8_BLOCKER, U9_BLOCKER)))
    with pytest.raises(ValidationError, match="failed historical adapter"):
        _binding(adapter_id="r5sft0-ep2")
    with pytest.raises(ValueError, match="base model"):
        compile_round6_plan(
            spec,
            schedule_payload=schedule_payload,
            authority=authority,
            base_model_id="Qwen/Qwen3-4B",
        )


def test_request_envelopes_reject_fabricated_environment_closure(tmp_path, monkeypatch):
    prompt_payload = _prompt_payload()
    repo, spec, authority, commit, _ = _promotion_fixture(
        tmp_path, monkeypatch, prompt_payload=prompt_payload
    )
    promotion = _authenticate_promotion(repo, spec, authority, commit)
    schedule_payload = (repo / spec.randomization.schedule.path).read_bytes()
    binding = _binding()
    plan = compile_round6_plan(
        spec,
        schedule_payload=schedule_payload,
        authority=authority,
        base_model_id=BASE_MODEL_ID,
        adapter_binding=binding,
        repo=repo,
        promoted_authority=promotion,
        expected_root_public_key_sha256=promotion.expected_root_public_key_sha256,
    )
    with pytest.raises(ValueError, match="compiled request closure differs"):
        compile_request_envelopes(
            spec,
            schedule_payload=schedule_payload,
            prompt_inventory_payload=prompt_payload,
            compiled_plan=plan,
            adapter_binding=binding,
            execution_environment=_environment(spec, authority, binding),
            repo=repo,
            authority=authority,
            promoted_authority=promotion,
            expected_root_public_key_sha256=promotion.expected_root_public_key_sha256,
        )


def test_prompt_inventory_loader_preserves_exact_candidate_population_and_rejects_substitution():
    payload = _prompt_payload()
    spec = _spec(prompt_payload=payload)
    instances = load_frozen_confirmatory_instances(spec, payload)
    assert tuple(item.instance_id for item in instances) == tuple(
        sorted((*ANSWERABLE_IDS, *TWIN_IDS))
    )

    moved = json.loads(payload)
    moved[0]["candidate_id"] = "substituted"
    moved_payload = json.dumps(moved, sort_keys=True, separators=(",", ":")).encode()
    with pytest.raises(ValueError, match="identity"):
        load_frozen_confirmatory_instances(spec, moved_payload)


def test_caller_selected_confirmatory_row_projections_always_reject(tmp_path):
    _, _, authenticated = _authenticated(tmp_path)
    spec, _, schedule_payload, authority = authenticated
    schedule = compile_counterbalanced_schedule(spec, schedule_payload)
    boundary = ExecutionBoundary(
        run_id="r6gate0",
        authority=authority,
        start_event_sha256="5" * 64,
        start_event_timestamp="2026-07-13T12:01:00Z",
        paid_evaluation_admission_digest="6" * 64,
        experiment_attempt_registry_sha256="7" * 64,
    )
    row = ConfirmatoryRow(
        run_id="r6gate0",
        request_id="caller-selected",
        conversation_id="caller-selected",
        cell_id=schedule[0].cell_id,
        population_kind=schedule[0].population_kind,
        instance_id=schedule[0].instance_id,
        repetition=schedule[0].repetition,
        schedule_position=schedule[0].schedule_position,
        row_rng_sha256=schedule[0].row_rng_sha256,
        row_timestamp="2026-07-13T12:02:00Z",
    )
    for rows in ((), (row,)):
        with pytest.raises(ValueError, match="caller-selected row projections cannot certify"):
            validate_confirmatory_rows(spec, boundary, rows)


def test_models_are_strict_frozen_and_extra_forbidden():
    with pytest.raises(ValidationError):
        Round6ExperimentSpec(**_spec().model_dump(mode="json"), hidden_override=True)
    with pytest.raises(ValidationError):
        AdapterBinding(**_binding().model_dump(mode="json"), hidden_override=True)
