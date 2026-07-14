"""Portable verifier for the U7 delta closure.

The delta contains only U7 objects.  U6 is independently authenticated from Git by the
scalar predecessor descriptor; it is deliberately absent from the U7 ZIP.
"""

from __future__ import annotations

import argparse
import re
import tempfile
import zipfile
from pathlib import Path

from .canonical import sha256_bytes
from .models import ArtifactRef
from .store import ArtifactCorruptionError, LocalAuthorityStore
from .u7_experiment_contract import (
    U7_BLOCKERS,
    U7_SUCCESSOR_SEQUENCE,
    U7ContractError,
    U7DependencyInventory,
    U7EvidenceManifest,
    U7EvidenceRoot,
    U7ExperimentProfile,
    U7MutationReport,
    build_u7_evidence,
    canonical_document_bytes,
    git_show,
    require_u3_population_lineage,
    verify_historical_u6_lineage,
    verify_u7_commit_order,
    verify_u7_dependencies,
)


class U7VerificationError(ValueError):
    """Raised when U7 delta evidence is incomplete or substituted."""


def _load_document(store: LocalAuthorityStore, ref: ArtifactRef, model_type):
    payload = store.get_bytes(ref)
    model = model_type.model_validate_json(payload)
    if payload != canonical_document_bytes(model):
        raise U7VerificationError(f"noncanonical {model_type.__name__}")
    return model


def load_u7_closure(root_path: Path, store: LocalAuthorityStore):
    payload = root_path.read_bytes()
    root = U7EvidenceRoot.model_validate_json(payload)
    if payload != canonical_document_bytes(root):
        raise U7VerificationError("noncanonical U7 root")
    manifest = _load_document(store, root.evidence_manifest, U7EvidenceManifest)
    return root, manifest


def reachable_u7_refs(root_path: Path, store: LocalAuthorityStore) -> tuple[ArtifactRef, ...]:
    root, manifest = load_u7_closure(root_path, store)
    inventory = _load_document(store, manifest.dependency_inventory, U7DependencyInventory)
    refs = {
        ref.sha256: ref
        for ref in (
            root.evidence_manifest,
            manifest.spec,
            manifest.profile,
            manifest.prereg,
            manifest.schedule,
            manifest.apparatus_smoke_prompt,
            manifest.apparatus_smoke_gold,
            manifest.compiled_plan,
            manifest.claim_mapping,
            manifest.mutation_report,
            manifest.dependency_inventory,
            *(item.artifact for item in inventory.files),
        )
    }
    # The historical U6 root and bundle are intentionally scalar-only and absent here.
    historical = {root.predecessor.root_sha256, root.predecessor.bundle_sha256}
    if historical.intersection(refs):
        raise U7VerificationError("U7 delta re-embeds a historical U6 root or bundle")
    return tuple(refs[digest] for digest in sorted(refs))


def create_u7_delta_bundle(root_path: Path, store: LocalAuthorityStore, bundle_path: Path) -> None:
    refs = reachable_u7_refs(root_path, store)
    if not refs:
        raise U7VerificationError("cannot create an empty U7 delta")
    bundle_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(bundle_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for ref in refs:
            payload = store.get_bytes(ref)
            info = zipfile.ZipInfo(
                f"sha256/{ref.sha256[:2]}/{ref.sha256}",
                (1980, 1, 1, 0, 0, 0),
            )
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            zf.writestr(info, payload, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)


def restore_u7_delta_bundle(
    bundle_path: Path,
    store: LocalAuthorityStore,
    root_path: Path | None = None,
) -> None:
    staged: list[bytes] = []
    with zipfile.ZipFile(bundle_path) as zf:
        infos = zf.infolist()
        names = [item.filename for item in infos]
        if not infos:
            raise U7VerificationError("U7 delta is empty")
        if len(names) != len(set(names)):
            raise U7VerificationError("U7 delta has duplicate members")
        if names != sorted(names):
            raise U7VerificationError("U7 delta member order is noncanonical")
        for info in infos:
            match = re.fullmatch(r"sha256/([0-9a-f]{2})/([0-9a-f]{64})", info.filename)
            if match is None or match.group(1) != match.group(2)[:2]:
                raise U7VerificationError(f"unsafe or malformed U7 delta member {info.filename!r}")
            payload = zf.read(info)
            if sha256_bytes(payload) != match.group(2):
                raise U7VerificationError("U7 delta member failed its digest")
            staged.append(payload)
    # Validate all member bytes before publishing any object.
    for payload in staged:
        store.put_bytes(payload)
    if root_path is not None:
        try:
            expected = {
                f"sha256/{ref.sha256[:2]}/{ref.sha256}"
                for ref in reachable_u7_refs(root_path, store)
            }
        except (ArtifactCorruptionError, FileNotFoundError) as exc:
            raise U7VerificationError("U7 delta is incomplete") from exc
        if set(names) != expected:
            raise U7VerificationError("U7 delta member set is not exact")


def verify_u7_evidence_root(
    root_path: Path,
    store: LocalAuthorityStore,
    *,
    repo: Path = Path.cwd(),
    evidence_commit_sha: str = "HEAD",
) -> tuple[U7EvidenceRoot, U7EvidenceManifest]:
    repo = repo.resolve()
    root, manifest = load_u7_closure(root_path, store)
    if (
        root.predecessor != manifest.predecessor
        or root.blockers != manifest.blockers
        or root.successor_sequence != manifest.successor_sequence
        or root.blockers != U7_BLOCKERS
        or root.successor_sequence != U7_SUCCESSOR_SEQUENCE
    ):
        raise U7VerificationError("U7 root and manifest authority disagree")
    try:
        predecessor, u3_population = verify_historical_u6_lineage(repo)
    except U7ContractError as exc:
        raise U7VerificationError(str(exc)) from exc
    if predecessor != root.predecessor:
        raise U7VerificationError("U7 scalar predecessor descriptor is substituted")

    spec_bytes = store.get_bytes(manifest.spec)
    profile_bytes = store.get_bytes(manifest.profile)
    prereg_bytes = store.get_bytes(manifest.prereg)
    schedule_bytes = store.get_bytes(manifest.schedule)
    smoke_prompt_bytes = store.get_bytes(manifest.apparatus_smoke_prompt)
    smoke_gold_bytes = store.get_bytes(manifest.apparatus_smoke_gold)
    if spec_bytes != git_show(repo, manifest.spec_commit_sha, manifest.spec_path):
        raise U7VerificationError("U7 spec differs from its governing commit")
    if profile_bytes != git_show(repo, manifest.profile_commit_sha, manifest.profile_path):
        raise U7VerificationError("U7 profile differs from its governing commit")
    profile = U7ExperimentProfile.model_validate_json(profile_bytes)
    if prereg_bytes != git_show(repo, profile.prereg_commit_sha, manifest.prereg_path):
        raise U7VerificationError("U7 preregistration differs from its governing commit")
    if schedule_bytes != git_show(repo, manifest.spec_commit_sha, manifest.schedule_path):
        raise U7VerificationError("U7 schedule differs from its governing commit")
    if smoke_prompt_bytes != git_show(
        repo, manifest.spec_commit_sha, manifest.apparatus_smoke_prompt_path
    ):
        raise U7VerificationError("U7 apparatus-smoke prompt differs from its governing commit")
    if smoke_gold_bytes != git_show(
        repo, manifest.spec_commit_sha, manifest.apparatus_smoke_gold_path
    ):
        raise U7VerificationError("U7 apparatus-smoke gold differs from its governing commit")
    current_spec = (repo / manifest.spec_path).read_bytes()
    current_profile = (repo / manifest.profile_path).read_bytes()
    if current_spec != spec_bytes:
        raise U7VerificationError("U7 runtime spec differs from its governing commit")
    if current_profile != profile_bytes:
        raise U7VerificationError("U7 runtime profile differs from its governing commit")
    if (repo / manifest.prereg_path).read_bytes() != prereg_bytes:
        raise U7VerificationError("U7 runtime preregistration differs from its governing commit")
    if (repo / manifest.schedule_path).read_bytes() != schedule_bytes:
        raise U7VerificationError("U7 runtime schedule differs from its governing commit")
    if (repo / manifest.apparatus_smoke_prompt_path).read_bytes() != smoke_prompt_bytes:
        raise U7VerificationError(
            "U7 runtime apparatus-smoke prompt differs from its governing commit"
        )
    if (repo / manifest.apparatus_smoke_gold_path).read_bytes() != smoke_gold_bytes:
        raise U7VerificationError(
            "U7 runtime apparatus-smoke gold differs from its governing commit"
        )
    from .experiment_spec import ClaimLicense, CompiledExecutionPlan, Round6ExperimentSpec

    spec = Round6ExperimentSpec.model_validate_json(spec_bytes)
    if spec_bytes != canonical_document_bytes(spec):
        raise U7VerificationError("noncanonical U7 experiment spec")
    try:
        require_u3_population_lineage(spec, u3_population)
    except U7ContractError as exc:
        raise U7VerificationError(str(exc)) from exc
    if manifest.u3_population != u3_population:
        raise U7VerificationError("U7 embedded U3r1 population authority is substituted")
    if profile_bytes != canonical_document_bytes(profile):
        raise U7VerificationError("noncanonical U7 experiment profile")
    compiled = _load_document(store, manifest.compiled_plan, CompiledExecutionPlan)
    claim_mapping = _load_document(store, manifest.claim_mapping, ClaimLicense)
    mutations = _load_document(store, manifest.mutation_report, U7MutationReport)
    if (
        profile.implementation_commit_sha != manifest.implementation_commit_sha
        or profile.spec_commit_sha != manifest.spec_commit_sha
        or profile.spec_path != manifest.spec_path
        or profile.spec_file_sha256 != sha256_bytes(spec_bytes)
        or profile.spec_semantic_sha256 != spec.digest()
        or profile.prereg_path != manifest.prereg_path
        or profile.prereg_file_sha256 != sha256_bytes(prereg_bytes)
        or profile.schedule_path != manifest.schedule_path
        or profile.schedule_file_sha256 != sha256_bytes(schedule_bytes)
        or profile.apparatus_smoke_prompt_path != manifest.apparatus_smoke_prompt_path
        or profile.apparatus_smoke_prompt_file_sha256 != sha256_bytes(smoke_prompt_bytes)
        or profile.apparatus_smoke_gold_path != manifest.apparatus_smoke_gold_path
        or profile.apparatus_smoke_gold_file_sha256 != sha256_bytes(smoke_gold_bytes)
        or spec.stages.apparatus_smoke_prompt_authority.path != manifest.apparatus_smoke_prompt_path
        or spec.stages.apparatus_smoke_prompt_authority.sha256 != sha256_bytes(smoke_prompt_bytes)
        or spec.stages.apparatus_smoke_prompt_authority.size_bytes != len(smoke_prompt_bytes)
        or spec.stages.apparatus_smoke_gold_authority.path != manifest.apparatus_smoke_gold_path
        or spec.stages.apparatus_smoke_gold_authority.sha256 != sha256_bytes(smoke_gold_bytes)
        or spec.stages.apparatus_smoke_gold_authority.size_bytes != len(smoke_gold_bytes)
        or compiled.experiment_spec_sha256 != spec.digest()
        or compiled.blockers != tuple(sorted(U7_BLOCKERS))
        or compiled.runnable
        or compiled.claim_eligible
        or claim_mapping != spec.claim_license
        or any(not outcome.killed for outcome in mutations.outcomes)
    ):
        raise U7VerificationError("U7 profile or compiled plan differs from frozen authority")
    try:
        verify_u7_commit_order(
            repo,
            manifest.implementation_commit_sha,
            manifest.spec_commit_sha,
            profile.prereg_commit_sha,
            manifest.profile_commit_sha,
            evidence_commit_sha,
        )
        inventory = _load_document(store, manifest.dependency_inventory, U7DependencyInventory)
        if inventory.implementation_commit_sha != manifest.implementation_commit_sha:
            raise U7VerificationError("U7 dependency inventory targets another implementation")
        verify_u7_dependencies(repo, store, inventory)
    except U7ContractError as exc:
        raise U7VerificationError(str(exc)) from exc

    # Rebuild from the authenticated inputs into a clean store.  Equality proves the root
    # and manifest are complete deterministic functions of the frozen authority.
    try:
        with tempfile.TemporaryDirectory() as raw:
            rebuilt = build_u7_evidence(
                repo=repo,
                store=LocalAuthorityStore(Path(raw) / "store"),
                implementation_commit_sha=manifest.implementation_commit_sha,
                spec_path=manifest.spec_path,
                spec_commit_sha=manifest.spec_commit_sha,
                profile_path=manifest.profile_path,
                profile_commit_sha=manifest.profile_commit_sha,
                evidence_commit_sha=evidence_commit_sha,
            )
    except U7ContractError as exc:
        raise U7VerificationError(str(exc)) from exc
    if rebuilt.root != root or rebuilt.manifest != manifest:
        raise U7VerificationError("offline U7 regeneration differs")
    return root, manifest


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--store", type=Path, required=True)
    parser.add_argument("--bundle", type=Path)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--evidence-commit", default="HEAD")
    args = parser.parse_args()
    store = LocalAuthorityStore(args.store)
    if args.bundle:
        restore_u7_delta_bundle(args.bundle, store, args.root)
    _, manifest = verify_u7_evidence_root(
        args.root,
        store,
        repo=args.repo,
        evidence_commit_sha=args.evidence_commit,
    )
    print(
        f"verified U7 {manifest.qualification_state}; blockers={manifest.blockers}; "
        "provider_calls=0; round6_execution_authorized=false"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "U7VerificationError",
    "create_u7_delta_bundle",
    "load_u7_closure",
    "reachable_u7_refs",
    "restore_u7_delta_bundle",
    "verify_u7_evidence_root",
]
