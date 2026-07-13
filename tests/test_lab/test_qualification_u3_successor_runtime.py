"""Must-fire tests for the evidence-preserving U3r1 runtime-current audit."""

import subprocess
from pathlib import Path

import pytest

from lab.qualification.canonical import sha256_bytes
from lab.qualification.store import LocalAuthorityStore
from lab.qualification.u3_successor import (
    SUCCESSOR_BUNDLE_PATH,
    SUCCESSOR_ROOT_PATH,
    U3_SUCCESSOR_DEPENDENCY_PATHS,
    U3SuccessorDependency,
    U3SuccessorDependencyInventory,
)
from lab.qualification.verify_u3_successor_runtime import (
    U3_BUNDLE_SHA256,
    U3_EVIDENCE_COMMIT_SHA,
    U3_ROOT_SHA256,
    U3SuccessorRuntimeAuditError,
    _verify_audit_commit,
    _verify_runtime_dependencies,
    verify_u3_successor_runtime,
)

REPO = Path(__file__).resolve().parents[2]


def _inventory(repo: Path, store: LocalAuthorityStore, payload: bytes):
    files = []
    for relative in U3_SUCCESSOR_DEPENDENCY_PATHS:
        path = repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
        files.append(U3SuccessorDependency(path=relative, artifact=store.put_bytes(payload)))
    return U3SuccessorDependencyInventory(
        schema_version="phase1-pairwise2-u3-successor-dependencies/v2",
        implementation_commit_sha="a" * 40,
        files=tuple(files),
    )


def test_adopted_u3r1_root_and_bundle_are_exact():
    root = REPO / SUCCESSOR_ROOT_PATH
    bundle = REPO / SUCCESSOR_BUNDLE_PATH
    assert sha256_bytes(root.read_bytes()) == U3_ROOT_SHA256
    assert sha256_bytes(bundle.read_bytes()) == U3_BUNDLE_SHA256
    assert (
        subprocess.run(
            ["git", "show", f"{U3_EVIDENCE_COMMIT_SHA}:{SUCCESSOR_ROOT_PATH}"],
            cwd=REPO,
            check=True,
            capture_output=True,
        ).stdout
        == root.read_bytes()
    )
    assert (
        subprocess.run(
            ["git", "show", f"{U3_EVIDENCE_COMMIT_SHA}:{SUCCESSOR_BUNDLE_PATH}"],
            cwd=REPO,
            check=True,
            capture_output=True,
        ).stdout
        == bundle.read_bytes()
    )


def test_runtime_dependency_mutation_rejects_before_legacy_verifier(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    store = LocalAuthorityStore(tmp_path / "store")
    pinned = b"pinned implementation bytes\n"
    inventory = _inventory(repo, store, pinned)
    mutated = repo / U3_SUCCESSOR_DEPENDENCY_PATHS[0]
    mutated.write_bytes(b"runtime-only mutation\n")
    root = tmp_path / "root.json"
    bundle = tmp_path / "bundle.zip"
    root.write_bytes(b"authenticated by test double")
    bundle.write_bytes(b"authenticated by test double")
    legacy_called = False

    monkeypatch.setattr(
        "lab.qualification.verify_u3_successor_runtime._authenticate_adopted_evidence",
        lambda *_args: None,
    )
    monkeypatch.setattr(
        "lab.qualification.verify_u3_successor_runtime._verify_audit_commit",
        lambda *_args: None,
    )
    monkeypatch.setattr(
        "lab.qualification.verify_u3_successor_runtime.restore_portable_bundle",
        lambda *_args: None,
    )
    monkeypatch.setattr(
        "lab.qualification.verify_u3_successor_runtime._load_authority_closure",
        lambda *_args: (object(), object(), inventory),
    )
    monkeypatch.setattr(
        "lab.qualification.verify_u3_successor_runtime._git_show",
        lambda _repo, _commit, _path: pinned,
    )

    def legacy(*_args, **_kwargs):
        nonlocal legacy_called
        legacy_called = True
        return object()

    monkeypatch.setattr(
        "lab.qualification.verify_u3_successor_runtime.verify_u3_successor_evidence_root",
        legacy,
    )
    with pytest.raises(U3SuccessorRuntimeAuditError, match="current runtime differs"):
        verify_u3_successor_runtime(
            root_path=root,
            bundle_path=bundle,
            store=store,
            repo=repo,
            audit_commit="b" * 40,
        )
    assert not legacy_called


def test_commit_cas_and_current_runtime_must_all_match(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    store = LocalAuthorityStore(tmp_path / "store")
    pinned = b"pinned\n"
    inventory = _inventory(repo, store, pinned)
    monkeypatch.setattr(
        "lab.qualification.verify_u3_successor_runtime._git_show",
        lambda _repo, _commit, _path: pinned,
    )
    _verify_runtime_dependencies(repo, store, inventory)
    cas_path = store.root / "sha256" / inventory.files[0].artifact.sha256[:2]
    cas_file = cas_path / inventory.files[0].artifact.sha256
    cas_file.write_bytes(b"corrupt\n")
    with pytest.raises(U3SuccessorRuntimeAuditError, match="all three authorities"):
        _verify_runtime_dependencies(repo, store, inventory)


def test_audit_commit_must_be_full_and_ancestral(tmp_path):
    with pytest.raises(U3SuccessorRuntimeAuditError, match="exact lowercase"):
        _verify_audit_commit(tmp_path, "HEAD")
    with pytest.raises(U3SuccessorRuntimeAuditError, match="not an ancestor"):
        _verify_audit_commit(tmp_path, "a" * 40)


def test_partial_dependency_population_fails_closed(tmp_path):
    fake = type("Inventory", (), {})()
    fake.implementation_commit_sha = "a" * 40
    fake.files = ()
    with pytest.raises(U3SuccessorRuntimeAuditError, match="missing, extra, or reordered"):
        _verify_runtime_dependencies(tmp_path, LocalAuthorityStore(tmp_path / "store"), fake)
