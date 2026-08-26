"""Portable database-free verifier for corrected U5r1 grounding coverage."""

from __future__ import annotations

import argparse
import tempfile
import zipfile
from pathlib import Path

from .canonical import sha256_bytes
from .models import ArtifactRef
from .source_snapshot import canonical_document_bytes
from .store import ArtifactCorruptionError, LocalAuthorityStore, atomic_write
from .u5_evidence import (
    U5CoverageAssessmentSet,
    U5MutationReport,
    U5OutcomeContract,
    U5VerificationReport,
)
from .u5_successor import (
    U4_BUNDLE_PATH,
    U4_EVIDENCE_COMMIT_SHA,
    U4_MANIFEST_SHA256,
    U4_ROOT_PATH,
    U5SuccessorDependencyInventory,
    U5SuccessorError,
    U5SuccessorEvidenceManifest,
    U5SuccessorEvidenceRoot,
    U5SuccessorNotApplicableSet,
    U5SuccessorProfile,
    build_u5_successor_evidence,
    verify_profile_commit,
    verify_u5_successor_dependencies,
)
from .verify_u4_successor import restore_portable_bundle as restore_u4_bundle
from .verify_u4_successor import verify_u4_successor_evidence_root


class U5SuccessorVerificationError(ValueError):
    pass


def _load_model(store: LocalAuthorityStore, ref: ArtifactRef, model_type):
    payload = store.get_bytes(ref)
    model = model_type.model_validate_json(payload)
    if payload != canonical_document_bytes(model):
        raise U5SuccessorVerificationError(f"noncanonical {model_type.__name__}")
    return model


def _reachable_refs(root_path: Path, store: LocalAuthorityStore) -> tuple[ArtifactRef, ...]:
    root = U5SuccessorEvidenceRoot.model_validate_json(root_path.read_bytes())
    manifest = _load_model(store, root.evidence_manifest, U5SuccessorEvidenceManifest)
    inventory = _load_model(store, manifest.dependency_inventory, U5SuccessorDependencyInventory)
    refs = {
        ref.sha256: ref
        for ref in (
            root.evidence_manifest,
            manifest.profile,
            manifest.dependency_inventory,
            manifest.u4_root,
            manifest.u4_bundle,
            manifest.not_applicable,
            manifest.assessments,
            manifest.mutation_report,
            manifest.outcome_contract,
            *(binding.u4_trace for binding in manifest.coverage_bindings),
            *(binding.certificate for binding in manifest.coverage_bindings),
            *(binding.expected_records for binding in manifest.coverage_bindings),
            *(item.artifact for item in inventory.files),
        )
    }
    exclusions = _load_model(store, manifest.not_applicable, U5SuccessorNotApplicableSet)
    refs.update({item.u4_trace.sha256: item.u4_trace for item in exclusions.items})
    return tuple(refs[digest] for digest in sorted(refs))


def create_portable_bundle(root_path: Path, store: LocalAuthorityStore, bundle_path: Path) -> None:
    refs = _reachable_refs(root_path, store)
    if not refs:
        raise U5SuccessorVerificationError("cannot bundle an empty U5 successor closure")
    bundle_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(bundle_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for ref in refs:
            payload = store.get_bytes(ref)
            if sha256_bytes(payload) != ref.sha256:
                raise U5SuccessorVerificationError("corrupt U5 successor CAS object")
            info = zipfile.ZipInfo(f"sha256/{ref.sha256[:2]}/{ref.sha256}", (1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            zf.writestr(info, payload, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)


def restore_portable_bundle(
    bundle_path: Path, store: LocalAuthorityStore, root_path: Path | None = None
) -> None:
    with zipfile.ZipFile(bundle_path) as zf:
        infos = zf.infolist()
        names = [info.filename for info in infos]
        if not infos:
            raise U5SuccessorVerificationError("U5 successor bundle is empty")
        if len(names) != len(set(names)):
            raise U5SuccessorVerificationError("U5 successor bundle has duplicate members")
        for info in infos:
            parts = Path(info.filename).parts
            if len(parts) != 3 or parts[0] != "sha256" or parts[1] != parts[2][:2]:
                raise U5SuccessorVerificationError(
                    f"unsafe or malformed U5 successor member {info.filename!r}"
                )
            payload = zf.read(info)
            if sha256_bytes(payload) != parts[2]:
                raise U5SuccessorVerificationError(
                    f"U5 successor member {info.filename!r} failed digest"
                )
            store.put_bytes(payload)
    if root_path is not None:
        try:
            expected = {
                f"sha256/{ref.sha256[:2]}/{ref.sha256}" for ref in _reachable_refs(root_path, store)
            }
        except (ArtifactCorruptionError, FileNotFoundError) as exc:
            raise U5SuccessorVerificationError("U5 successor bundle is incomplete") from exc
        if set(names) != expected:
            raise U5SuccessorVerificationError("U5 successor bundle member set is not exact")


def _profile_from_bytes(payload: bytes) -> U5SuccessorProfile:
    profile = U5SuccessorProfile.model_validate_json(payload)
    if payload != canonical_document_bytes(profile):
        raise U5SuccessorVerificationError("noncanonical embedded U5 successor profile")
    return profile


def _verify_predecessor(
    manifest: U5SuccessorEvidenceManifest,
    store: LocalAuthorityStore,
    repo: Path,
):
    root_bytes = store.get_bytes(manifest.u4_root)
    bundle_bytes = store.get_bytes(manifest.u4_bundle)
    from .u5_successor import _git_show

    if _git_show(repo, U4_EVIDENCE_COMMIT_SHA, U4_ROOT_PATH) != root_bytes:
        raise U5SuccessorVerificationError("embedded U4 root differs from adopted commit")
    if _git_show(repo, U4_EVIDENCE_COMMIT_SHA, U4_BUNDLE_PATH) != bundle_bytes:
        raise U5SuccessorVerificationError("embedded U4 bundle differs from adopted commit")
    with tempfile.TemporaryDirectory() as raw:
        directory = Path(raw)
        root_path = directory / "u4-root.json"
        bundle_path = directory / "u4-bundle.zip"
        atomic_write(root_path, root_bytes)
        atomic_write(bundle_path, bundle_bytes)
        u4_store = LocalAuthorityStore(directory / "u4-store")
        restore_u4_bundle(bundle_path, u4_store, root_path)
        root, predecessor, counts = verify_u4_successor_evidence_root(
            root_path, u4_store, repo=repo
        )
        if root.evidence_manifest.sha256 != U4_MANIFEST_SHA256:
            raise U5SuccessorVerificationError("embedded U4 manifest identity differs")
        if predecessor.blockers != manifest.blockers:
            raise U5SuccessorVerificationError("U5 blockers differ from verified U4")
        return predecessor, counts


def verify_u5_successor_evidence_root(
    root_path: Path,
    store: LocalAuthorityStore,
    *,
    repo: Path = Path.cwd(),
) -> tuple[U5SuccessorEvidenceRoot, U5SuccessorEvidenceManifest, U5VerificationReport]:
    repo = repo.resolve()
    root_payload = root_path.read_bytes()
    root = U5SuccessorEvidenceRoot.model_validate_json(root_payload)
    if root_payload != canonical_document_bytes(root):
        raise U5SuccessorVerificationError("noncanonical U5 successor root")
    manifest = _load_model(store, root.evidence_manifest, U5SuccessorEvidenceManifest)
    if root.blockers != manifest.blockers or root.u4_root_sha256 != manifest.u4_root_sha256:
        raise U5SuccessorVerificationError("U5 successor root and manifest disagree")
    profile_payload = store.get_bytes(manifest.profile)
    profile = _profile_from_bytes(profile_payload)
    if (
        manifest.implementation_commit_sha != profile.implementation_commit_sha
        or manifest.u4_evidence_commit_sha != profile.u4_evidence_commit_sha
        or manifest.u4_root_sha256 != profile.u4_root_sha256
        or manifest.u4_bundle_sha256 != profile.u4_bundle_sha256
        or manifest.u4_manifest_sha256 != profile.u4_manifest_sha256
        or manifest.blockers != profile.retained_blockers
    ):
        raise U5SuccessorVerificationError("U5 successor manifest differs from its profile")
    try:
        verify_profile_commit(repo, manifest.profile_commit_sha, profile_payload, profile)
    except U5SuccessorError as exc:
        raise U5SuccessorVerificationError(str(exc)) from exc
    inventory = _load_model(store, manifest.dependency_inventory, U5SuccessorDependencyInventory)
    if inventory.implementation_commit_sha != manifest.implementation_commit_sha:
        raise U5SuccessorVerificationError("U5 successor implementation binding differs")
    try:
        verify_u5_successor_dependencies(inventory, store, repo, require_current_checkout=False)
    except U5SuccessorError as exc:
        raise U5SuccessorVerificationError(str(exc)) from exc
    try:
        verify_u5_successor_dependencies(inventory, store, repo)
        current_checkout_matches = True
    except U5SuccessorError:
        current_checkout_matches = False
    predecessor, counts = _verify_predecessor(manifest, store, repo)
    if counts != {
        "selected_answerable": 30,
        "heldout_answerable": 23,
        "selected_ambiguity": 7,
    }:
        raise U5SuccessorVerificationError("verified U4 predecessor population differs")

    assessments = _load_model(store, manifest.assessments, U5CoverageAssessmentSet)
    exclusions = _load_model(store, manifest.not_applicable, U5SuccessorNotApplicableSet)
    mutations = _load_model(store, manifest.mutation_report, U5MutationReport)
    _load_model(store, manifest.outcome_contract, U5OutcomeContract)
    assessment_ids = tuple(item.candidate_id for item in assessments.items)
    coverage_ids = tuple(item.candidate_id for item in manifest.coverage_bindings)
    if assessment_ids != coverage_ids:
        raise U5SuccessorVerificationError("U5 coverage bindings and assessments differ")
    coverage_by_id = {item.candidate_id: item for item in manifest.coverage_bindings}
    exclusion_by_id = {item.candidate_id: item for item in exclusions.items}
    u4_by_id = {item.candidate_id: item for item in predecessor.trace_bindings}
    if set(coverage_by_id) | set(exclusion_by_id) != set(u4_by_id):
        raise U5SuccessorVerificationError("U5 successor does not explicitly partition U4")
    if set(coverage_by_id) & set(exclusion_by_id):
        raise U5SuccessorVerificationError("U5 successor coverage and exclusions overlap")
    for candidate_id, binding in coverage_by_id.items():
        predecessor_binding = u4_by_id[candidate_id]
        if (
            binding.u4_trace != predecessor_binding.trace
            or binding.prompt_sha256 != predecessor_binding.prompt_sha256
            or binding.cohort != predecessor_binding.cohort
        ):
            raise U5SuccessorVerificationError("U5 answerable binding differs from U4")
    for candidate_id, exclusion in exclusion_by_id.items():
        predecessor_binding = u4_by_id[candidate_id]
        if (
            exclusion.u4_trace != predecessor_binding.trace
            or exclusion.prompt_sha256 != predecessor_binding.prompt_sha256
            or predecessor_binding.cohort != "selected_ambiguity"
        ):
            raise U5SuccessorVerificationError("U5 ambiguity exclusion differs from U4")

    if current_checkout_matches:
        with tempfile.TemporaryDirectory() as raw:
            directory = Path(raw)
            u4_root = directory / "u4-root.json"
            u4_bundle = directory / "u4-bundle.zip"
            profile_path = directory / "profile.json"
            atomic_write(u4_root, store.get_bytes(manifest.u4_root))
            atomic_write(u4_bundle, store.get_bytes(manifest.u4_bundle))
            atomic_write(profile_path, profile_payload)
            rebuilt = build_u5_successor_evidence(
                repo=repo,
                store=LocalAuthorityStore(directory / "rebuilt-store"),
                profile_path=profile_path,
                profile_commit_sha=manifest.profile_commit_sha,
                u4_root_path=u4_root,
                u4_bundle_path=u4_bundle,
            )
        if rebuilt.root != root or rebuilt.manifest != manifest:
            raise U5SuccessorVerificationError("offline U5 successor regeneration differs")
        if rebuilt.relevant_records_checked != mutations.record_deletion_implications_checked:
            raise U5SuccessorVerificationError("U5 successor removal count differs on replay")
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
    root, manifest, report = verify_u5_successor_evidence_root(args.root, store, repo=args.repo)
    print(
        f"verified U5 successor {root.qualification_state}: 30 selected, 23 heldout, "
        f"7 typed not-applicable ambiguity refusals; "
        f"removals={report.record_deletion_implications_rejected}; blockers={manifest.blockers}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
