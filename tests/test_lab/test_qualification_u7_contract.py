"""Adversarial tests for the layered U7 experiment-contract closure."""

import zipfile
from pathlib import Path

import pytest
from pydantic import ValidationError

from lab.qualification.canonical import sha256_bytes
from lab.qualification.models import ArtifactRef
from lab.qualification.store import LocalAuthorityStore
from lab.qualification.u7_experiment_contract import (
    U6_BUNDLE_SHA256,
    U6_EVIDENCE_COMMIT_SHA,
    U6_IMPLEMENTATION_COMMIT_SHA,
    U6_ROOT_SHA256,
    U7_BLOCKERS,
    U7_DEPENDENCY_PATHS,
    U7_SUCCESSOR_SEQUENCE,
    NamedArtifactRef,
    U6PredecessorDescriptor,
    U7ContractError,
    U7DependencyInventory,
    U7EvidenceManifest,
    U7EvidenceRoot,
    U7ExperimentProfile,
    canonical_document_bytes,
    verify_historical_u6_predecessor,
    verify_u7_dependencies,
)
from lab.qualification.verify_u7_experiment_contract import (
    U7VerificationError,
    create_u7_delta_bundle,
    restore_u7_delta_bundle,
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
        "blockers": U7_BLOCKERS,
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
        schema_version="phase1-pairwise2-u7-dependencies/v1",
        implementation_commit_sha="a" * 40,
        files=files,
    )
    inventory_ref = store.put_bytes(canonical_document_bytes(inventory))
    spec_ref = store.put_bytes(b'{"spec":"frozen"}\n')
    profile_ref = store.put_bytes(b'{"profile":"draft"}\n')
    compiled_ref = store.put_bytes(b'{"compiled":"draft"}\n')
    claim_ref = store.put_bytes(b'{"claim":"diagnostic"}\n')
    mutation_ref = store.put_bytes(b'{"mutations":"killed"}\n')
    predecessor = _predecessor()
    manifest = U7EvidenceManifest(
        schema_version="phase1-pairwise2-u7-experiment-contract-evidence/v1",
        implementation_commit_sha="a" * 40,
        spec_commit_sha="b" * 40,
        profile_commit_sha="c" * 40,
        spec_path="lab/qualification/specs/u7.json",
        profile_path="lab/qualification/specs/u7-profile.json",
        spec=spec_ref,
        profile=profile_ref,
        compiled_plan=compiled_ref,
        claim_mapping=claim_ref,
        mutation_report=mutation_ref,
        dependency_inventory=inventory_ref,
        predecessor=predecessor,
        blockers=U7_BLOCKERS,
        successor_sequence=U7_SUCCESSOR_SEQUENCE,
    )
    manifest_ref = store.put_bytes(canonical_document_bytes(manifest))
    root = U7EvidenceRoot(
        schema_version="phase1-pairwise2-u7-experiment-contract-root/v1",
        evidence_manifest=manifest_ref,
        predecessor=predecessor,
        blockers=U7_BLOCKERS,
        successor_sequence=U7_SUCCESSOR_SEQUENCE,
    )
    root_path = tmp_path / "root.json"
    root_path.write_bytes(canonical_document_bytes(root))
    return store, root_path


def test_historical_u6_is_authenticated_from_git_and_kept_scalar_only():
    descriptor = verify_historical_u6_predecessor(REPO)
    assert descriptor.root_sha256 == U6_ROOT_SHA256
    assert descriptor.bundle_sha256 == U6_BUNDLE_SHA256
    assert descriptor.implementation_commit_sha == U6_IMPLEMENTATION_COMMIT_SHA
    dumped = descriptor.model_dump(mode="json")
    assert "uri" not in str(dumped)
    assert dumped["blockers"] == list(U7_BLOCKERS)


def test_predecessor_and_u7_models_are_fail_closed():
    with pytest.raises(ValidationError, match="exact inherited blockers"):
        _predecessor(blockers=U7_BLOCKERS[:1])
    with pytest.raises(ValidationError, match="dependency paths are partial"):
        U7DependencyInventory(
            schema_version="phase1-pairwise2-u7-dependencies/v1",
            implementation_commit_sha="a" * 40,
            files=(NamedArtifactRef(name=U7_DEPENDENCY_PATHS[0], artifact=_fake_ref()),),
        )
    with pytest.raises(ValidationError, match="exact U6 blocker"):
        U7ExperimentProfile(
            schema_version="phase1-pairwise2-u7-experiment-profile/v1",
            implementation_commit_sha="a" * 40,
            spec_commit_sha="b" * 40,
            spec_path="spec",
            spec_file_sha256="1" * 64,
            spec_semantic_sha256="2" * 64,
            predecessor_evidence_commit_sha=U6_EVIDENCE_COMMIT_SHA,
            predecessor_root_sha256=U6_ROOT_SHA256,
            predecessor_manifest_sha256="85a36a1b7f1af4837035d4bb3f591f3cdd5578f4fd00df981fefdddfe4a91650",
            predecessor_bundle_sha256=U6_BUNDLE_SHA256,
            base_model_id="Qwen/Qwen3.5-4B",
            blockers=U7_BLOCKERS[:1],
            successor_sequence=U7_SUCCESSOR_SEQUENCE,
        )
    with pytest.raises(ValidationError, match="exact U6 blocker"):
        U7EvidenceManifest(
            schema_version="phase1-pairwise2-u7-experiment-contract-evidence/v1",
            implementation_commit_sha="a" * 40,
            spec_commit_sha="b" * 40,
            profile_commit_sha="c" * 40,
            spec_path="spec",
            profile_path="profile",
            spec=_fake_ref("1" * 64),
            profile=_fake_ref("2" * 64),
            compiled_plan=_fake_ref("3" * 64),
            claim_mapping=_fake_ref("4" * 64),
            mutation_report=_fake_ref("5" * 64),
            dependency_inventory=_fake_ref("6" * 64),
            predecessor=_predecessor(),
            blockers=U7_BLOCKERS[:1],
            successor_sequence=U7_SUCCESSOR_SEQUENCE,
        )


def test_delta_is_deterministic_restores_empty_store_and_excludes_u6(tmp_path):
    store, root = _closure(tmp_path)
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
    store, root = _closure(tmp_path)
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
    inventory = U7DependencyInventory(
        schema_version="phase1-pairwise2-u7-dependencies/v1",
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
