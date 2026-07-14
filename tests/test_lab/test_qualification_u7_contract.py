"""Adversarial tests for the layered U7 experiment-contract closure."""

import subprocess
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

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
    canonical_document_bytes,
    require_u3_population_lineage,
    verify_historical_u6_predecessor,
    verify_u7_dependencies,
)
from lab.qualification.verify_u7_experiment_contract import (
    U7VerificationError,
    create_u7_delta_bundle,
    restore_u7_delta_bundle,
    verify_u7_evidence_root,
)

REPO = Path(__file__).resolve().parents[2]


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
        verify_u7_evidence_root(root, store, repo=repo)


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
        verify_u7_evidence_root(root, store, repo=repo)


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
    with pytest.raises(U7VerificationError, match="member set is not exact|order is noncanonical"):
        restore_u7_delta_bundle(extra, LocalAuthorityStore(tmp_path / "extra-store"), root)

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
    (repo / U7_DEPENDENCY_PATHS[0]).write_bytes(b"post-commit mutation\n")
    with pytest.raises(U7ContractError, match="runtime dependency"):
        verify_u7_dependencies(repo, store, inventory)
