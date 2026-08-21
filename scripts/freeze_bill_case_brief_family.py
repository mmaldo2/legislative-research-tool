"""Build, audit, atomically publish, and seal the Congress 118 case-brief family."""

from __future__ import annotations

import argparse
import json
import os
import uuid
from pathlib import Path
from typing import Any

from lab.eval_v2.bill_case_brief_freeze import (
    FAMILY_ID,
    build_freeze,
    build_run_spec,
    publish_staged_freeze,
    stage_freeze,
)
from lab.eval_v2.bill_case_brief_source import build_source_bundle, load_source_build_spec
from lab.eval_v2.exposure_ledger import create_exposure_genesis, register_exposure_genesis
from scripts.build_bill_case_brief_source import inspect_repository_gate


def _write_json_exclusive(path: Path, payload: Any) -> dict[str, str]:
    raw = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if path.read_bytes() != raw:
            raise ValueError(f"immutable family member differs: {path}")
    else:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
        try:
            descriptor = os.open(path, flags, 0o600)
        except FileExistsError as exc:
            raise ValueError(f"immutable family member already exists: {path}") from exc
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
    import hashlib

    return {"path": path.as_posix(), "sha256": hashlib.sha256(raw).hexdigest()}


def freeze_family(
    *,
    repo_root: Path,
    source_root: Path,
    input_manifest: Path,
    expected_foundation_revision: str,
    expected_migration_head: str,
) -> dict[str, Any]:
    root = repo_root.resolve()
    gate = inspect_repository_gate(root)
    spec = load_source_build_spec(input_manifest)
    source_input = spec.to_dict()
    bundle = build_source_bundle(
        source_root=source_root,
        spec=spec,
        foundation_revision=gate.foundation_revision,
        expected_foundation_revision=expected_foundation_revision,
        foundation_clean=gate.foundation_clean,
        migration_head=gate.migration_head,
        expected_migration_head=expected_migration_head,
    )
    build = build_freeze(bundle, source_input=source_input)
    staging = root / ".tmp" / f".bill-case-brief-staging-{uuid.uuid4().hex}"
    stage_freeze(build, staging)

    artifact_dir = root / "lab/eval_v2/fixtures/bill_case_brief_v1"
    manifest_path = root / "lab/eval_v2/fixtures/bill_case_brief_freeze_v1.json"
    source_manifest_path = root / "lab/eval_v2/fixtures/bill_case_brief_source_manifest_v1.json"
    source_input_path = root / "lab/eval_v2/fixtures/bill_case_brief_source_input_v1.json"
    published = publish_staged_freeze(
        build,
        staging_dir=staging,
        repo_root=root,
        artifact_dir=artifact_dir,
        manifest_path=manifest_path,
        role_paths={
            "source_manifest": source_manifest_path,
            "source_input": source_input_path,
        },
    )

    exposure_path = root / "lab/eval_v2/fixtures/bill_case_brief_exposure_ledger_v1.json"
    exposure = create_exposure_genesis(
        family_id=FAMILY_ID,
        candidate_ids=build.case_ids,
        scientific_manifest_sha256=published.manifest_reference["sha256"],
        output_path=exposure_path,
        repo_root=root,
    )
    registry_sha256 = register_exposure_genesis(exposure, repo_root=root)
    run_spec = build_run_spec(published, exposure_ledger=exposure, repo_root=root)
    run_spec_path = root / "lab/eval_v2/specs/bill_case_brief_frozen_v1.json"
    run_spec_reference = _write_json_exclusive(run_spec_path, run_spec)
    run_spec_reference["path"] = run_spec_path.relative_to(root).as_posix()
    return {
        "family_id": FAMILY_ID,
        "case_count": len(build.case_ids),
        "scientific_manifest": published.manifest_reference,
        "source_manifest": published.artifact_references["source_manifest"],
        "portable_construction_pool": published.artifact_references["portable_construction_pool"],
        "exposure_ledger": exposure,
        "exposure_registry_sha256": registry_sha256,
        "run_spec": run_spec_reference,
        "allocation_report": build.allocation_report,
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=Path.cwd())
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--input-manifest", type=Path, required=True)
    parser.add_argument("--expected-foundation-revision", required=True)
    parser.add_argument("--expected-migration-head", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    result = freeze_family(
        repo_root=args.repo_root,
        source_root=args.source_root,
        input_manifest=args.input_manifest,
        expected_foundation_revision=args.expected_foundation_revision,
        expected_migration_head=args.expected_migration_head,
    )
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
