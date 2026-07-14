"""CLI builder for the deterministic U7 experiment-contract delta closure."""

from __future__ import annotations

import argparse
import tempfile
from pathlib import Path

from .canonical import sha256_bytes
from .store import LocalAuthorityStore, atomic_write
from .u7_experiment_contract import build_u7_evidence, canonical_document_bytes
from .verify_u7_experiment_contract import (
    create_u7_delta_bundle,
    restore_u7_delta_bundle,
    verify_u7_evidence_root,
)


def build_and_write_u7_evidence(
    *,
    repo: Path,
    store: LocalAuthorityStore,
    root_path: Path,
    bundle_path: Path,
    implementation_commit_sha: str,
    spec_path: str,
    spec_commit_sha: str,
    profile_path: str,
    profile_commit_sha: str,
    evidence_commit_sha: str = "HEAD",
) -> tuple[str, str]:
    built = build_u7_evidence(
        repo=repo,
        store=store,
        implementation_commit_sha=implementation_commit_sha,
        spec_path=spec_path,
        spec_commit_sha=spec_commit_sha,
        profile_path=profile_path,
        profile_commit_sha=profile_commit_sha,
        evidence_commit_sha=evidence_commit_sha,
    )
    root_bytes = canonical_document_bytes(built.root)
    atomic_write(root_path, root_bytes)
    create_u7_delta_bundle(root_path, store, bundle_path)

    # An empty-store restore is part of construction, rather than a deferred promise.
    with tempfile.TemporaryDirectory() as raw:
        clean_store = LocalAuthorityStore(Path(raw) / "store")
        restore_u7_delta_bundle(bundle_path, clean_store, root_path)
        verify_u7_evidence_root(
            root_path,
            clean_store,
            repo=repo,
            evidence_commit_sha=evidence_commit_sha,
        )
    return sha256_bytes(root_bytes), sha256_bytes(bundle_path.read_bytes())


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--store", type=Path, required=True)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--implementation-commit", required=True)
    parser.add_argument("--spec-path", required=True)
    parser.add_argument("--spec-commit", required=True)
    parser.add_argument("--profile-path", required=True)
    parser.add_argument("--profile-commit", required=True)
    parser.add_argument("--evidence-commit", default="HEAD")
    args = parser.parse_args()
    root_digest, bundle_digest = build_and_write_u7_evidence(
        repo=args.repo,
        store=LocalAuthorityStore(args.store),
        root_path=args.root,
        bundle_path=args.bundle,
        implementation_commit_sha=args.implementation_commit,
        spec_path=args.spec_path,
        spec_commit_sha=args.spec_commit,
        profile_path=args.profile_path,
        profile_commit_sha=args.profile_commit,
        evidence_commit_sha=args.evidence_commit,
    )
    print(f"U7 root sha256={root_digest}; delta sha256={bundle_digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["build_and_write_u7_evidence"]
