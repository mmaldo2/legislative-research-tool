"""CLI for deterministic, zero-provider-call U6r1 evidence construction."""

from __future__ import annotations

import argparse
from pathlib import Path

from .source_snapshot import canonical_document_bytes
from .store import LocalAuthorityStore, atomic_write
from .u6_successor import build_u6_successor_evidence


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--store", type=Path, required=True)
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--profile-commit", required=True)
    parser.add_argument("--u5-root", type=Path, required=True)
    parser.add_argument("--u5-bundle", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--bundle-output", type=Path)
    args = parser.parse_args()
    store = LocalAuthorityStore(args.store)
    built = build_u6_successor_evidence(
        repo=args.repo,
        store=store,
        profile_path=args.profile,
        profile_commit_sha=args.profile_commit,
        u5_root_path=args.u5_root,
        u5_bundle_path=args.u5_bundle,
    )
    atomic_write(args.output, canonical_document_bytes(built.root))
    if args.bundle_output is not None:
        from .verify_u6_successor import create_portable_bundle

        create_portable_bundle(args.output, store, args.bundle_output)
    print(built.manifest_ref.sha256)
    print(len(built.mutation_report.outcomes))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
