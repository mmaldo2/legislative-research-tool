"""Offline verifier for the named Phase-1 U3 DRAFT evidence closure."""

from __future__ import annotations

import argparse
import zipfile
from pathlib import Path

from .canonical import sha256_bytes
from .gold_audit import AuthoritativeSourceAudit
from .source_snapshot import Phase1EvidenceManifest, Phase1EvidenceRoot, verify_phase1_evidence_root
from .store import LocalAuthorityStore


def _reachable_refs(root_path: Path, store: LocalAuthorityStore):
    root = Phase1EvidenceRoot.model_validate_json(root_path.read_bytes())
    manifest = Phase1EvidenceManifest.model_validate_json(store.get_bytes(root.evidence_manifest))
    refs = {
        ref.sha256: ref
        for ref in (
            root.evidence_manifest,
            manifest.source_snapshot,
            manifest.source_manifest,
            manifest.base_spec,
            manifest.effective_spec,
            manifest.candidate_ledger,
            manifest.regenerated_items,
            manifest.method_audit,
            manifest.boundary_audit,
            manifest.authoritative_source_audit,
            manifest.dependency_inventory,
            *(item.artifact for item in manifest.training_inputs),
            *manifest.historical_intake,
        )
    }
    authoritative = AuthoritativeSourceAudit.model_validate_json(
        store.get_bytes(manifest.authoritative_source_audit)
    )
    refs.update({ref.sha256: ref for ref in authoritative.raw_artifacts})
    return tuple(refs[digest] for digest in sorted(refs))


def create_portable_bundle(root_path: Path, store: LocalAuthorityStore, bundle_path: Path) -> None:
    """Package a fresh exact CAS closure with deterministic member metadata."""
    refs = _reachable_refs(root_path, store)
    if not refs:
        raise RuntimeError("cannot bundle an empty U3 authority store")
    bundle_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(bundle_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for ref in refs:
            digest = ref.sha256
            payload = store.get_bytes(ref)
            if sha256_bytes(payload) != digest:
                raise RuntimeError(f"CAS object {digest} is corrupt before bundling")
            info = zipfile.ZipInfo(f"sha256/{digest[:2]}/{digest}", (1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            zf.writestr(info, payload, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)


def restore_portable_bundle(bundle_path: Path, store: LocalAuthorityStore) -> None:
    with zipfile.ZipFile(bundle_path) as zf:
        for name in sorted(zf.namelist()):
            parts = Path(name).parts
            if len(parts) != 3 or parts[0] != "sha256" or parts[1] != parts[2][:2]:
                raise RuntimeError(f"unsafe or malformed U3 bundle member {name!r}")
            payload = zf.read(name)
            if sha256_bytes(payload) != parts[2]:
                raise RuntimeError(f"U3 bundle member {name!r} failed digest verification")
            store.put_bytes(payload)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--store", type=Path, required=True)
    parser.add_argument("--bundle", type=Path)
    args = parser.parse_args()
    store = LocalAuthorityStore(args.store)
    if args.bundle:
        restore_portable_bundle(args.bundle, store)
    root, manifest, items = verify_phase1_evidence_root(args.root, store)
    print(
        f"verified {root.task_id} {root.qualification_state}: "
        f"{len(items)} answerable items; {len(manifest.blockers)} blockers"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
