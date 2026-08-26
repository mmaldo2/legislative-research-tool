"""Adversarial tests for the layered U7 experiment-contract closure."""

import subprocess
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from lab.qualification.build_u7_experiment_contract import _publish_u7_candidate
from lab.qualification.canonical import sha256_bytes
from lab.qualification.models import ArtifactRef
from lab.qualification.store import LocalAuthorityStore
from lab.qualification.u7_experiment_contract import (
    U6_BLOCKERS,
    U6_BUNDLE_SHA256,
    U6_EVIDENCE_COMMIT_SHA,
    U6_IMPLEMENTATION_COMMIT_SHA,
    U6_ROOT_SHA256,
    U7_BLOCKERS,
    U7_DEPENDENCY_PATHS,
    U7_SUCCESSOR_SEQUENCE,
    NamedArtifactRef,
    U3PopulationAuthority,
    U6PredecessorDescriptor,
    U7ContractError,
    U7DependencyInventory,
    U7EvidenceManifest,
    U7EvidenceRoot,
    U7ExperimentProfile,
    build_u7_mutation_report,
    canonical_document_bytes,
    require_u3_population_lineage,
    verify_historical_u6_predecessor,
    verify_u7_commit_order,
    verify_u7_dependencies,
)
from lab.qualification.verify_u7_experiment_contract import (
    U7VerificationError,
    _publish_immutable_bytes,
    create_u7_delta_bundle,
    load_u7_closure,
    require_u7_delta_tamper_rejection,
    restore_u7_delta_bundle,
    verify_committed_u7_evidence_artifacts,
    verify_u7_evidence_root,
)

REPO = Path(__file__).resolve().parents[2]


class _CopyablePlan(SimpleNamespace):
    def model_copy(self, *, update):
        return _CopyablePlan(**{**vars(self), **update})


def test_u7_dependency_inventory_covers_every_load_bearing_replay_and_provenance_seam():
    required = {
        "lab/experiments/requirements-tinker.txt",
        "lab/openmodel_driver.py",
        "lab/qualification/coverage.py",
        "lab/qualification/replay.py",
        "lab/qualification/reporting.py",
        "lab/qualification/round6_execution.py",
        "lab/qualification/round6_executor.py",
        "lab/qualification/round6_production_driver.py",
        "lab/qualification/round6_row_verification.py",
        "lab/qualification/semantic_canary.py",
        "tests/test_lab/test_openmodel_driver.py",
        "tests/test_lab/test_qualification_grounding.py",
        "tests/test_lab/test_qualification_replay.py",
        "tests/test_lab/test_qualification_reporting_u7.py",
        "tests/test_lab/test_round6_execution_schema_versions.py",
        "tests/test_lab/test_round6_executor.py",
        "tests/test_lab/test_qualification_semantic_canary.py",
        "tests/test_lab/test_round6_production_driver.py",
    }

    assert required <= set(U7_DEPENDENCY_PATHS)
    assert U7_DEPENDENCY_PATHS == tuple(sorted(set(U7_DEPENDENCY_PATHS)))


def test_u7_dependency_inventory_names_existing_repository_files():
    repo = Path(__file__).resolve().parents[2]
    missing = tuple(path for path in U7_DEPENDENCY_PATHS if not (repo / path).is_file())

    assert missing == ()


def test_portable_u7_delta_is_never_text_normalized():
    repo = Path(__file__).resolve().parents[2]
    result = subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "check-attr",
            "text",
            "--",
            "lab/qualification/portable/phase1_pairwise2_u7r2_delta.zip",
        ],
        check=True,
        capture_output=True,
        text=True,
    )

    assert result.stdout.strip().endswith("text: unset")


def test_u7_dependency_inventory_rejects_production_driver_omission():
    files = tuple(
        NamedArtifactRef(name=path, artifact=_fake_ref(f"{index + 1:064x}"))
        for index, path in enumerate(U7_DEPENDENCY_PATHS)
        if path != "lab/qualification/round6_production_driver.py"
    )

    with pytest.raises(ValidationError, match="dependency paths are partial"):
        U7DependencyInventory(
            schema_version="phase1-pairwise2-u7-dependencies/v2",
            implementation_commit_sha="a" * 40,
            files=files,
        )


def _predecessor(**updates):
    payload = {
        "schema_version": "phase1-pairwise2-u6-predecessor/v1",
        "evidence_commit_sha": U6_EVIDENCE_COMMIT_SHA,
        "implementation_commit_sha": U6_IMPLEMENTATION_COMMIT_SHA,
        "root_path": "lab/qualification/registry/phase1_pairwise2_u6r1_draft.json",
        "root_sha256": U6_ROOT_SHA256,
        "root_size_bytes": 844,
        "manifest_sha256": "85a36a1b7f1af4837035d4bb3f591f3cdd5578f4fd00df981fefdddfe4a91650",
        "manifest_size_bytes": 4505,
        "bundle_path": "lab/qualification/portable/phase1_pairwise2_u6r1_draft.zip",
        "bundle_sha256": U6_BUNDLE_SHA256,
        "bundle_size_bytes": 58_775_114,
        "blockers": U6_BLOCKERS,
    }
    payload.update(updates)
    return U6PredecessorDescriptor.model_validate(payload)


def _fake_ref(digest="a" * 64):
    return ArtifactRef(
        uri=f"cas://sha256/{digest}",
        sha256=digest,
        size_bytes=1,
        media_type="application/json",
    )


def _fake_u3_population():
    ids = tuple(f"{index:064x}" for index in range(1, 61))
    return U3PopulationAuthority(
        schema_version="phase1-pairwise2-u3-population-authority/v1",
        evidence_commit_sha="e" * 40,
        root_sha256="1" * 64,
        manifest_sha256="2" * 64,
        bundle_sha256="3" * 64,
        instance_inventory=_fake_ref("4" * 64),
        prompt_inventory=_fake_ref("5" * 64),
        dataset_snapshot=_fake_ref("6" * 64),
        answerable_instance_ids=ids[:30],
        ambiguity_twin_instance_ids=ids[30:37],
        answerable_holdout_instance_ids=ids[37:],
    )


def test_u3_population_lineage_rejects_a_relabelled_spec_population():
    authority = _fake_u3_population()

    def pin(ref):
        return SimpleNamespace(path=ref.uri, sha256=ref.sha256, size_bytes=ref.size_bytes)

    population = SimpleNamespace(
        instance_inventory=pin(authority.instance_inventory),
        prompt_inventory=pin(authority.prompt_inventory),
        dataset_snapshot=pin(authority.dataset_snapshot),
        answerable_instance_ids=authority.answerable_instance_ids,
        ambiguity_twin_instance_ids=authority.ambiguity_twin_instance_ids,
        answerable_holdout_instance_ids=(
            "f" * 64,
            *authority.answerable_holdout_instance_ids[1:],
        ),
    )
    spec = SimpleNamespace(
        population=population,
        stages=SimpleNamespace(
            apparatus_smoke_instance_id=authority.answerable_holdout_instance_ids[0]
        ),
    )

    with pytest.raises(U7ContractError, match="population lineage"):
        require_u3_population_lineage(spec, authority)


def _closure(tmp_path):
    store = LocalAuthorityStore(tmp_path / "store")
    files = tuple(
        NamedArtifactRef(
            name=path,
            artifact=store.put_bytes(f"{path}\n".encode(), media_type="text/x-python"),
        )
        for path in U7_DEPENDENCY_PATHS
    )
    inventory = U7DependencyInventory(
        schema_version="phase1-pairwise2-u7-dependencies/v2",
        implementation_commit_sha="a" * 40,
        files=files,
    )
    inventory_ref = store.put_bytes(canonical_document_bytes(inventory))
    spec_ref = store.put_bytes(b'{"spec":"frozen"}\n')
    prereg_ref = store.put_bytes(b"frozen preregistration\n")
    schedule_ref = store.put_bytes(b'{"schedule":"frozen"}\n')
    smoke_prompt_ref = store.put_bytes(b"frozen apparatus smoke prompt\n")
    smoke_gold_ref = store.put_bytes(b'{"answer":"frozen"}\n')
    profile = U7ExperimentProfile(
        schema_version="phase1-pairwise2-u7-experiment-profile/v2",
        implementation_commit_sha="a" * 40,
        spec_commit_sha="b" * 40,
        spec_path="lab/qualification/specs/u7.json",
        spec_file_sha256=spec_ref.sha256,
        spec_semantic_sha256="1" * 64,
        prereg_path="docs/plans/u7-prereg.md",
        prereg_commit_sha="d" * 40,
        prereg_file_sha256=prereg_ref.sha256,
        schedule_path="lab/qualification/specs/u7-schedule.json",
        schedule_file_sha256=schedule_ref.sha256,
        apparatus_smoke_prompt_path="lab/qualification/specs/u7-smoke-prompt.txt",
        apparatus_smoke_prompt_file_sha256=smoke_prompt_ref.sha256,
        apparatus_smoke_gold_path="lab/qualification/specs/u7-smoke-gold.json",
        apparatus_smoke_gold_file_sha256=smoke_gold_ref.sha256,
        predecessor_evidence_commit_sha=U6_EVIDENCE_COMMIT_SHA,
        predecessor_root_sha256=U6_ROOT_SHA256,
        predecessor_manifest_sha256=(
            "85a36a1b7f1af4837035d4bb3f591f3cdd5578f4fd00df981fefdddfe4a91650"
        ),
        predecessor_bundle_sha256=U6_BUNDLE_SHA256,
        base_model_id="Qwen/Qwen3.5-4B",
        blockers=U7_BLOCKERS,
        successor_sequence=U7_SUCCESSOR_SEQUENCE,
    )
    profile_ref = store.put_bytes(canonical_document_bytes(profile))
    compiled_ref = store.put_bytes(b'{"compiled":"draft"}\n')
    claim_ref = store.put_bytes(b'{"claim":"diagnostic"}\n')
    mutation_ref = store.put_bytes(b'{"mutations":"killed"}\n')
    predecessor = _predecessor()
    manifest = U7EvidenceManifest(
        schema_version="phase1-pairwise2-u7-experiment-contract-evidence/v2",
        implementation_commit_sha="a" * 40,
        spec_commit_sha="b" * 40,
        profile_commit_sha="c" * 40,
        spec_path="lab/qualification/specs/u7.json",
        profile_path="lab/qualification/specs/u7-profile.json",
        prereg_path=profile.prereg_path,
        schedule_path=profile.schedule_path,
        apparatus_smoke_prompt_path=profile.apparatus_smoke_prompt_path,
        apparatus_smoke_gold_path=profile.apparatus_smoke_gold_path,
        spec=spec_ref,
        profile=profile_ref,
        prereg=prereg_ref,
        schedule=schedule_ref,
        apparatus_smoke_prompt=smoke_prompt_ref,
        apparatus_smoke_gold=smoke_gold_ref,
        compiled_plan=compiled_ref,
        claim_mapping=claim_ref,
        mutation_report=mutation_ref,
        dependency_inventory=inventory_ref,
        predecessor=predecessor,
        u3_population=_fake_u3_population(),
        blockers=U7_BLOCKERS,
        successor_sequence=U7_SUCCESSOR_SEQUENCE,
    )
    manifest_ref = store.put_bytes(canonical_document_bytes(manifest))
    root = U7EvidenceRoot(
        schema_version="phase1-pairwise2-u7-experiment-contract-root/v2",
        evidence_manifest=manifest_ref,
        predecessor=predecessor,
        blockers=U7_BLOCKERS,
        successor_sequence=U7_SUCCESSOR_SEQUENCE,
    )
    root_path = tmp_path / "root.json"
    root_path.write_bytes(canonical_document_bytes(root))
    return store, root_path, manifest, profile


def _install_git_authority(
    tmp_path,
    store,
    manifest,
    profile,
    monkeypatch,
):
    repo = tmp_path / "repo"
    authority = {
        (manifest.spec_commit_sha, manifest.spec_path): store.get_bytes(manifest.spec),
        (manifest.profile_commit_sha, manifest.profile_path): store.get_bytes(manifest.profile),
        (profile.prereg_commit_sha, manifest.prereg_path): store.get_bytes(manifest.prereg),
        (manifest.spec_commit_sha, manifest.schedule_path): store.get_bytes(manifest.schedule),
        (manifest.spec_commit_sha, manifest.apparatus_smoke_prompt_path): store.get_bytes(
            manifest.apparatus_smoke_prompt
        ),
        (manifest.spec_commit_sha, manifest.apparatus_smoke_gold_path): store.get_bytes(
            manifest.apparatus_smoke_gold
        ),
    }
    for (_, relative), payload in authority.items():
        path = repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)

    def fake_git_show(_repo, commit, path):
        return authority[(commit, path)]

    monkeypatch.setattr("lab.qualification.verify_u7_experiment_contract.git_show", fake_git_show)
    monkeypatch.setattr(
        "lab.qualification.verify_u7_experiment_contract.verify_historical_u6_lineage",
        lambda _repo: (manifest.predecessor, manifest.u3_population),
    )
    return repo


def _root_with_manifest(tmp_path, store, manifest, label):
    manifest_ref = store.put_bytes(canonical_document_bytes(manifest))
    root = U7EvidenceRoot(
        schema_version="phase1-pairwise2-u7-experiment-contract-root/v2",
        evidence_manifest=manifest_ref,
        predecessor=manifest.predecessor,
        blockers=manifest.blockers,
        successor_sequence=manifest.successor_sequence,
    )
    root_path = tmp_path / f"root-{label}.json"
    root_path.write_bytes(canonical_document_bytes(root))
    return root_path


def test_mutation_report_executes_tampered_models_through_cross_artifact_guards(
    tmp_path, monkeypatch
):
    store, _, manifest, profile = _closure(tmp_path)
    inventory = U7DependencyInventory.model_validate_json(
        store.get_bytes(manifest.dependency_inventory)
    )
    spec_bytes = store.get_bytes(manifest.spec)
    compiled_plan = _CopyablePlan(
        blockers=tuple(sorted(U7_BLOCKERS)), runnable=False, claim_eligible=False
    )
    compiled_calls = []
    profile_calls = []

    def reject_bad_compiled(candidate):
        compiled_calls.append(candidate.blockers)
        if candidate.blockers != tuple(sorted(U7_BLOCKERS)):
            raise U7ContractError("compiled plan authority differs")

    def reject_bad_profile(candidate, candidate_spec_bytes):
        profile_calls.append(candidate.spec_file_sha256)
        if candidate.spec_file_sha256 != sha256_bytes(candidate_spec_bytes):
            raise U7ContractError("profile spec identity differs")

    monkeypatch.setattr(
        "lab.qualification.u7_experiment_contract.require_u7_compiled_plan_authority",
        reject_bad_compiled,
    )
    monkeypatch.setattr(
        "lab.qualification.u7_experiment_contract.require_u7_profile_spec_identity",
        reject_bad_profile,
    )

    report = build_u7_mutation_report(
        predecessor=manifest.predecessor,
        profile=profile,
        inventory=inventory,
        compiled_plan=compiled_plan,
        spec_bytes=spec_bytes,
    )

    assert all(outcome.killed for outcome in report.outcomes)
    assert compiled_calls == [tuple(sorted(U7_BLOCKERS)), tuple(sorted(U7_BLOCKERS))[1:]]
    assert profile_calls == [sha256_bytes(spec_bytes), "0" * 64]


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _append_commit(repo: Path, label: str) -> str:
    marker = repo / "history.txt"
    previous = marker.read_text(encoding="utf-8") if marker.exists() else ""
    marker.write_text(f"{previous}{label}\n", encoding="utf-8")
    _git(repo, "add", "history.txt")
    _git(repo, "commit", "-m", label)
    return _git(repo, "rev-parse", "HEAD")


def _ordered_commits(tmp_path, monkeypatch):
    repo = tmp_path / "ordered-repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "u7@example.invalid")
    _git(repo, "config", "user.name", "U7 Test")
    predecessor = _append_commit(repo, "u6 evidence")
    implementation = _append_commit(repo, "implementation")
    spec_and_prereg = _append_commit(repo, "spec and prereg")
    profile = _append_commit(repo, "profile")
    evidence = _append_commit(repo, "evidence")
    monkeypatch.setattr(
        "lab.qualification.u7_experiment_contract.U6_EVIDENCE_COMMIT_SHA", predecessor
    )
    return repo, implementation, spec_and_prereg, profile, evidence


def test_commit_order_accepts_shared_spec_prereg_commit_and_strict_boundaries(
    tmp_path, monkeypatch
):
    repo, implementation, spec, profile, evidence = _ordered_commits(tmp_path, monkeypatch)

    verify_u7_commit_order(repo, implementation, spec, spec, profile, evidence)


@pytest.mark.parametrize("collapse", ["implementation_spec", "profile_evidence"])
def test_commit_order_rejects_collapsed_governance_boundaries(tmp_path, monkeypatch, collapse):
    repo, implementation, spec, profile, evidence = _ordered_commits(tmp_path, monkeypatch)
    if collapse == "implementation_spec":
        spec = implementation
    else:
        evidence = profile

    with pytest.raises(U7ContractError, match="strict|distinct"):
        verify_u7_commit_order(repo, implementation, spec, spec, profile, evidence)


def test_commit_order_rejects_symbolic_and_unresolved_evidence_refs(tmp_path, monkeypatch):
    repo, implementation, spec, profile, _ = _ordered_commits(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="exact lowercase Git commit SHA"):
        verify_u7_commit_order(repo, implementation, spec, spec, profile, "HEAD")
    with pytest.raises(U7ContractError, match="resolve"):
        verify_u7_commit_order(repo, implementation, spec, spec, profile, "f" * 40)


def test_committed_evidence_binding_rejects_root_or_bundle_drift(tmp_path):
    repo = tmp_path / "evidence-repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "u7@example.invalid")
    _git(repo, "config", "user.name", "U7 Test")
    root = repo / "registry" / "root.json"
    bundle = repo / "portable" / "bundle.zip"
    root.parent.mkdir()
    bundle.parent.mkdir()
    root.write_bytes(b"root\n")
    bundle.write_bytes(b"bundle\n")
    _git(repo, "add", "registry/root.json", "portable/bundle.zip")
    _git(repo, "commit", "-m", "commit evidence")
    evidence_commit = _git(repo, "rev-parse", "HEAD")

    verify_committed_u7_evidence_artifacts(repo, evidence_commit, root, bundle)
    root.write_bytes(b"drifted root\n")
    with pytest.raises(U7VerificationError, match="root differs"):
        verify_committed_u7_evidence_artifacts(repo, evidence_commit, root, bundle)
    root.write_bytes(b"root\n")
    bundle.write_bytes(b"drifted bundle\n")
    with pytest.raises(U7VerificationError, match="bundle differs"):
        verify_committed_u7_evidence_artifacts(repo, evidence_commit, root, bundle)


def test_immutable_publication_is_atomic_and_never_clobbers_divergent_bytes(tmp_path):
    destination = tmp_path / "evidence.bin"
    destination.write_bytes(b"existing")

    _publish_immutable_bytes(destination, b"existing")
    with pytest.raises(U7VerificationError, match="refusing to replace"):
        _publish_immutable_bytes(destination, b"replacement")
    assert destination.read_bytes() == b"existing"


def test_candidate_publication_failure_leaves_no_authoritative_root(tmp_path, monkeypatch):
    root = tmp_path / "root.json"
    bundle = tmp_path / "bundle.zip"
    calls = []

    def fail_root_publication(path, payload):
        calls.append(path)
        if path == root:
            raise U7VerificationError("injected root publication failure")
        _publish_immutable_bytes(path, payload)

    monkeypatch.setattr(
        "lab.qualification.build_u7_experiment_contract._publish_immutable_bytes",
        fail_root_publication,
    )

    with pytest.raises(U7VerificationError, match="injected root publication failure"):
        _publish_u7_candidate(root, b"root", bundle, b"bundle")
    assert calls == [bundle, root]
    assert bundle.read_bytes() == b"bundle"
    assert not root.exists()


def test_precommit_evidence_schema_is_unmistakably_noncertifying_draft(tmp_path):
    store, root_path, _, _ = _closure(tmp_path)
    root, manifest = load_u7_closure(root_path, store)

    assert root.qualification_state == manifest.qualification_state == "draft"
    assert not root.round6_execution_authorized
    assert not manifest.round6_execution_authorized
    assert not root.claim_eligible
    assert not manifest.claim_eligible


def test_staging_tamper_probe_requires_digest_rejection_without_cas_writes(tmp_path):
    store, root, _, _ = _closure(tmp_path)
    bundle = tmp_path / "bundle.zip"
    create_u7_delta_bundle(root, store, bundle)

    require_u7_delta_tamper_rejection(bundle, root)


def test_historical_u6_is_authenticated_from_git_and_kept_scalar_only():
    descriptor = verify_historical_u6_predecessor(REPO)
    assert descriptor.root_sha256 == U6_ROOT_SHA256
    assert descriptor.bundle_sha256 == U6_BUNDLE_SHA256
    assert descriptor.implementation_commit_sha == U6_IMPLEMENTATION_COMMIT_SHA
    dumped = descriptor.model_dump(mode="json")
    assert "uri" not in str(dumped)
    assert dumped["blockers"] == list(U6_BLOCKERS)


def test_predecessor_and_u7_models_are_fail_closed():
    with pytest.raises(ValidationError, match="exact inherited blockers"):
        _predecessor(blockers=U6_BLOCKERS[:1])
    with pytest.raises(ValidationError, match="dependency paths are partial"):
        U7DependencyInventory(
            schema_version="phase1-pairwise2-u7-dependencies/v2",
            implementation_commit_sha="a" * 40,
            files=(NamedArtifactRef(name=U7_DEPENDENCY_PATHS[0], artifact=_fake_ref()),),
        )
    with pytest.raises(ValidationError, match="exact U7 blocker"):
        U7ExperimentProfile(
            schema_version="phase1-pairwise2-u7-experiment-profile/v2",
            implementation_commit_sha="a" * 40,
            spec_commit_sha="b" * 40,
            spec_path="spec",
            spec_file_sha256="1" * 64,
            spec_semantic_sha256="2" * 64,
            prereg_path="prereg",
            prereg_commit_sha="d" * 40,
            prereg_file_sha256="3" * 64,
            schedule_path="schedule",
            schedule_file_sha256="4" * 64,
            apparatus_smoke_prompt_path="smoke-prompt",
            apparatus_smoke_prompt_file_sha256="5" * 64,
            apparatus_smoke_gold_path="smoke-gold",
            apparatus_smoke_gold_file_sha256="6" * 64,
            predecessor_evidence_commit_sha=U6_EVIDENCE_COMMIT_SHA,
            predecessor_root_sha256=U6_ROOT_SHA256,
            predecessor_manifest_sha256="85a36a1b7f1af4837035d4bb3f591f3cdd5578f4fd00df981fefdddfe4a91650",
            predecessor_bundle_sha256=U6_BUNDLE_SHA256,
            base_model_id="Qwen/Qwen3.5-4B",
            blockers=U7_BLOCKERS[:1],
            successor_sequence=U7_SUCCESSOR_SEQUENCE,
        )
    with pytest.raises(ValidationError, match="exact U7 blocker"):
        U7EvidenceManifest(
            schema_version="phase1-pairwise2-u7-experiment-contract-evidence/v2",
            implementation_commit_sha="a" * 40,
            spec_commit_sha="b" * 40,
            profile_commit_sha="c" * 40,
            spec_path="spec",
            profile_path="profile",
            prereg_path="prereg",
            schedule_path="schedule",
            apparatus_smoke_prompt_path="smoke-prompt",
            apparatus_smoke_gold_path="smoke-gold",
            spec=_fake_ref("1" * 64),
            profile=_fake_ref("2" * 64),
            prereg=_fake_ref("3" * 64),
            schedule=_fake_ref("4" * 64),
            apparatus_smoke_prompt=_fake_ref("5" * 64),
            apparatus_smoke_gold=_fake_ref("6" * 64),
            compiled_plan=_fake_ref("7" * 64),
            claim_mapping=_fake_ref("8" * 64),
            mutation_report=_fake_ref("9" * 64),
            dependency_inventory=_fake_ref("0" * 64),
            predecessor=_predecessor(),
            u3_population=_fake_u3_population(),
            blockers=U7_BLOCKERS[:1],
            successor_sequence=U7_SUCCESSOR_SEQUENCE,
        )


@pytest.mark.parametrize(
    ("model_name", "field"),
    [
        ("profile", "prereg_path"),
        ("profile", "prereg_commit_sha"),
        ("profile", "prereg_file_sha256"),
        ("profile", "schedule_path"),
        ("profile", "schedule_file_sha256"),
        ("profile", "apparatus_smoke_prompt_path"),
        ("profile", "apparatus_smoke_prompt_file_sha256"),
        ("profile", "apparatus_smoke_gold_path"),
        ("profile", "apparatus_smoke_gold_file_sha256"),
        ("manifest", "prereg_path"),
        ("manifest", "prereg"),
        ("manifest", "schedule_path"),
        ("manifest", "schedule"),
        ("manifest", "apparatus_smoke_prompt_path"),
        ("manifest", "apparatus_smoke_prompt"),
        ("manifest", "apparatus_smoke_gold_path"),
        ("manifest", "apparatus_smoke_gold"),
    ],
)
def test_v2_models_require_complete_preregistration_and_schedule_authority(
    tmp_path, model_name, field
):
    _, _, manifest, profile = _closure(tmp_path)
    model = profile if model_name == "profile" else manifest
    payload = model.model_dump(mode="python")
    payload.pop(field)

    with pytest.raises(ValidationError, match=field):
        type(model).model_validate(payload)


@pytest.mark.parametrize(
    ("field", "message"),
    [
        ("prereg", "preregistration differs from its governing commit"),
        ("schedule", "schedule differs from its governing commit"),
        ("apparatus_smoke_prompt", "apparatus-smoke prompt differs from its governing commit"),
        ("apparatus_smoke_gold", "apparatus-smoke gold differs from its governing commit"),
    ],
)
def test_verifier_rejects_substituted_frozen_authority_artifact(
    tmp_path, monkeypatch, field, message
):
    store, _, manifest, profile = _closure(tmp_path)
    repo = _install_git_authority(tmp_path, store, manifest, profile, monkeypatch)
    substitute = store.put_bytes(f"substituted {field}\n".encode())
    mutated = manifest.model_copy(update={field: substitute})
    root = _root_with_manifest(tmp_path, store, mutated, field)

    with pytest.raises(U7VerificationError, match=message):
        verify_u7_evidence_root(root, store, repo=repo, evidence_commit_sha="e" * 40)


@pytest.mark.parametrize(
    ("field", "message"),
    [
        ("prereg", "runtime preregistration differs from its governing commit"),
        ("schedule", "runtime schedule differs from its governing commit"),
        (
            "apparatus_smoke_prompt",
            "runtime apparatus-smoke prompt differs from its governing commit",
        ),
        (
            "apparatus_smoke_gold",
            "runtime apparatus-smoke gold differs from its governing commit",
        ),
    ],
)
def test_verifier_rejects_crlf_drift_in_raw_frozen_authority_bytes(
    tmp_path, monkeypatch, field, message
):
    store, root, manifest, profile = _closure(tmp_path)
    repo = _install_git_authority(tmp_path, store, manifest, profile, monkeypatch)
    relative = getattr(manifest, f"{field}_path")
    runtime = repo / relative
    runtime.write_bytes(runtime.read_bytes().replace(b"\n", b"\r\n"))

    with pytest.raises(U7VerificationError, match=message):
        verify_u7_evidence_root(root, store, repo=repo, evidence_commit_sha="e" * 40)


@pytest.mark.parametrize(
    "field", ["prereg", "schedule", "apparatus_smoke_prompt", "apparatus_smoke_gold"]
)
def test_delta_closure_requires_exact_frozen_authority_members(tmp_path, field):
    store, root, manifest, _ = _closure(tmp_path)
    bundle = tmp_path / "complete.zip"
    create_u7_delta_bundle(root, store, bundle)
    ref = getattr(manifest, field)
    target = f"sha256/{ref.sha256[:2]}/{ref.sha256}"
    with zipfile.ZipFile(bundle) as source:
        members = [(info.filename, source.read(info)) for info in source.infolist()]
    assert target in {name for name, _ in members}

    missing = tmp_path / f"missing-{field}.zip"
    with zipfile.ZipFile(missing, "w") as archive:
        for name, payload in members:
            if name != target:
                archive.writestr(name, payload)
    with pytest.raises(U7VerificationError, match="incomplete|not exact"):
        restore_u7_delta_bundle(
            missing,
            LocalAuthorityStore(tmp_path / f"missing-{field}-store"),
            root,
        )


def test_delta_is_deterministic_restores_empty_store_and_excludes_u6(tmp_path):
    store, root, _, _ = _closure(tmp_path)
    first, second = tmp_path / "one.zip", tmp_path / "two.zip"
    create_u7_delta_bundle(root, store, first)
    create_u7_delta_bundle(root, store, second)
    assert first.read_bytes() == second.read_bytes()
    with zipfile.ZipFile(first) as archive:
        names = archive.namelist()
    assert names == sorted(names)
    assert not any(U6_ROOT_SHA256 in name or U6_BUNDLE_SHA256 in name for name in names)
    clean = LocalAuthorityStore(tmp_path / "clean-store")
    restore_u7_delta_bundle(first, clean, root)


def test_delta_rejects_extra_missing_duplicate_and_tampered_members(tmp_path):
    store, root, _, _ = _closure(tmp_path)
    bundle = tmp_path / "bundle.zip"
    create_u7_delta_bundle(root, store, bundle)
    with zipfile.ZipFile(bundle) as source:
        members = [(info.filename, source.read(info)) for info in source.infolist()]

    missing = tmp_path / "missing.zip"
    with zipfile.ZipFile(missing, "w") as archive:
        for name, payload in members[:-1]:
            archive.writestr(name, payload)
    with pytest.raises(U7VerificationError, match="incomplete|not exact"):
        restore_u7_delta_bundle(missing, LocalAuthorityStore(tmp_path / "missing-store"), root)

    extra = tmp_path / "extra.zip"
    extra_payload = b"undeclared but internally valid"
    extra_digest = sha256_bytes(extra_payload)
    with zipfile.ZipFile(extra, "w") as archive:
        for name, payload in members:
            archive.writestr(name, payload)
        archive.writestr(f"sha256/{extra_digest[:2]}/{extra_digest}", extra_payload)
    extra_store = LocalAuthorityStore(tmp_path / "extra-store")
    with pytest.raises(U7VerificationError, match="member set is not exact|order is noncanonical"):
        restore_u7_delta_bundle(extra, extra_store, root)
    assert not extra_store.root.exists()

    duplicate = tmp_path / "duplicate.zip"
    with zipfile.ZipFile(duplicate, "w") as archive:
        for name, payload in members:
            archive.writestr(name, payload)
        archive.writestr(members[-1][0], members[-1][1])
    with pytest.raises(U7VerificationError, match="duplicate"):
        restore_u7_delta_bundle(duplicate, LocalAuthorityStore(tmp_path / "duplicate-store"))

    tampered = tmp_path / "tampered.zip"
    with zipfile.ZipFile(tampered, "w") as archive:
        for index, (name, payload) in enumerate(members):
            archive.writestr(name, b"tampered" if index == 0 else payload)
    with pytest.raises(U7VerificationError, match="failed its digest"):
        restore_u7_delta_bundle(tampered, LocalAuthorityStore(tmp_path / "tampered-store"))


def test_dependency_verification_uses_implementation_commit_and_rejects_runtime_drift(
    tmp_path, monkeypatch
):
    repo = tmp_path / "repo"
    store = LocalAuthorityStore(tmp_path / "store")
    pinned = b"pinned\n"
    files = []
    for relative in U7_DEPENDENCY_PATHS:
        target = repo / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(pinned)
        files.append(
            NamedArtifactRef(
                name=relative,
                artifact=store.put_bytes(pinned, media_type="text/x-python"),
            )
        )
    for args in (
        ("init",),
        ("config", "user.email", "u7@example.invalid"),
        ("config", "user.name", "U7 Test"),
        ("add", "."),
        ("commit", "-m", "freeze dependencies"),
    ):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)
    inventory = U7DependencyInventory(
        schema_version="phase1-pairwise2-u7-dependencies/v2",
        implementation_commit_sha="a" * 40,
        files=tuple(files),
    )
    calls = []

    def fake_show(_repo, commit, path):
        calls.append((commit, path))
        return pinned

    monkeypatch.setattr("lab.qualification.u7_experiment_contract.git_show", fake_show)
    verify_u7_dependencies(repo, store, inventory)
    assert {commit for commit, _ in calls} == {"a" * 40}
    (repo / "lab/qualification/round6_production_driver.py").write_bytes(b"post-commit mutation\n")
    with pytest.raises(U7ContractError, match="runtime dependency"):
        verify_u7_dependencies(repo, store, inventory)
