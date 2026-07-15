"""CLI builder for the deterministic U7 experiment-contract delta closure."""

from __future__ import annotations

import argparse
import tempfile
from pathlib import Path

from .canonical import sha256_bytes
from .store import LocalAuthorityStore
from .u7_experiment_contract import build_u7_evidence, canonical_document_bytes
from .verify_u7_experiment_contract import (
    U7VerificationError,
    _publish_immutable_bytes,
    create_u7_delta_bundle,
    reachable_u7_refs,
    require_u7_delta_tamper_rejection,
    restore_u7_delta_bundle,
    verify_u7_staged_candidate_noncertifying,
)


def _publish_u7_candidate(
    root_path: Path, root_bytes: bytes, bundle_path: Path, bundle_bytes: bytes
) -> None:
    """Publish the portable bundle first and the root last as the authority marker."""

    for path, payload in ((root_path, root_bytes), (bundle_path, bundle_bytes)):
        if path.exists() and path.read_bytes() != payload:
            raise U7VerificationError(f"refusing to replace divergent staged evidence at {path}")
    # A bundle without its root is an unreachable, non-authoritative orphan.  Publishing
    # the root last prevents any failure from leaving a partial authoritative closure.
    _publish_immutable_bytes(bundle_path, bundle_bytes)
    _publish_immutable_bytes(root_path, root_bytes)


def stage_u7_evidence_candidate_noncertifying(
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
) -> tuple[str, str]:
    """Stage deterministic draft bytes; only the post-commit verifier can certify them."""

    def build_once(workspace: Path):
        candidate_store = LocalAuthorityStore(workspace / "store")
        built = build_u7_evidence(
            repo=repo,
            store=candidate_store,
            implementation_commit_sha=implementation_commit_sha,
            spec_path=spec_path,
            spec_commit_sha=spec_commit_sha,
            profile_path=profile_path,
            profile_commit_sha=profile_commit_sha,
            evidence_commit_sha=None,
        )
        candidate_root = workspace / "root.json"
        candidate_bundle = workspace / "bundle.zip"
        _publish_immutable_bytes(candidate_root, canonical_document_bytes(built.root))
        create_u7_delta_bundle(candidate_root, candidate_store, candidate_bundle)
        clean_store = LocalAuthorityStore(workspace / "clean-store")
        restore_u7_delta_bundle(candidate_bundle, clean_store, candidate_root)
        verify_u7_staged_candidate_noncertifying(
            candidate_root,
            clean_store,
            repo=repo,
            bundle_path=candidate_bundle,
        )
        require_u7_delta_tamper_rejection(candidate_bundle, candidate_root)
        return candidate_store, candidate_root, candidate_bundle

    with tempfile.TemporaryDirectory() as raw:
        staging = Path(raw)
        first_store, first_root, first_bundle = build_once(staging / "first")
        _, second_root, second_bundle = build_once(staging / "second")
        root_bytes = first_root.read_bytes()
        bundle_bytes = first_bundle.read_bytes()
        if root_bytes != second_root.read_bytes() or bundle_bytes != second_bundle.read_bytes():
            raise ValueError("independent U7 staging builds are not byte-identical")

        for ref in reachable_u7_refs(first_root, first_store):
            store.put_bytes(first_store.get_bytes(ref), media_type=ref.media_type)
    _publish_u7_candidate(root_path, root_bytes, bundle_path, bundle_bytes)
    return sha256_bytes(root_bytes), sha256_bytes(bundle_bytes)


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
    args = parser.parse_args()
    root_digest, bundle_digest = stage_u7_evidence_candidate_noncertifying(
        repo=args.repo,
        store=LocalAuthorityStore(args.store),
        root_path=args.root,
        bundle_path=args.bundle,
        implementation_commit_sha=args.implementation_commit,
        spec_path=args.spec_path,
        spec_commit_sha=args.spec_commit,
        profile_path=args.profile_path,
        profile_commit_sha=args.profile_commit,
    )
    print(
        "STAGED-NONCERTIFYING U7 draft; commit the exact root and bundle, then run "
        "verify_u7_experiment_contract with the resulting exact evidence commit; "
        f"root sha256={root_digest}; delta sha256={bundle_digest}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["stage_u7_evidence_candidate_noncertifying"]
