"""Build and publish the Phase-1 U3 DRAFT closure from the local read-only database."""

from __future__ import annotations

import argparse
from pathlib import Path

from lab.harness import get_connection

from .source_snapshot import build_phase1_evidence, publish_phase1_evidence_root
from .store import LocalAuthorityStore
from .verify_u3 import create_portable_bundle


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--store", type=Path, required=True)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--clerk-cache", type=Path, default=Path("lab/runs/clerk_xml_cache"))
    args = parser.parse_args()
    store = LocalAuthorityStore(args.store)
    conn = get_connection()
    try:
        evidence = build_phase1_evidence(
            conn,
            repo_root=args.repo.resolve(),
            store=store,
            clerk_cache=args.clerk_cache,
        )
    finally:
        conn.close()
    publish_phase1_evidence_root(args.root, evidence)
    create_portable_bundle(args.root, store, args.bundle)
    print(evidence.manifest_ref.sha256)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
