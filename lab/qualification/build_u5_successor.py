"""Build the append-only, zero-spend U5r1 successor evidence closure."""

from __future__ import annotations

import argparse
from pathlib import Path

from .source_snapshot import canonical_document_bytes
from .store import LocalAuthorityStore, atomic_write
from .u5_successor import (
    PROFILE_PATH,
    SUCCESSOR_BUNDLE_PATH,
    SUCCESSOR_ROOT_PATH,
    U4_BUNDLE_PATH,
    U4_ROOT_PATH,
    build_u5_successor_evidence,
)
from .verify_u5_successor import create_portable_bundle, verify_u5_successor_evidence_root


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--store", type=Path, required=True)
    parser.add_argument("--root", type=Path, default=Path(SUCCESSOR_ROOT_PATH))
    parser.add_argument("--bundle", type=Path, default=Path(SUCCESSOR_BUNDLE_PATH))
    parser.add_argument("--profile", type=Path, default=Path(PROFILE_PATH))
    parser.add_argument("--profile-commit", required=True)
    parser.add_argument("--u4-root", type=Path, default=Path(U4_ROOT_PATH))
    parser.add_argument("--u4-bundle", type=Path, default=Path(U4_BUNDLE_PATH))
    args = parser.parse_args()
    store = LocalAuthorityStore(args.store)
    built = build_u5_successor_evidence(
        repo=args.repo,
        store=store,
        profile_path=args.profile,
        profile_commit_sha=args.profile_commit,
        u4_root_path=args.u4_root,
        u4_bundle_path=args.u4_bundle,
    )
    atomic_write(args.root, canonical_document_bytes(built.root))
    create_portable_bundle(args.root, store, args.bundle)
    verify_u5_successor_evidence_root(args.root, store, repo=args.repo)
    print(built.manifest_ref.sha256)
    print(built.relevant_records_checked)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
