"""Evidence-preserving runtime-current audit for the adopted U3r1 closure.

The adopted evidence remains immutable.  This standalone audit adds the missing third
equality: implementation-commit bytes == embedded CAS bytes == current runtime bytes.
Only after that audit passes does it invoke the legacy U3r1 verifier.
"""

from __future__ import annotations

import argparse
import re
import subprocess
from pathlib import Path

from .canonical import sha256_bytes
from .source_snapshot import canonical_document_bytes
from .store import LocalAuthorityStore
from .u3_successor import (
    SUCCESSOR_BUNDLE_PATH,
    SUCCESSOR_ROOT_PATH,
    U3_SUCCESSOR_DEPENDENCY_PATHS,
    U3SuccessorDependencyInventory,
    U3SuccessorEvidenceManifest,
    U3SuccessorEvidenceRoot,
)
from .verify_u3_successor import (
    restore_portable_bundle,
    verify_u3_successor_evidence_root,
)

U3_EVIDENCE_COMMIT_SHA = "ab49110be85335523ac90bab554acf1da44ea966"
U3_ROOT_SHA256 = "e247ef74697a9f3bcb9d418b524ec354cb67cd1c4db36bbfe6381c8d1e48097e"
U3_BUNDLE_SHA256 = "211c083453ee0936f69f4f82ee8bd9ea7112f3c4a3e1720a365542da81e1dfbb"
RUNTIME_AUDIT_PATHS = (
    "lab/qualification/verify_u3_successor_runtime.py",
    "tests/test_lab/test_qualification_u3_successor_runtime.py",
)


class U3SuccessorRuntimeAuditError(ValueError):
    """Raised when adopted evidence or current runtime authority differs."""


def _normalized_file_bytes(path: Path) -> bytes:
    return path.read_bytes().replace(b"\r\n", b"\n")


def _full_commit(value: str, label: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{40}", value):
        raise U3SuccessorRuntimeAuditError(f"{label} must be an exact lowercase commit SHA")
    return value


def _git_show(repo: Path, commit: str, path: str) -> bytes:
    try:
        return subprocess.run(
            ["git", "show", f"{commit}:{path}"],
            cwd=repo,
            check=True,
            capture_output=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        raise U3SuccessorRuntimeAuditError(
            f"cannot authenticate {path!r} at commit {commit}"
        ) from exc


def _authenticate_adopted_evidence(repo: Path, root_path: Path, bundle_path: Path) -> None:
    try:
        root_bytes = root_path.read_bytes()
        bundle_bytes = bundle_path.read_bytes()
    except OSError as exc:
        raise U3SuccessorRuntimeAuditError("adopted U3r1 root or bundle is missing") from exc
    if sha256_bytes(root_bytes) != U3_ROOT_SHA256:
        raise U3SuccessorRuntimeAuditError("local U3r1 root differs from the adopted digest")
    if sha256_bytes(bundle_bytes) != U3_BUNDLE_SHA256:
        raise U3SuccessorRuntimeAuditError("local U3r1 bundle differs from the adopted digest")
    if _git_show(repo, U3_EVIDENCE_COMMIT_SHA, SUCCESSOR_ROOT_PATH) != root_bytes:
        raise U3SuccessorRuntimeAuditError("local U3r1 root differs from its adopted commit")
    if _git_show(repo, U3_EVIDENCE_COMMIT_SHA, SUCCESSOR_BUNDLE_PATH) != bundle_bytes:
        raise U3SuccessorRuntimeAuditError("local U3r1 bundle differs from its adopted commit")


def _verify_audit_commit(repo: Path, audit_commit: str) -> None:
    _full_commit(audit_commit, "audit commit")
    try:
        resolved = (
            subprocess.run(
                ["git", "rev-parse", audit_commit],
                cwd=repo,
                check=True,
                capture_output=True,
            )
            .stdout.decode("ascii")
            .strip()
        )
        if resolved != audit_commit:
            raise U3SuccessorRuntimeAuditError("audit commit did not resolve exactly")
        subprocess.run(
            ["git", "merge-base", "--is-ancestor", audit_commit, "HEAD"],
            cwd=repo,
            check=True,
            capture_output=True,
        )
    except U3SuccessorRuntimeAuditError:
        raise
    except (OSError, UnicodeError, subprocess.CalledProcessError) as exc:
        raise U3SuccessorRuntimeAuditError("audit commit is not an ancestor of HEAD") from exc
    for relative in RUNTIME_AUDIT_PATHS:
        committed = _git_show(repo, audit_commit, relative)
        try:
            current = _normalized_file_bytes(repo / relative)
        except OSError as exc:
            raise U3SuccessorRuntimeAuditError(
                f"runtime audit file {relative!r} is missing"
            ) from exc
        if committed != current:
            raise U3SuccessorRuntimeAuditError(
                f"runtime audit file {relative!r} differs from required audit commit"
            )


def _load_authority_closure(root_path: Path, store: LocalAuthorityStore):
    try:
        root_payload = root_path.read_bytes()
        root = U3SuccessorEvidenceRoot.model_validate_json(root_payload)
        if root_payload != canonical_document_bytes(root):
            raise U3SuccessorRuntimeAuditError("noncanonical U3r1 root")
        manifest_payload = store.get_bytes(root.evidence_manifest)
        manifest = U3SuccessorEvidenceManifest.model_validate_json(manifest_payload)
        if manifest_payload != canonical_document_bytes(manifest):
            raise U3SuccessorRuntimeAuditError("noncanonical U3r1 manifest")
        inventory_payload = store.get_bytes(manifest.dependency_inventory)
        inventory = U3SuccessorDependencyInventory.model_validate_json(inventory_payload)
        if inventory_payload != canonical_document_bytes(inventory):
            raise U3SuccessorRuntimeAuditError("noncanonical U3r1 dependency inventory")
    except U3SuccessorRuntimeAuditError:
        raise
    except Exception as exc:
        raise U3SuccessorRuntimeAuditError("cannot load the exact U3r1 authority closure") from exc
    if inventory.implementation_commit_sha != manifest.implementation_commit_sha:
        raise U3SuccessorRuntimeAuditError("U3r1 dependency inventory commit binding differs")
    paths = tuple(item.path for item in inventory.files)
    if paths != U3_SUCCESSOR_DEPENDENCY_PATHS:
        raise U3SuccessorRuntimeAuditError("U3r1 dependency paths are missing, extra, or reordered")
    return root, manifest, inventory


def _verify_runtime_dependencies(
    repo: Path, store: LocalAuthorityStore, inventory: U3SuccessorDependencyInventory
) -> None:
    if tuple(item.path for item in inventory.files) != U3_SUCCESSOR_DEPENDENCY_PATHS:
        raise U3SuccessorRuntimeAuditError("U3r1 dependency paths are missing, extra, or reordered")
    for item in inventory.files:
        committed = _git_show(repo, inventory.implementation_commit_sha, item.path)
        try:
            adopted = store.get_bytes(item.artifact)
            current = _normalized_file_bytes(repo / item.path)
        except Exception as exc:
            raise U3SuccessorRuntimeAuditError(
                f"cannot load all three authorities for dependency {item.path!r}"
            ) from exc
        if committed != adopted:
            raise U3SuccessorRuntimeAuditError(
                f"dependency {item.path!r} commit bytes differ from embedded CAS authority"
            )
        if committed != current:
            raise U3SuccessorRuntimeAuditError(
                f"dependency {item.path!r} current runtime differs from adopted implementation"
            )


def verify_u3_successor_runtime(
    *,
    root_path: Path,
    bundle_path: Path,
    store: LocalAuthorityStore,
    repo: Path,
    audit_commit: str,
):
    repo = repo.resolve()
    _authenticate_adopted_evidence(repo, root_path, bundle_path)
    _verify_audit_commit(repo, audit_commit)
    try:
        restore_portable_bundle(bundle_path, store)
    except Exception as exc:
        raise U3SuccessorRuntimeAuditError(
            "cannot restore the adopted U3r1 portable closure"
        ) from exc
    _, _, inventory = _load_authority_closure(root_path, store)
    _verify_runtime_dependencies(repo, store, inventory)
    try:
        return verify_u3_successor_evidence_root(root_path, store, repo=repo)
    except Exception as exc:
        raise U3SuccessorRuntimeAuditError(
            "legacy U3r1 verification failed after runtime audit"
        ) from exc


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--store", type=Path, required=True)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--audit-commit", required=True)
    args = parser.parse_args()
    root, manifest, selected = verify_u3_successor_runtime(
        root_path=args.root,
        bundle_path=args.bundle,
        store=LocalAuthorityStore(args.store),
        repo=args.repo,
        audit_commit=args.audit_commit,
    )
    print(
        f"verified U3r1 runtime-current: state={root.qualification_state}; "
        f"items={len(selected)}; blockers={manifest.blockers}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
