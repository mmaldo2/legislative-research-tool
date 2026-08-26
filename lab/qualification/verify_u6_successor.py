"""Portable, database-free verifier for the append-only U6r1 DRAFT closure."""

from __future__ import annotations

import argparse
import json
import re
import tempfile
import zipfile
from pathlib import Path
from typing import Literal

from pydantic import model_validator

from lab.manifest import RunManifest
from lab.trace import TraceRecord

from .canonical import canonical_json_bytes, sha256_bytes
from .health import (
    ExpectedPopulationProtocol,
    FirstRowEvent,
    MessageStreamSidecarRow,
    QualificationHealthArtifact,
    TrainingExposureInventory,
)
from .models import ArtifactRef, AuthorityModel
from .source_snapshot import canonical_document_bytes
from .store import ArtifactCorruptionError, LocalAuthorityStore, atomic_write
from .u6_evidence import U6_MUTATION_NAMES, U6MutationReport, U6VerificationReport
from .u6_successor import (
    U5_BUNDLE_SHA256,
    U5_EVIDENCE_COMMIT_SHA,
    U5_MANIFEST_SHA256,
    U5_ROOT_SHA256,
    U6SuccessorCanaryReport,
    U6SuccessorDependencyInventory,
    U6SuccessorError,
    U6SuccessorEvidenceManifest,
    U6SuccessorEvidenceRoot,
    U6SuccessorProfile,
    build_u6_successor_evidence,
    verify_profile_commit,
    verify_u6_successor_dependencies,
)
from .verify_u6 import HistoricalReplayResultV1


class U6SuccessorVerificationError(ValueError):
    """Raised when a U6r1 closure cannot be independently reproduced."""


U6R1_HISTORICAL_CANARY_REPORT_SHA256 = (
    "e8f2d1d2202f5c6d544739ce369a6cb531c4dcdf63c2cc40c974800c5eef65f5"
)


class HistoricalU6SuccessorCanaryReportV1(AuthorityModel):
    """Exact U6r1 canary schema; it makes no claim about later replay fields."""

    schema_version: Literal["phase1-pairwise2-u6-successor-canary/v1"]
    source_authority: Literal["u5_successor_portable_closure"]
    provider_calls: Literal[0]
    paid_cost_usd: Literal[0.0]
    expected_rows: Literal[1]
    observed_rows: Literal[1]
    replay: HistoricalReplayResultV1
    health: QualificationHealthArtifact

    @model_validator(mode="after")
    def _healthy(self) -> HistoricalU6SuccessorCanaryReportV1:
        if not self.replay.healthy or not self.health.healthy or self.health.diagnostic_only:
            raise ValueError("historical U6r1 canary failed its era-specific replay or health gate")
        if self.health.expected_rows != 1 or self.health.observed_rows != 1:
            raise ValueError("historical U6r1 canary did not inspect exactly one row")
        return self


def _canonical_model_bytes(model) -> bytes:
    if isinstance(
        model,
        (
            ExpectedPopulationProtocol,
            FirstRowEvent,
            MessageStreamSidecarRow,
            TrainingExposureInventory,
        ),
    ):
        return canonical_json_bytes(model) + b"\n"
    if isinstance(model, AuthorityModel):
        return canonical_document_bytes(model)
    return canonical_json_bytes(model) + b"\n"


def _load_model(
    store: LocalAuthorityStore,
    ref: ArtifactRef,
    model_type,
    *,
    allow_schema_default_drift: bool = False,
):
    payload = store.get_bytes(ref)
    model = model_type.model_validate_json(payload)
    canonical = (
        canonical_json_bytes(json.loads(payload)) + b"\n"
        if allow_schema_default_drift
        else _canonical_model_bytes(model)
    )
    if payload != canonical:
        raise U6SuccessorVerificationError(f"noncanonical {model_type.__name__}")
    return model


def _load_u6_successor_canary_report(
    store: LocalAuthorityStore, ref: ArtifactRef
) -> U6SuccessorCanaryReport | HistoricalU6SuccessorCanaryReportV1:
    if ref.sha256 == U6R1_HISTORICAL_CANARY_REPORT_SHA256:
        return _load_model(store, ref, HistoricalU6SuccessorCanaryReportV1)
    return _load_model(store, ref, U6SuccessorCanaryReport)


def _closure_models(root_path: Path, store: LocalAuthorityStore):
    payload = root_path.read_bytes()
    root = U6SuccessorEvidenceRoot.model_validate_json(payload)
    if payload != canonical_document_bytes(root):
        raise U6SuccessorVerificationError("noncanonical U6 successor root")
    manifest = _load_model(store, root.evidence_manifest, U6SuccessorEvidenceManifest)
    return root, manifest


def _reachable_refs(root_path: Path, store: LocalAuthorityStore) -> tuple[ArtifactRef, ...]:
    root, manifest = _closure_models(root_path, store)
    inventory = _load_model(store, manifest.dependency_inventory, U6SuccessorDependencyInventory)
    refs = {
        ref.sha256: ref
        for ref in (
            root.evidence_manifest,
            manifest.profile,
            manifest.dependency_inventory,
            manifest.u5_root,
            manifest.u5_bundle,
            manifest.canary_row,
            manifest.message_stream_sidecar,
            manifest.expected_population,
            manifest.first_row_event,
            manifest.run_manifest,
            manifest.training_exposure_inventory,
            manifest.canary_report,
            manifest.mutation_report,
            *(item.artifact for item in inventory.files),
        )
    }
    return tuple(refs[digest] for digest in sorted(refs))


def create_portable_bundle(root_path: Path, store: LocalAuthorityStore, bundle_path: Path) -> None:
    refs = _reachable_refs(root_path, store)
    if not refs:
        raise U6SuccessorVerificationError("cannot bundle an empty U6 successor closure")
    bundle_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(bundle_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for ref in refs:
            payload = store.get_bytes(ref)
            info = zipfile.ZipInfo(f"sha256/{ref.sha256[:2]}/{ref.sha256}", (1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            zf.writestr(info, payload, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)


def restore_portable_bundle(
    bundle_path: Path, store: LocalAuthorityStore, root_path: Path | None = None
) -> None:
    with zipfile.ZipFile(bundle_path) as zf:
        infos = zf.infolist()
        if not infos:
            raise U6SuccessorVerificationError("U6 successor bundle is empty")
        names = [item.filename for item in infos]
        if len(names) != len(set(names)):
            raise U6SuccessorVerificationError("U6 successor bundle has duplicate members")
        for info in infos:
            parts = Path(info.filename).parts
            if (
                len(parts) != 3
                or parts[0] != "sha256"
                or not re.fullmatch(r"[0-9a-f]{64}", parts[2])
                or parts[1] != parts[2][:2]
            ):
                raise U6SuccessorVerificationError(
                    f"unsafe or malformed U6 successor member {info.filename!r}"
                )
            payload = zf.read(info)
            if sha256_bytes(payload) != parts[2]:
                raise U6SuccessorVerificationError("U6 successor member failed its digest")
            store.put_bytes(payload)
    if root_path is not None:
        try:
            expected = {
                f"sha256/{ref.sha256[:2]}/{ref.sha256}" for ref in _reachable_refs(root_path, store)
            }
        except (ArtifactCorruptionError, FileNotFoundError) as exc:
            raise U6SuccessorVerificationError("U6 successor bundle is incomplete") from exc
        if set(names) != expected:
            raise U6SuccessorVerificationError("U6 successor bundle member set is not exact")


def verify_u6_successor_evidence_root(
    root_path: Path,
    store: LocalAuthorityStore,
    *,
    repo: Path = Path.cwd(),
) -> tuple[U6SuccessorEvidenceRoot, U6SuccessorEvidenceManifest, U6VerificationReport]:
    repo = repo.resolve()
    root, manifest = _closure_models(root_path, store)
    if (
        root.blockers != manifest.blockers
        or root.successor_sequence != manifest.successor_sequence
        or root.u5_root_sha256 != manifest.u5_root_sha256
    ):
        raise U6SuccessorVerificationError("U6 successor root and manifest disagree")

    profile_payload = store.get_bytes(manifest.profile)
    profile = U6SuccessorProfile.model_validate_json(profile_payload)
    if profile_payload != canonical_document_bytes(profile):
        raise U6SuccessorVerificationError("noncanonical U6 successor profile")
    if (
        manifest.implementation_commit_sha != profile.implementation_commit_sha
        or manifest.u5_evidence_commit_sha != profile.u5_evidence_commit_sha
        or manifest.u5_root_sha256 != profile.u5_root_sha256
        or manifest.u5_bundle_sha256 != profile.u5_bundle_sha256
        or manifest.u5_manifest_sha256 != profile.u5_manifest_sha256
        or manifest.blockers != profile.retained_blockers
        or manifest.successor_sequence != profile.successor_sequence
    ):
        raise U6SuccessorVerificationError("U6 successor manifest differs from its profile")
    try:
        verify_profile_commit(repo, manifest.profile_commit_sha, profile_payload, profile)
    except U6SuccessorError as exc:
        raise U6SuccessorVerificationError(str(exc)) from exc

    inventory = _load_model(store, manifest.dependency_inventory, U6SuccessorDependencyInventory)
    if inventory.implementation_commit_sha != manifest.implementation_commit_sha:
        raise U6SuccessorVerificationError("U6 successor implementation binding differs")
    try:
        verify_u6_successor_dependencies(inventory, store, repo, require_current_checkout=False)
    except U6SuccessorError as exc:
        raise U6SuccessorVerificationError(str(exc)) from exc
    try:
        verify_u6_successor_dependencies(inventory, store, repo)
        current_checkout_matches = True
    except U6SuccessorError:
        current_checkout_matches = False

    if (
        manifest.u5_root.sha256 != U5_ROOT_SHA256
        or manifest.u5_bundle.sha256 != U5_BUNDLE_SHA256
        or sha256_bytes(store.get_bytes(manifest.u5_root)) != U5_ROOT_SHA256
        or sha256_bytes(store.get_bytes(manifest.u5_bundle)) != U5_BUNDLE_SHA256
        or manifest.u5_evidence_commit_sha != U5_EVIDENCE_COMMIT_SHA
        or manifest.u5_manifest_sha256 != U5_MANIFEST_SHA256
    ):
        raise U6SuccessorVerificationError("U6 successor predecessor identity differs")

    row = _load_model(store, manifest.canary_row, TraceRecord)
    sidecar = _load_model(store, manifest.message_stream_sidecar, MessageStreamSidecarRow)
    protocol = _load_model(store, manifest.expected_population, ExpectedPopulationProtocol)
    event = _load_model(store, manifest.first_row_event, FirstRowEvent)
    run_manifest = _load_model(
        store, manifest.run_manifest, RunManifest, allow_schema_default_drift=True
    )
    _load_model(store, manifest.training_exposure_inventory, TrainingExposureInventory)
    canary = _load_u6_successor_canary_report(store, manifest.canary_report)
    mutations = _load_model(store, manifest.mutation_report, U6MutationReport)
    if sidecar.trace_row_sha256 != sha256_bytes(canonical_json_bytes(row)):
        raise U6SuccessorVerificationError("U6 successor sidecar targets another trace row")
    if protocol.run_id != event.run_id or protocol.run_id != run_manifest.run_id:
        raise U6SuccessorVerificationError("U6 successor lifecycle run identities differ")
    if event.expected_population_sha256 != manifest.expected_population.sha256:
        raise U6SuccessorVerificationError("U6 successor first-row boundary differs")
    if canary.health.expected_population_sha256 != manifest.expected_population.sha256:
        raise U6SuccessorVerificationError("U6 successor health targets another population")
    if tuple(item.name for item in mutations.outcomes) != U6_MUTATION_NAMES:
        raise U6SuccessorVerificationError("U6 successor hard-breach population differs")
    if len(mutations.outcomes) != 20 or any(not item.killed for item in mutations.outcomes):
        raise U6SuccessorVerificationError("U6 successor mutation report is incomplete")

    if current_checkout_matches:
        with tempfile.TemporaryDirectory() as raw:
            directory = Path(raw)
            u5_root = directory / "u5-root.json"
            u5_bundle = directory / "u5-bundle.zip"
            profile_path = directory / "profile.json"
            atomic_write(u5_root, store.get_bytes(manifest.u5_root))
            atomic_write(u5_bundle, store.get_bytes(manifest.u5_bundle))
            atomic_write(profile_path, profile_payload)
            rebuilt = build_u6_successor_evidence(
                repo=repo,
                store=LocalAuthorityStore(directory / "rebuilt-store"),
                profile_path=profile_path,
                profile_commit_sha=manifest.profile_commit_sha,
                u5_root_path=u5_root,
                u5_bundle_path=u5_bundle,
            )
        if rebuilt.root != root or rebuilt.manifest != manifest:
            raise U6SuccessorVerificationError("offline U6 successor regeneration differs")
    return root, manifest, U6VerificationReport()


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
    _, manifest, report = verify_u6_successor_evidence_root(args.root, store, repo=args.repo)
    print(
        f"verified U6 successor {manifest.qualification_state}: "
        f"replay={report.canary_replay_passed}, health={report.canary_health_passed}, "
        f"mutations={report.hard_breach_mutations_killed}; blockers={manifest.blockers}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
