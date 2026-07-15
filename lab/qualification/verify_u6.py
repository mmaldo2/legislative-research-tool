"""Portable, database-free verifier for the append-only U6 DRAFT evidence closure."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, model_validator

from lab.manifest import RunManifest
from lab.trace import TraceRecord, VerdictModel, normalized_file_bytes

from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from .health import (
    ExpectedPopulationProtocol,
    FirstRowEvent,
    MessageStreamSidecarRow,
    QualificationHealthArtifact,
    TrainingExposureInventory,
)
from .models import ArtifactRef, AuthorityModel, CoverageAssessment, EpisodeOutcome
from .source_snapshot import canonical_document_bytes
from .store import ArtifactCorruptionError, LocalAuthorityStore
from .u6_evidence import (
    U5_COMMIT_SHA,
    U5_EVIDENCE_MANIFEST_SHA256,
    U6CanaryReport,
    U6DependencyInventory,
    U6EvidenceManifest,
    U6EvidenceRoot,
    U6MutationReport,
    U6VerificationReport,
)
from .verify_u5 import _git_archive_dependency_bytes, verify_u5_evidence_root
from .verify_u5 import restore_portable_bundle as restore_u5_portable_bundle


class U6VerificationError(ValueError):
    pass


U6_HISTORICAL_CANARY_REPORT_SHA256 = (
    "79924315250f69f76d0e791e3d232779b514da9146bf482d21d768c27c8ed76d"
)


class HistoricalReplayResultV1(AuthorityModel):
    """Exact replay schema authenticated by the immutable U6/U6r1 closures.

    Fields introduced after those commits are intentionally neither exposed nor synthesized.
    Current evidence continues through the current, stricter canary-report models.
    """

    schema_version: Literal["qualification-trace-replay/v1"]
    instance_id: str = Field(min_length=1)
    replayed_answer: Any
    replayed_verdict: VerdictModel | None
    replayed_outcome: EpisodeOutcome
    replayed_coverage_assessment: CoverageAssessment | None
    coverage_candidate_id: str | None = None
    coverage_manifest_sha256: str | None = None
    acknowledged_submit_count: int = Field(ge=0)
    submit_count: int = Field(ge=0)
    divergences: tuple[str, ...]
    replay_sha256: str

    @model_validator(mode="after")
    def _authenticated_payload(self) -> HistoricalReplayResultV1:
        if self.divergences != tuple(sorted(set(self.divergences))):
            raise ValueError("historical replay divergences must be sorted and unique")
        if self.replay_sha256 != sha256_digest(self.replay_payload()):
            raise ValueError("historical replay identity differs from its era-specific payload")
        return self

    @property
    def healthy(self) -> bool:
        return not self.divergences

    def replay_payload(self) -> dict[str, Any]:
        return {
            "instance_id": self.instance_id,
            "replayed_answer": self.replayed_answer,
            "replayed_verdict": self.replayed_verdict,
            "replayed_outcome": self.replayed_outcome,
            "replayed_coverage_assessment": self.replayed_coverage_assessment,
            "coverage_candidate_id": self.coverage_candidate_id,
            "coverage_manifest_sha256": self.coverage_manifest_sha256,
            "acknowledged_submit_count": self.acknowledged_submit_count,
            "submit_count": self.submit_count,
        }


class HistoricalU6CanaryReportV1(AuthorityModel):
    schema_version: Literal["phase1-pairwise2-u6-canary/v1"]
    source_authority: Literal["u5_portable_closure"]
    provider_calls: Literal[0]
    paid_cost_usd: Literal[0.0]
    expected_rows: Literal[1]
    observed_rows: Literal[1]
    replay: HistoricalReplayResultV1
    health: QualificationHealthArtifact

    @model_validator(mode="after")
    def _healthy(self) -> HistoricalU6CanaryReportV1:
        if not self.replay.healthy or not self.health.healthy or self.health.diagnostic_only:
            raise ValueError("historical U6 canary failed its era-specific replay or health gate")
        if self.health.expected_rows != 1 or self.health.observed_rows != 1:
            raise ValueError("historical U6 canary did not inspect exactly one row")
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
        raise U6VerificationError(f"noncanonical {model_type.__name__} authority bytes")
    return model


def _load_u6_canary_report(
    store: LocalAuthorityStore, ref: ArtifactRef
) -> U6CanaryReport | HistoricalU6CanaryReportV1:
    if ref.sha256 == U6_HISTORICAL_CANARY_REPORT_SHA256:
        return _load_model(store, ref, HistoricalU6CanaryReportV1)
    return _load_model(store, ref, U6CanaryReport)


def _closure_models(root_path: Path, store: LocalAuthorityStore):
    root_payload = root_path.read_bytes()
    root = U6EvidenceRoot.model_validate_json(root_payload)
    if root_payload != canonical_document_bytes(root):
        raise U6VerificationError("noncanonical U6 evidence root")
    manifest = _load_model(store, root.evidence_manifest, U6EvidenceManifest)
    return root, manifest


def _reachable_refs(root_path: Path, store: LocalAuthorityStore) -> tuple[ArtifactRef, ...]:
    root, manifest = _closure_models(root_path, store)
    inventory = _load_model(store, manifest.dependency_inventory, U6DependencyInventory)
    refs = {
        ref.sha256: ref
        for ref in (
            root.evidence_manifest,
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
            manifest.dependency_inventory,
            *(item.artifact for item in inventory.files),
        )
    }
    return tuple(refs[digest] for digest in sorted(refs))


def create_portable_bundle(root_path: Path, store: LocalAuthorityStore, bundle_path: Path) -> None:
    refs = _reachable_refs(root_path, store)
    if not refs:
        raise U6VerificationError("cannot bundle an empty U6 closure")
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
            raise U6VerificationError("U6 bundle is empty")
        names = [item.filename for item in infos]
        if len(names) != len(set(names)):
            raise U6VerificationError("U6 bundle contains duplicate members")
        for info in infos:
            parts = Path(info.filename).parts
            if (
                len(parts) != 3
                or parts[0] != "sha256"
                or not re.fullmatch(r"[0-9a-f]{64}", parts[2])
                or parts[1] != parts[2][:2]
            ):
                raise U6VerificationError(f"unsafe or malformed U6 bundle member {info.filename!r}")
            payload = zf.read(info)
            if sha256_bytes(payload) != parts[2]:
                raise U6VerificationError(f"U6 bundle member {info.filename!r} failed digest")
            store.put_bytes(payload)
    if root_path is not None:
        try:
            expected = {
                f"sha256/{ref.sha256[:2]}/{ref.sha256}" for ref in _reachable_refs(root_path, store)
            }
        except (ArtifactCorruptionError, FileNotFoundError) as exc:
            raise U6VerificationError("U6 bundle is incomplete") from exc
        if set(names) != expected:
            missing = sorted(expected - set(names))
            extra = sorted(set(names) - expected)
            raise U6VerificationError(
                f"U6 bundle member set is not exact; missing={missing[:3]} extra={extra[:3]}"
            )


def _historical_dependency_bytes(
    repo: Path, authority_commit: str, paths: tuple[str, ...]
) -> dict[str, bytes]:
    return _git_archive_dependency_bytes(
        repo,
        authority_commit,
        paths,
        error_type=U6VerificationError,
        authority_name="U6",
    )


def verify_u6_evidence_root(
    root_path: Path,
    store: LocalAuthorityStore,
    *,
    repo: Path = Path.cwd(),
    authority_commit: str | None = None,
) -> tuple[U6EvidenceRoot, U6EvidenceManifest, U6VerificationReport]:
    repo = repo.resolve()
    if authority_commit is not None and not re.fullmatch(r"[0-9a-f]{40}", authority_commit):
        raise U6VerificationError("historical U6 authority must be an exact commit SHA")
    if authority_commit is not None:
        try:
            committed_root = subprocess.run(
                [
                    "git",
                    "show",
                    f"{authority_commit}:lab/qualification/registry/phase1_pairwise2_u6_draft.json",
                ],
                cwd=repo,
                check=True,
                capture_output=True,
            ).stdout
        except (OSError, subprocess.CalledProcessError) as exc:
            raise U6VerificationError("historical U6 committed root is unavailable") from exc
        if committed_root != root_path.read_bytes():
            raise U6VerificationError("historical U6 root differs from its authority commit")
    root, manifest = _closure_models(root_path, store)
    if root.blockers != manifest.blockers or root.successor_sequence != manifest.successor_sequence:
        raise U6VerificationError("U6 root and manifest routing disagree")

    row = _load_model(store, manifest.canary_row, TraceRecord)
    sidecar = _load_model(store, manifest.message_stream_sidecar, MessageStreamSidecarRow)
    protocol = _load_model(store, manifest.expected_population, ExpectedPopulationProtocol)
    event = _load_model(store, manifest.first_row_event, FirstRowEvent)
    run_manifest = _load_model(
        store,
        manifest.run_manifest,
        RunManifest,
        allow_schema_default_drift=authority_commit is not None,
    )
    _load_model(store, manifest.training_exposure_inventory, TrainingExposureInventory)
    canary = _load_u6_canary_report(store, manifest.canary_report)
    mutations = _load_model(store, manifest.mutation_report, U6MutationReport)
    inventory = _load_model(store, manifest.dependency_inventory, U6DependencyInventory)

    if sidecar.trace_row_sha256 != sha256_bytes(canonical_json_bytes(row)):
        raise U6VerificationError("U6 canary sidecar targets a different trace row")
    if protocol.run_id != event.run_id or protocol.run_id != run_manifest.run_id:
        raise U6VerificationError("U6 canary lifecycle run identities differ")
    if event.expected_population_sha256 != manifest.expected_population.sha256:
        raise U6VerificationError("U6 first-row event targets a different expected population")
    if canary.health.expected_population_sha256 != manifest.expected_population.sha256:
        raise U6VerificationError("U6 canary health targets a different expected population")
    if len(mutations.outcomes) != 20 or any(not item.killed for item in mutations.outcomes):
        raise U6VerificationError("U6 hard-breach mutation report is incomplete")

    historical = (
        _historical_dependency_bytes(
            repo, authority_commit, tuple(item.path for item in inventory.files)
        )
        if authority_commit is not None
        else {}
    )
    for item in inventory.files:
        adopted = store.get_bytes(item.artifact).replace(b"\r\n", b"\n")
        observed = (
            normalized_file_bytes(repo / item.path)
            if authority_commit is None
            else historical[item.path].replace(b"\r\n", b"\n")
        )
        if observed != adopted:
            raise U6VerificationError(f"U6 dependency {item.path!r} is stale or substituted")

    with tempfile.TemporaryDirectory() as raw:
        directory = Path(raw)
        u5_root = directory / "u5-root.json"
        u5_bundle = directory / "u5-bundle.zip"
        u5_root.write_bytes(store.get_bytes(manifest.u5_root))
        u5_bundle.write_bytes(store.get_bytes(manifest.u5_bundle))
        restore_u5_portable_bundle(u5_bundle, store, u5_root)
        _, u5_manifest, _ = verify_u5_evidence_root(
            u5_root,
            store,
            repo=repo,
            authority_commit=U5_COMMIT_SHA,
        )
        if u5_manifest.model_dump().get("schema_version") != "phase1-pairwise2-u5-evidence/v1":
            raise U6VerificationError("U6 predecessor is not the adopted U5 evidence schema")
        if manifest.u5_root.sha256 != manifest.u5_root_file_sha256:
            raise U6VerificationError("U6 predecessor root identity differs")
        if u5_root.read_bytes() != store.get_bytes(manifest.u5_root):
            raise U6VerificationError("U6 predecessor root bytes differ")
        if u5_manifest and manifest.u5_evidence_manifest_sha256 != U5_EVIDENCE_MANIFEST_SHA256:
            raise U6VerificationError("U6 predecessor manifest identity differs")

        if authority_commit is None:
            from .build_u6 import build_u6_evidence

            rebuilt_store = LocalAuthorityStore(directory / "rebuilt-store")
            rebuilt = build_u6_evidence(
                repo=repo,
                store=rebuilt_store,
                u5_root_path=u5_root,
                u5_bundle_path=u5_bundle,
            )
            if rebuilt.root != root or rebuilt.manifest != manifest:
                raise U6VerificationError("offline U6 regeneration differs from adopted authority")

    report = U6VerificationReport()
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
    _, manifest, report = verify_u6_evidence_root(args.root, store, repo=args.repo.resolve())
    print(
        f"verified U6 {manifest.qualification_state}: replay={report.canary_replay_passed}, "
        f"health={report.canary_health_passed}, "
        f"mutations={report.hard_breach_mutations_killed}; authority_commit={U5_COMMIT_SHA}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
