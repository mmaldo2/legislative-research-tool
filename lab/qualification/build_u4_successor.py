"""Build the append-only U4r1 production public-tool preflight closure."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from .source_snapshot import canonical_document_bytes
from .store import LocalAuthorityStore, atomic_write
from .u4_successor import (
    PROFILE_PATH,
    SUCCESSOR_BUNDLE_PATH,
    SUCCESSOR_ROOT_PATH,
    U3_BUNDLE_PATH,
    U3_ROOT_PATH,
    build_u4_successor_evidence,
)
from .verify_u4_successor import create_portable_bundle, verify_u4_successor_live_replay


async def _main(args) -> int:
    store = LocalAuthorityStore(args.store)
    evidence = await build_u4_successor_evidence(
        repo=args.repo,
        store=store,
        profile_path=args.profile,
        profile_commit_sha=args.profile_commit,
        u3_root_path=args.u3_root,
        u3_bundle_path=args.u3_bundle,
    )
    atomic_write(args.root, canonical_document_bytes(evidence.root))
    create_portable_bundle(args.root, store, args.bundle)
    await verify_u4_successor_live_replay(args.root, store, repo=args.repo)
    print(evidence.manifest_ref.sha256)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--store", type=Path, required=True)
    parser.add_argument("--root", type=Path, default=Path(SUCCESSOR_ROOT_PATH))
    parser.add_argument("--bundle", type=Path, default=Path(SUCCESSOR_BUNDLE_PATH))
    parser.add_argument("--profile", type=Path, default=Path(PROFILE_PATH))
    parser.add_argument("--profile-commit", required=True)
    parser.add_argument("--u3-root", type=Path, default=Path(U3_ROOT_PATH))
    parser.add_argument("--u3-bundle", type=Path, default=Path(U3_BUNDLE_PATH))
    return asyncio.run(_main(parser.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
