"""Build the append-only U3 v2 substantive qualification closure."""

from __future__ import annotations

import argparse
from pathlib import Path

from .source_snapshot import canonical_document_bytes
from .store import LocalAuthorityStore, atomic_write
from .u3_successor import (
    OLD_BUNDLE_PATH,
    OLD_ROOT_PATH,
    SUCCESSOR_BUNDLE_PATH,
    SUCCESSOR_ROOT_PATH,
    build_u3_successor_evidence,
)
from .verify_u3_successor import create_portable_bundle, verify_u3_successor_evidence_root


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--store", type=Path, required=True)
    parser.add_argument("--root", type=Path, default=Path(SUCCESSOR_ROOT_PATH))
    parser.add_argument("--bundle", type=Path, default=Path(SUCCESSOR_BUNDLE_PATH))
    parser.add_argument("--predecessor-root", type=Path, default=Path(OLD_ROOT_PATH))
    parser.add_argument("--predecessor-bundle", type=Path, default=Path(OLD_BUNDLE_PATH))
    parser.add_argument("--governing-commit", required=True)
    parser.add_argument("--implementation-commit", required=True)
    parser.add_argument("--clerk-cache", type=Path, default=Path("lab/runs/clerk_xml_cache"))
    args = parser.parse_args()
    store = LocalAuthorityStore(args.store)
    evidence = build_u3_successor_evidence(
        repo=args.repo,
        store=store,
        predecessor_root_path=args.predecessor_root,
        predecessor_bundle_path=args.predecessor_bundle,
        governing_commit_sha=args.governing_commit,
        implementation_commit_sha=args.implementation_commit,
        clerk_cache=args.clerk_cache,
    )
    atomic_write(args.root, canonical_document_bytes(evidence.root))
    create_portable_bundle(args.root, store, args.bundle)
    verify_u3_successor_evidence_root(args.root, store, repo=args.repo)
    print(evidence.manifest_ref.sha256)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
