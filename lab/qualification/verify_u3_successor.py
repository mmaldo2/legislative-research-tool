"""Offline replay and portable closure for the append-only U3 v2 successor."""

from __future__ import annotations

import argparse
import tempfile
import zipfile
from pathlib import Path

from .canonical import sha256_bytes
from .gold_audit import AuthoritativeSourceAudit, audit_authoritative_xml_sample
from .source_snapshot import (
    SourceSnapshotManifest,
    canonical_document_bytes,
    load_source_snapshot,
    verify_phase1_evidence_root,
)
from .store import LocalAuthorityStore, atomic_write
from .u3_successor import (
    U3_SUCCESSOR_BLOCKERS,
    AuthoritativeItemAudit,
    SemanticContractAudit,
    ShortcutAudit,
    SuccessorBoundaryAudit,
    SuccessorCandidateLedger,
    SuccessorPairwiseSpec,
    TrainingExposureAudit,
    TrainingExposureFrame,
    U3SuccessorDependencyInventory,
    U3SuccessorEvidenceManifest,
    U3SuccessorEvidenceRoot,
    _verify_governing_commit,
    audit_authoritative_items,
    audit_semantic_contract,
    audit_shortcuts,
    audit_successor_boundaries,
    audit_training_exposure,
    build_successor_candidate_ledger,
    build_training_exposure_frame,
    regenerate_successor_items,
    source_audit_satisfies_spec,
    verify_successor_commit_order,
)
from .verify_u3 import _reachable_refs as predecessor_reachable_refs
from .verify_u3 import restore_portable_bundle as restore_predecessor_bundle


class U3SuccessorVerificationError(ValueError):
    pass


def _load_model(store: LocalAuthorityStore, ref, model_type):
    payload = store.get_bytes(ref)
    model = model_type.model_validate_json(payload)
    if payload != canonical_document_bytes(model):
        raise U3SuccessorVerificationError(f"noncanonical {model_type.__name__}")
    return model


def _verify_dependencies(
    inventory: U3SuccessorDependencyInventory,
    store: LocalAuthorityStore,
    repo: Path,
) -> None:
    try:
        import subprocess

        resolved = (
            subprocess.run(
                ["git", "rev-parse", inventory.implementation_commit_sha],
                cwd=repo,
                check=True,
                capture_output=True,
            )
            .stdout.decode("ascii")
            .strip()
        )
        for item in inventory.files:
            committed = subprocess.run(
                ["git", "show", f"{inventory.implementation_commit_sha}:{item.path}"],
                cwd=repo,
                check=True,
                capture_output=True,
            ).stdout
            if committed != store.get_bytes(item.artifact):
                raise U3SuccessorVerificationError(
                    f"implementation dependency {item.path} is stale or substituted"
                )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise U3SuccessorVerificationError(
            "cannot verify the committed U3 successor dependencies"
        ) from exc
    if resolved != inventory.implementation_commit_sha:
        raise U3SuccessorVerificationError("implementation commit did not resolve exactly")


def _predecessor_root_path(
    store: LocalAuthorityStore,
    manifest: U3SuccessorEvidenceManifest,
    directory: Path,
) -> Path:
    bundle_path = directory / "predecessor.zip"
    root_path = directory / "predecessor.json"
    atomic_write(bundle_path, store.get_bytes(manifest.predecessor_u3_bundle))
    atomic_write(root_path, store.get_bytes(manifest.predecessor_u3_root))
    restore_predecessor_bundle(bundle_path, store)
    return root_path


def verify_u3_successor_evidence_root(
    root_path: Path,
    store: LocalAuthorityStore,
    *,
    repo: Path = Path.cwd(),
) -> tuple[U3SuccessorEvidenceRoot, U3SuccessorEvidenceManifest, tuple[dict, ...]]:
    root_payload = root_path.read_bytes()
    root = U3SuccessorEvidenceRoot.model_validate_json(root_payload)
    if root_payload != canonical_document_bytes(root):
        raise U3SuccessorVerificationError("noncanonical U3 successor root")
    manifest = _load_model(store, root.evidence_manifest, U3SuccessorEvidenceManifest)
    if (
        root.blockers != manifest.blockers
        or root.substantive_u3_passed != manifest.substantive_u3_passed
        or root.blockers != U3_SUCCESSOR_BLOCKERS
    ):
        raise U3SuccessorVerificationError("U3 successor root and manifest disagree")
    dependency_inventory = _load_model(
        store, manifest.dependency_inventory, U3SuccessorDependencyInventory
    )
    if dependency_inventory.implementation_commit_sha != manifest.implementation_commit_sha:
        raise U3SuccessorVerificationError("implementation commit binding differs")
    _verify_dependencies(dependency_inventory, store, repo.resolve())
    verify_successor_commit_order(
        repo.resolve(), manifest.governing_commit_sha, manifest.implementation_commit_sha
    )
    spec_payload = store.get_bytes(manifest.spec)
    spec = SuccessorPairwiseSpec.model_validate_json(spec_payload)
    if spec_payload != canonical_document_bytes(spec):
        raise U3SuccessorVerificationError("noncanonical U3 successor spec")
    predicate_payload = store.get_bytes(manifest.predicate_authority)
    _verify_governing_commit(
        repo.resolve(), manifest.governing_commit_sha, spec_payload, predicate_payload
    )
    with tempfile.TemporaryDirectory() as raw:
        predecessor_path = _predecessor_root_path(store, manifest, Path(raw))
        predecessor_root, predecessor_manifest, _ = verify_phase1_evidence_root(
            predecessor_path, store
        )
    if store.get_bytes(manifest.predecessor_u3_root) != canonical_document_bytes(predecessor_root):
        raise U3SuccessorVerificationError("embedded predecessor root bytes differ")
    if (
        predecessor_manifest.source_snapshot != manifest.source_snapshot
        or predecessor_manifest.source_manifest != manifest.source_manifest
        or tuple(sorted(predecessor_manifest.training_inputs, key=lambda item: item.name))
        != manifest.training_inputs
    ):
        raise U3SuccessorVerificationError("successor substituted predecessor source or training")
    source_manifest = _load_model(store, manifest.source_manifest, SourceSnapshotManifest)
    if (
        manifest.source_snapshot.sha256 != spec.source_snapshot_sha256
        or manifest.source_manifest.sha256 != spec.source_manifest_sha256
    ):
        raise U3SuccessorVerificationError("successor source differs from frozen spec")
    snapshot = load_source_snapshot(source_manifest, store.get_bytes(manifest.source_snapshot))
    training_payloads = {
        item.name: store.get_bytes(item.artifact) for item in manifest.training_inputs
    }
    expected_frame = build_training_exposure_frame(training_payloads, spec)
    frame = _load_model(store, manifest.exposure_frame, TrainingExposureFrame)
    if frame != expected_frame:
        raise U3SuccessorVerificationError("training exposure frame replay differs")
    expected_ledger = build_successor_candidate_ledger(snapshot, spec, frame)
    ledger = _load_model(store, manifest.candidate_ledger, SuccessorCandidateLedger)
    if ledger != expected_ledger:
        raise U3SuccessorVerificationError("successor candidate ledger replay differs")
    items = regenerate_successor_items(snapshot, ledger)
    if store.get_bytes(manifest.regenerated_items) != canonical_document_bytes(items):
        raise U3SuccessorVerificationError("successor item regeneration differs")
    expected_exposure = audit_training_exposure(snapshot, ledger, frame)
    exposure = _load_model(store, manifest.exposure_audit, TrainingExposureAudit)
    if exposure != expected_exposure or not exposure.internally_passed:
        raise U3SuccessorVerificationError("training exposure audit replay failed")
    expected_boundary = audit_successor_boundaries(snapshot, ledger, spec)
    boundary = _load_model(store, manifest.boundary_audit, SuccessorBoundaryAudit)
    if boundary != expected_boundary or not boundary.passed:
        raise U3SuccessorVerificationError("boundary audit replay failed")
    expected_semantic = audit_semantic_contract(snapshot, boundary, spec)
    semantic = _load_model(store, manifest.semantic_contract_audit, SemanticContractAudit)
    if semantic != expected_semantic or not semantic.passed:
        raise U3SuccessorVerificationError("semantic contract replay failed")
    expected_shortcut = audit_shortcuts(snapshot, ledger, spec)
    shortcut = _load_model(store, manifest.shortcut_audit, ShortcutAudit)
    if shortcut != expected_shortcut or not shortcut.passed:
        raise U3SuccessorVerificationError("shortcut audit replay failed")
    source_audit = _load_model(store, manifest.authoritative_source_audit, AuthoritativeSourceAudit)
    raw_refs = {ref.sha256: ref for ref in source_audit.raw_artifacts}
    if set(raw_refs) != {check.raw_sha256 for check in source_audit.checks}:
        raise U3SuccessorVerificationError("authoritative raw XML refs are partial or extra")
    source_xml_by_event = {
        check.event_id: store.get_bytes(raw_refs[check.raw_sha256]) for check in source_audit.checks
    }
    expected_source = audit_authoritative_xml_sample(
        snapshot,
        xml_by_event=source_xml_by_event,
        sample_seed=spec.authoritative_sample_seed,
        required_sample_size=spec.authoritative_sample_size,
        sample_strata=spec.authoritative_sample_strata,
    )
    if source_audit != expected_source or not source_audit_satisfies_spec(source_audit, spec):
        raise U3SuccessorVerificationError("authoritative source audit replay failed")
    item = _load_model(store, manifest.authoritative_item_audit, AuthoritativeItemAudit)
    item_raw_refs = {entry.name: entry.artifact for entry in item.raw_artifacts}
    if tuple(item_raw_refs) != item.available_event_ids:
        raise U3SuccessorVerificationError("authoritative item raw XML mapping is noncanonical")
    xml_by_event = {
        event_id: store.get_bytes(item_raw_refs[event_id]) for event_id in item.available_event_ids
    }
    expected_item = audit_authoritative_items(snapshot, ledger, spec, xml_by_event=xml_by_event)
    if item != expected_item or not item.passed:
        raise U3SuccessorVerificationError("authoritative item census replay failed")
    if not set(source_xml_by_event) <= set(item.required_event_ids):
        raise U3SuccessorVerificationError(
            "authoritative source sample is not a subset of the item census"
        )
    if any(
        item_raw_refs[event_id].sha256 != sha256_bytes(payload)
        for event_id, payload in source_xml_by_event.items()
    ):
        raise U3SuccessorVerificationError("source and item audits bind different XML bytes")
    return root, manifest, items


def _reachable_refs(root_path: Path, store: LocalAuthorityStore):
    root = U3SuccessorEvidenceRoot.model_validate_json(root_path.read_bytes())
    manifest = U3SuccessorEvidenceManifest.model_validate_json(
        store.get_bytes(root.evidence_manifest)
    )
    refs = {
        ref.sha256: ref
        for ref in (
            root.evidence_manifest,
            manifest.predecessor_u3_root,
            manifest.predecessor_u3_bundle,
            manifest.spec,
            manifest.predicate_authority,
            manifest.dependency_inventory,
            manifest.source_snapshot,
            manifest.source_manifest,
            manifest.exposure_frame,
            manifest.candidate_ledger,
            manifest.regenerated_items,
            manifest.exposure_audit,
            manifest.semantic_contract_audit,
            manifest.authoritative_source_audit,
            manifest.authoritative_item_audit,
            manifest.boundary_audit,
            manifest.shortcut_audit,
            *(item.artifact for item in manifest.training_inputs),
        )
    }
    dependency = U3SuccessorDependencyInventory.model_validate_json(
        store.get_bytes(manifest.dependency_inventory)
    )
    refs.update({item.artifact.sha256: item.artifact for item in dependency.files})
    source_audit = AuthoritativeSourceAudit.model_validate_json(
        store.get_bytes(manifest.authoritative_source_audit)
    )
    refs.update({ref.sha256: ref for ref in source_audit.raw_artifacts})
    item_audit = AuthoritativeItemAudit.model_validate_json(
        store.get_bytes(manifest.authoritative_item_audit)
    )
    refs.update({item.artifact.sha256: item.artifact for item in item_audit.raw_artifacts})
    with tempfile.TemporaryDirectory() as raw:
        predecessor_path = Path(raw) / "predecessor.json"
        atomic_write(predecessor_path, store.get_bytes(manifest.predecessor_u3_root))
        refs.update(
            {ref.sha256: ref for ref in predecessor_reachable_refs(predecessor_path, store)}
        )
    return tuple(refs[digest] for digest in sorted(refs))


def create_portable_bundle(root_path: Path, store: LocalAuthorityStore, bundle_path: Path) -> None:
    refs = _reachable_refs(root_path, store)
    if not refs:
        raise U3SuccessorVerificationError("cannot bundle an empty U3 successor closure")
    bundle_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(bundle_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for ref in refs:
            payload = store.get_bytes(ref)
            if sha256_bytes(payload) != ref.sha256:
                raise U3SuccessorVerificationError(
                    f"CAS object {ref.sha256} is corrupt before bundling"
                )
            info = zipfile.ZipInfo(f"sha256/{ref.sha256[:2]}/{ref.sha256}", (1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            zf.writestr(info, payload, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)


def restore_portable_bundle(bundle_path: Path, store: LocalAuthorityStore) -> None:
    with zipfile.ZipFile(bundle_path) as zf:
        names = sorted(zf.namelist())
        if len(names) != len(set(names)):
            raise U3SuccessorVerificationError("duplicate U3 successor bundle member")
        for name in names:
            parts = Path(name).parts
            if len(parts) != 3 or parts[0] != "sha256" or parts[1] != parts[2][:2]:
                raise U3SuccessorVerificationError(
                    f"unsafe or malformed U3 successor bundle member {name!r}"
                )
            payload = zf.read(name)
            if sha256_bytes(payload) != parts[2]:
                raise U3SuccessorVerificationError(
                    f"U3 successor bundle member {name!r} failed digest verification"
                )
            store.put_bytes(payload)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--store", type=Path, required=True)
    parser.add_argument("--bundle", type=Path)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    args = parser.parse_args()
    store = LocalAuthorityStore(args.store)
    if args.bundle:
        restore_portable_bundle(args.bundle, store)
    root, manifest, items = verify_u3_successor_evidence_root(args.root, store, repo=args.repo)
    print(
        f"verified U3 successor {root.qualification_state}: {len(items)} items, "
        f"substantive_pass={manifest.substantive_u3_passed}; blockers={manifest.blockers}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
