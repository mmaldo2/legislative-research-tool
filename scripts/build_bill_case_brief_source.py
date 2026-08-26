"""Build a staged historical bill-case source from local pinned authority.

This command has no network code.  All validation and parsing completes in
memory before the destination directory is created.
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path

from lab.eval_v2.bill_case_brief_source import (
    BuiltSourceBundle,
    build_source_bundle,
    canonical_artifact_bytes,
    load_source_build_spec,
)

FOUNDATION_PATHS = (
    "lab/eval_v2/bill_case_brief_corpus.py",
    "lab/eval_v2/fixtures/bill_case_brief_corpus_profile_v1.json",
    "lab/eval_v2/fixtures/federal_sponsorship_temporal_backfill_118_v1.json",
    "migrations/versions",
    "scripts/backfill_sponsorship_dates.py",
    "src/ingestion/govinfo.py",
    "src/models/sponsorship.py",
)


@dataclass(frozen=True, slots=True)
class RepositoryGate:
    foundation_revision: str
    foundation_clean: bool
    migration_head: str


def _git(repo_root: Path, *args: str) -> str:
    try:
        result = subprocess.run(
            ("git", "-C", str(repo_root), *args),
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ValueError(f"cannot inspect repository with git: {' '.join(args)}") from exc
    return result.stdout.strip()


def discover_migration_head(repo_root: Path) -> str:
    versions = repo_root / "migrations" / "versions"
    revisions: set[str] = set()
    parents: set[str] = set()
    revision_re = re.compile(r'^revision\s*=\s*["\']([^"\']+)["\']', re.MULTILINE)
    parent_re = re.compile(r'^down_revision\s*=\s*["\']([^"\']+)["\']', re.MULTILINE)
    for path in sorted(versions.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        revision = revision_re.search(text)
        if revision is None:
            raise ValueError(f"migration has no literal revision: {path.name}")
        if revision.group(1) in revisions:
            raise ValueError(f"duplicate migration revision: {revision.group(1)}")
        revisions.add(revision.group(1))
        parent = parent_re.search(text)
        if parent is not None:
            parents.add(parent.group(1))
    heads = sorted(revisions - parents)
    if len(heads) != 1:
        raise ValueError(f"expected one migration head, found: {heads}")
    return heads[0]


def inspect_repository_gate(repo_root: Path) -> RepositoryGate:
    revision = _git(repo_root, "rev-parse", "HEAD")
    dirty = _git(
        repo_root,
        "status",
        "--porcelain=v1",
        "--untracked-files=all",
        "--",
        *FOUNDATION_PATHS,
    )
    return RepositoryGate(
        foundation_revision=revision,
        foundation_clean=not bool(dirty),
        migration_head=discover_migration_head(repo_root),
    )


def publish_source_bundle(bundle: BuiltSourceBundle, output_dir: Path) -> None:
    """Publish both artifacts as one exclusive directory rename."""

    output_dir = output_dir.resolve()
    if output_dir.exists():
        raise FileExistsError(f"staging destination already exists: {output_dir}")
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    temporary = output_dir.parent / f".{output_dir.name}.tmp-{uuid.uuid4().hex}"
    temporary.mkdir(exist_ok=False)
    try:
        for name, payload in sorted(canonical_artifact_bytes(bundle).items()):
            with (temporary / name).open("xb") as destination:
                destination.write(payload)
                destination.flush()
        temporary.rename(output_dir)
    except BaseException:
        if temporary.exists():
            shutil.rmtree(temporary)
        raise


def build_and_publish(
    *,
    repo_root: Path,
    source_root: Path,
    input_manifest: Path,
    output_dir: Path,
    expected_foundation_revision: str,
    expected_migration_head: str,
    repository_gate: RepositoryGate | None = None,
) -> BuiltSourceBundle:
    """Run every read-only gate before making the staging directory."""

    gate = repository_gate or inspect_repository_gate(repo_root)
    spec = load_source_build_spec(input_manifest)
    bundle = build_source_bundle(
        source_root=source_root,
        spec=spec,
        foundation_revision=gate.foundation_revision,
        expected_foundation_revision=expected_foundation_revision,
        foundation_clean=gate.foundation_clean,
        migration_head=gate.migration_head,
        expected_migration_head=expected_migration_head,
    )
    publish_source_bundle(bundle, output_dir)
    return bundle


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=Path.cwd())
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--input-manifest", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--expected-foundation-revision", required=True)
    parser.add_argument("--expected-migration-head", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    bundle = build_and_publish(
        repo_root=args.repo_root,
        source_root=args.source_root,
        input_manifest=args.input_manifest,
        output_dir=args.output_dir,
        expected_foundation_revision=args.expected_foundation_revision,
        expected_migration_head=args.expected_migration_head,
    )
    print(
        "staged bill-case source "
        f"{bundle.source_manifest['source_manifest_sha256']} at {args.output_dir}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
