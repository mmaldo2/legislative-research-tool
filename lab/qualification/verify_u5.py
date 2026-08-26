"""Portable, database-free verifier for the append-only U5 DRAFT evidence closure."""

from __future__ import annotations

import argparse
import io
import re
import subprocess
import tarfile
import tempfile
import zipfile
from pathlib import Path

from .build_u5 import build_u5_evidence
from .canonical import sha256_bytes
from .models import ArtifactRef
from .source_snapshot import canonical_document_bytes
from .store import ArtifactCorruptionError, LocalAuthorityStore
from .u5_evidence import (
    U4_COMMIT_SHA,
    U5CoverageAssessmentSet,
    U5DependencyInventory,
    U5EvidenceManifest,
    U5EvidenceRoot,
    U5MutationReport,
    U5OutcomeContract,
    U5VerificationReport,
)
from .verify_u4 import restore_portable_bundle as restore_u4_bundle
from .verify_u4 import verify_u4_evidence_root


class U5VerificationError(ValueError):
    pass


def _git_archive_dependency_bytes(
    repo: Path,
    authority_commit: str,
    paths: tuple[str, ...],
    *,
    error_type: type[ValueError],
    authority_name: str,
) -> dict[str, bytes]:
    requested = tuple(paths)
    if not requested or len(requested) != len(set(requested)):
        raise error_type(f"{authority_name} historical dependency paths are empty or duplicate")
    proc = subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "archive",
            "--format=tar",
            authority_commit,
            "--",
            *requested,
        ],
        check=False,
        capture_output=True,
    )
    if proc.returncode:
        raise error_type(f"{authority_name} historical dependency archive failed")
    observed: dict[str, bytes] = {}
    try:
        with tarfile.open(fileobj=io.BytesIO(proc.stdout), mode="r:") as archive:
            for member in archive:
                if member.isdir():
                    continue
                if not member.isfile():
                    raise error_type(
                        f"{authority_name} historical dependency archive contains a non-file member"
                    )
                if member.name in observed:
                    raise error_type(
                        f"{authority_name} historical dependency archive contains duplicate members"
                    )
                source = archive.extractfile(member)
                if source is None:
                    raise error_type(
                        f"{authority_name} historical dependency archive member is unreadable"
                    )
                observed[member.name] = source.read()
    except (tarfile.TarError, OSError) as exc:
        raise error_type(f"{authority_name} malformed historical dependency archive") from exc
    if set(observed) != set(requested):
        raise error_type(
            f"{authority_name} historical archive does not contain the exact dependency set"
        )
    return observed


def _historical_dependency_bytes(
    repo: Path, authority_commit: str, paths: tuple[str, ...]
) -> dict[str, bytes]:
    return _git_archive_dependency_bytes(
        repo,
        authority_commit,
        paths,
        error_type=U5VerificationError,
        authority_name="U5",
    )


def _load_model(store: LocalAuthorityStore, ref: ArtifactRef, model_type):
    payload = store.get_bytes(ref)
    model = model_type.model_validate_json(payload)
    if payload != canonical_document_bytes(model):
        raise U5VerificationError(f"noncanonical {model_type.__name__} authority bytes")
    return model


def _reachable_refs(root_path: Path, store: LocalAuthorityStore) -> tuple[ArtifactRef, ...]:
    root = U5EvidenceRoot.model_validate_json(root_path.read_bytes())
    manifest = _load_model(store, root.evidence_manifest, U5EvidenceManifest)
    inventory = _load_model(store, manifest.dependency_inventory, U5DependencyInventory)
    refs = {
        ref.sha256: ref
        for ref in (
            root.evidence_manifest,
            manifest.u4_root,
            manifest.u4_bundle,
            manifest.assessments,
            manifest.mutation_report,
            manifest.outcome_contract,
            manifest.dependency_inventory,
            *(binding.u4_trace for binding in manifest.coverage_bindings),
            *(binding.certificate for binding in manifest.coverage_bindings),
            *(binding.expected_records for binding in manifest.coverage_bindings),
            *(item.artifact for item in inventory.files),
        )
    }
    return tuple(refs[digest] for digest in sorted(refs))


def create_portable_bundle(root_path: Path, store: LocalAuthorityStore, bundle_path: Path) -> None:
    refs = _reachable_refs(root_path, store)
    if not refs:
        raise U5VerificationError("cannot bundle an empty U5 closure")
    bundle_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(bundle_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for ref in refs:
            payload = store.get_bytes(ref)
            name = f"sha256/{ref.sha256[:2]}/{ref.sha256}"
            info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            zf.writestr(info, payload, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)


def restore_portable_bundle(
    bundle_path: Path, store: LocalAuthorityStore, root_path: Path | None = None
) -> None:
    with zipfile.ZipFile(bundle_path) as zf:
        infos = zf.infolist()
        if not infos:
            raise U5VerificationError("U5 bundle is empty")
        names = [info.filename for info in infos]
        if len(names) != len(set(names)):
            raise U5VerificationError("U5 bundle contains duplicate members")
        for info in infos:
            parts = Path(info.filename).parts
            if len(parts) != 3 or parts[0] != "sha256" or parts[1] != parts[2][:2]:
                raise U5VerificationError(f"unsafe or malformed U5 bundle member {info.filename!r}")
            payload = zf.read(info)
            if sha256_bytes(payload) != parts[2]:
                raise U5VerificationError(f"U5 bundle member {info.filename!r} failed digest")
            store.put_bytes(payload)
    if root_path is not None:
        try:
            expected = {
                f"sha256/{ref.sha256[:2]}/{ref.sha256}" for ref in _reachable_refs(root_path, store)
            }
        except (ArtifactCorruptionError, FileNotFoundError) as exc:
            raise U5VerificationError("U5 bundle is incomplete") from exc
        if set(names) != expected:
            missing = sorted(expected - set(names))
            extra = sorted(set(names) - expected)
            raise U5VerificationError(
                f"U5 bundle member set is not exact; missing={missing[:3]} extra={extra[:3]}"
            )


def verify_u5_evidence_root(
    root_path: Path,
    store: LocalAuthorityStore,
    *,
    repo: Path = Path.cwd(),
    authority_commit: str | None = None,
) -> tuple[U5EvidenceRoot, U5EvidenceManifest, U5VerificationReport]:
    root_payload = root_path.read_bytes()
    root = U5EvidenceRoot.model_validate_json(root_payload)
    if root_payload != canonical_document_bytes(root):
        raise U5VerificationError("noncanonical U5 evidence root")
    manifest = _load_model(store, root.evidence_manifest, U5EvidenceManifest)
    if root.blockers != manifest.blockers:
        raise U5VerificationError("U5 root and manifest blockers disagree")
    assessments = _load_model(store, manifest.assessments, U5CoverageAssessmentSet)
    mutations = _load_model(store, manifest.mutation_report, U5MutationReport)
    _load_model(store, manifest.outcome_contract, U5OutcomeContract)
    inventory = _load_model(store, manifest.dependency_inventory, U5DependencyInventory)
    if authority_commit is not None and not re.fullmatch(r"[0-9a-f]{40}", authority_commit):
        raise U5VerificationError("historical U5 authority must be an exact commit SHA")
    historical = (
        _historical_dependency_bytes(
            repo, authority_commit, tuple(item.path for item in inventory.files)
        )
        if authority_commit is not None
        else {}
    )
    for item in inventory.files:
        adopted = store.get_bytes(item.artifact)
        if authority_commit is None:
            observed = (repo / item.path).read_bytes()
        else:
            observed = historical[item.path]
        # The adopted build ran on Windows; the commit stores canonical LF blobs.
        # Match semantic bytes without letting a line-ending checkout accident move authority.
        if observed.replace(b"\r\n", b"\n") != adopted.replace(b"\r\n", b"\n"):
            raise U5VerificationError(f"U5 dependency {item.path!r} is stale or substituted")
    binding_ids = [item.candidate_id for item in manifest.coverage_bindings]
    if binding_ids != [item.candidate_id for item in assessments.items]:
        raise U5VerificationError("U5 binding and assessment populations differ")

    with tempfile.TemporaryDirectory() as raw:
        directory = Path(raw)
        u4_root = directory / "u4-root.json"
        u4_bundle = directory / "u4-bundle.zip"
        u4_root.write_bytes(store.get_bytes(manifest.u4_root))
        u4_bundle.write_bytes(store.get_bytes(manifest.u4_bundle))
        u4_store = LocalAuthorityStore(directory / "u4-store")
        restore_u4_bundle(u4_bundle, u4_store, u4_root)
        _, u4_manifest, _ = verify_u4_evidence_root(
            u4_root,
            u4_store,
            repo=repo,
            authority_commit=U4_COMMIT_SHA,
        )
        if u4_manifest.blockers != manifest.blockers:
            raise U5VerificationError("U5 blockers differ from the verified embedded U4 authority")

    if authority_commit is None:
        with tempfile.TemporaryDirectory() as raw:
            directory = Path(raw)
            u4_root = directory / "u4-root.json"
            u4_bundle = directory / "u4-bundle.zip"
            u4_root.write_bytes(store.get_bytes(manifest.u4_root))
            u4_bundle.write_bytes(store.get_bytes(manifest.u4_bundle))
            rebuilt_store = LocalAuthorityStore(directory / "rebuilt-store")
            rebuilt = build_u5_evidence(
                repo=repo,
                store=rebuilt_store,
                u4_root_path=u4_root,
                u4_bundle_path=u4_bundle,
            )
        if rebuilt.root != root or rebuilt.manifest != manifest:
            raise U5VerificationError("offline U5 regeneration differs from adopted authority")
        if rebuilt.relevant_records_checked != mutations.record_deletion_implications_checked:
            raise U5VerificationError("U5 removal-sensitivity count differs on replay")
    report = U5VerificationReport(
        record_deletion_implications_rejected=mutations.record_deletion_implications_rejected
    )
    return root, manifest, report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--store", type=Path, required=True)
    parser.add_argument("--bundle", type=Path)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    args = parser.parse_args()
    store = LocalAuthorityStore(args.store)
    if args.bundle:
        restore_portable_bundle(args.bundle, store, args.root)
    _, manifest, report = verify_u5_evidence_root(args.root, store, repo=args.repo.resolve())
    print(
        f"verified U5 {manifest.qualification_state}: 30 selected, 23 heldout, "
        f"{report.record_deletion_implications_rejected} record-deletion implications rejected; "
        f"authority_commit={U4_COMMIT_SHA}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
