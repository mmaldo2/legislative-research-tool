"""Fail-closed schema and predecessor tests for append-only U5r1."""

import subprocess
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from lab.qualification.canonical import sha256_bytes
from lab.qualification.coverage import (
    CoverageRegistryPaths,
    load_verified_u5_successor_coverage_registry,
)
from lab.qualification.models import ArtifactRef
from lab.qualification.source_snapshot import NamedArtifactRef
from lab.qualification.store import LocalAuthorityStore
from lab.qualification.u4_successor import U4SuccessorEvidenceManifest, U4SuccessorEvidenceRoot
from lab.qualification.u5_successor import (
    U4_BUNDLE_PATH,
    U4_BUNDLE_SHA256,
    U4_EVIDENCE_COMMIT_SHA,
    U4_MANIFEST_SHA256,
    U4_ROOT_PATH,
    U4_ROOT_SHA256,
    U5_BLOCKERS,
    U5_SUCCESSOR_DEPENDENCY_PATHS,
    U5SuccessorDependencyInventory,
    U5SuccessorEvidenceManifest,
    U5SuccessorNotApplicableBinding,
    U5SuccessorNotApplicableSet,
    U5SuccessorProfile,
    verify_u5_successor_dependencies,
)
from lab.qualification.verify_u4_successor import (
    restore_portable_bundle as restore_u4_portable_bundle,
)
from lab.qualification.verify_u5_successor import (
    U5SuccessorVerificationError,
    verify_u5_successor_evidence_root,
)
from lab.qualification.verify_u5_successor import (
    restore_portable_bundle as restore_u5_portable_bundle,
)

REPO = Path(__file__).resolve().parents[2]
U5_ROOT = REPO / "lab/qualification/registry/phase1_pairwise2_u5r1_draft.json"
U5_BUNDLE = REPO / "lab/qualification/portable/phase1_pairwise2_u5r1_draft.zip"
U5_PROFILE = REPO / "lab/qualification/specs/phase1_pairwise2_u5r1_profile.json"


def _ref(seed: str = "a") -> ArtifactRef:
    return ArtifactRef(
        sha256=seed * 64,
        size_bytes=1,
        media_type="application/json",
        uri=f"cas://sha256/{seed * 64}",
    )


def _profile(**updates) -> U5SuccessorProfile:
    payload = {
        "schema_version": "phase1-pairwise2-u5-successor-profile/v1",
        "task_id": "lift.pairwise2_118house",
        "implementation_commit_sha": "a" * 40,
        "u4_evidence_commit_sha": U4_EVIDENCE_COMMIT_SHA,
        "u4_root_path": U4_ROOT_PATH,
        "u4_bundle_path": U4_BUNDLE_PATH,
        "u4_root_sha256": U4_ROOT_SHA256,
        "u4_bundle_sha256": U4_BUNDLE_SHA256,
        "u4_manifest_sha256": U4_MANIFEST_SHA256,
        "selected_answerable_population": 30,
        "heldout_answerable_population": 23,
        "ambiguity_refusal_population": 7,
        "retained_blockers": U5_BLOCKERS,
        "execution_mode": "qualification_only",
        "analysis_only": True,
        "claim_eligible": False,
    }
    payload.update(updates)
    return U5SuccessorProfile.model_validate(payload)


def test_profile_pins_exact_u4_and_population():
    profile = _profile()
    assert profile.u4_root_sha256 == U4_ROOT_SHA256
    assert (
        profile.selected_answerable_population,
        profile.heldout_answerable_population,
        profile.ambiguity_refusal_population,
    ) == (30, 23, 7)
    with pytest.raises(ValidationError):
        _profile(retained_blockers=("independent_reviewer_approvals_missing",))
    with pytest.raises(ValidationError):
        _profile(u4_bundle_sha256="f" * 64)


def test_not_applicable_population_is_explicit_and_exact():
    items = tuple(
        U5SuccessorNotApplicableBinding(
            candidate_id=f"{index:064x}",
            cohort="selected_ambiguity",
            prompt_sha256=f"{index + 10:064x}",
            u4_trace=_ref("b"),
        )
        for index in range(7)
    )
    authority = U5SuccessorNotApplicableSet(
        schema_version="phase1-pairwise2-u5-successor-not-applicable/v1",
        items=items,
    )
    assert len(authority.items) == 7
    assert all(item.disposition == "not_applicable" for item in authority.items)
    with pytest.raises(ValidationError, match="exactly seven"):
        U5SuccessorNotApplicableSet(
            schema_version="phase1-pairwise2-u5-successor-not-applicable/v1",
            items=items[:-1],
        )


def test_adopted_u4_bytes_and_population_are_exact(tmp_path):
    root_path = REPO / U4_ROOT_PATH
    bundle_path = REPO / U4_BUNDLE_PATH
    root_bytes = root_path.read_bytes()
    bundle_bytes = bundle_path.read_bytes()
    assert sha256_bytes(root_bytes) == U4_ROOT_SHA256
    assert sha256_bytes(bundle_bytes) == U4_BUNDLE_SHA256
    assert (
        subprocess.run(
            ["git", "show", f"{U4_EVIDENCE_COMMIT_SHA}:{U4_ROOT_PATH}"],
            cwd=REPO,
            check=True,
            capture_output=True,
        ).stdout
        == root_bytes
    )
    store = LocalAuthorityStore(tmp_path / "store")
    restore_u4_portable_bundle(bundle_path, store, root_path)
    root = U4SuccessorEvidenceRoot.model_validate_json(root_bytes)
    assert root.evidence_manifest.sha256 == U4_MANIFEST_SHA256
    manifest = U4SuccessorEvidenceManifest.model_validate_json(
        store.get_bytes(root.evidence_manifest)
    )
    cohorts = [binding.cohort for binding in manifest.trace_bindings]
    assert cohorts.count("selected_answerable") == 30
    assert cohorts.count("heldout_answerable") == 23
    assert cohorts.count("selected_ambiguity") == 7
    assert len({binding.candidate_id for binding in manifest.trace_bindings}) == 60


def test_dependency_inventory_includes_runtime_loader_and_successor_test():
    assert "lab/qualification/coverage.py" in U5_SUCCESSOR_DEPENDENCY_PATHS
    assert "tests/test_lab/test_qualification_u5_successor.py" in U5_SUCCESSOR_DEPENDENCY_PATHS
    assert "lab/harness.py" in U5_SUCCESSOR_DEPENDENCY_PATHS
    assert "lab/experiments/sft_corpus.py" in U5_SUCCESSOR_DEPENDENCY_PATHS
    assert "lab/qualification/admission.py" in U5_SUCCESSOR_DEPENDENCY_PATHS
    assert "tests/test_lab/test_qualification_grounding.py" in U5_SUCCESSOR_DEPENDENCY_PATHS
    assert "tests/test_lab/test_qualification_u5_evidence.py" in U5_SUCCESSOR_DEPENDENCY_PATHS
    assert "tests/test_lab/test_sft_exporter.py" in U5_SUCCESSOR_DEPENDENCY_PATHS
    assert tuple(sorted(U5_SUCCESSOR_DEPENDENCY_PATHS)) == U5_SUCCESSOR_DEPENDENCY_PATHS


def test_harness_dispatches_successor_without_moving_historical_default(tmp_path, monkeypatch):
    from lab import harness
    from lab.qualification import coverage

    root_path = tmp_path / "root.json"
    root_path.write_bytes(b"successor root")
    bundle_path = tmp_path / "bundle.zip"
    bundle_path.write_bytes(b"bundle")
    digest = sha256_bytes(root_path.read_bytes())
    decision = SimpleNamespace(
        request=SimpleNamespace(input_artifacts=(SimpleNamespace(sha256=digest),))
    )
    calls = []

    def historical(**kwargs):
        calls.append(("historical", kwargs))
        return "historical"

    def successor(**kwargs):
        calls.append(("successor", kwargs))
        return "successor"

    monkeypatch.setattr(coverage, "load_verified_u5_coverage_registry", historical)
    monkeypatch.setattr(coverage, "load_verified_u5_successor_coverage_registry", successor)
    common = dict(
        root_path=root_path,
        bundle_path=bundle_path,
        store_path=tmp_path / "store",
        repo=REPO,
    )
    assert (
        harness._load_admitted_coverage_registry(
            CoverageRegistryPaths(**common, authority_kind="u5_successor"), decision
        )
        == "successor"
    )
    assert (
        harness._load_admitted_coverage_registry(CoverageRegistryPaths(**common), decision)
        == "historical"
    )
    assert [kind for kind, _ in calls] == ["successor", "historical"]


def test_runtime_dependency_checkout_mutation_is_killed(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    store = LocalAuthorityStore(tmp_path / "store")
    pinned = b"pinned implementation bytes\n"
    files = []
    for path in U5_SUCCESSOR_DEPENDENCY_PATHS:
        destination = repo / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(pinned)
        files.append(
            NamedArtifactRef(
                name=path,
                artifact=store.put_bytes(pinned, media_type="text/x-python"),
            )
        )
    inventory = U5SuccessorDependencyInventory(
        schema_version="phase1-pairwise2-u5-successor-dependencies/v1",
        implementation_commit_sha="a" * 40,
        files=tuple(files),
    )
    monkeypatch.setattr(
        "lab.qualification.u5_successor._git_show",
        lambda _repo, _commit, _path: pinned,
    )
    (repo / U5_SUCCESSOR_DEPENDENCY_PATHS[0]).write_bytes(b"fail-open mutation\n")
    with pytest.raises(ValueError, match="runtime dependency"):
        verify_u5_successor_dependencies(inventory, store, repo)


@pytest.fixture(scope="module")
def adopted_u5(tmp_path_factory):
    if not (U5_ROOT.is_file() and U5_BUNDLE.is_file() and U5_PROFILE.is_file()):
        pytest.skip("adopted U5r1 evidence is not built yet")
    store = LocalAuthorityStore(tmp_path_factory.mktemp("u5r1-adopted-store"))
    restore_u5_portable_bundle(U5_BUNDLE, store, U5_ROOT)
    root, manifest, report = verify_u5_successor_evidence_root(U5_ROOT, store, repo=REPO)
    return store, root, manifest, report


def test_adopted_u5_empty_store_rebuild_and_partition(adopted_u5):
    store, _, manifest, report = adopted_u5
    not_applicable = U5SuccessorNotApplicableSet.model_validate_json(
        store.get_bytes(manifest.not_applicable)
    )
    assert manifest.answerable_coverage_population == 53
    assert manifest.ambiguity_refusal_population == 7
    assert len(manifest.coverage_bindings) == 53
    assert len(not_applicable.items) == 7
    assert not {item.candidate_id for item in manifest.coverage_bindings} & {
        item.candidate_id for item in not_applicable.items
    }
    assert report.selected_passed == 30 and report.heldout_passed == 23


def test_adopted_u5_successor_registry_exposes_exact_answerables(tmp_path, adopted_u5):
    registry = load_verified_u5_successor_coverage_registry(
        root_path=U5_ROOT,
        bundle_path=U5_BUNDLE,
        store_path=tmp_path / "registry-store",
        repo=REPO,
    )
    assert len(registry._bindings) == 53


def test_adopted_u5_blocker_movement_and_bundle_extra_are_killed(tmp_path, adopted_u5):
    store, _, manifest, _ = adopted_u5
    with pytest.raises(ValidationError, match="blockers differ"):
        U5SuccessorEvidenceManifest.model_validate(
            {**manifest.model_dump(mode="python"), "blockers": U5_BLOCKERS[:1]}
        )
    extra_bundle = tmp_path / "extra.zip"
    extra_bundle.write_bytes(U5_BUNDLE.read_bytes())
    payload = b"valid but undeclared extra member"
    digest = sha256_bytes(payload)
    with zipfile.ZipFile(extra_bundle, "a") as archive:
        archive.writestr(f"sha256/{digest[:2]}/{digest}", payload)
    fresh = LocalAuthorityStore(tmp_path / "extra-store")
    with pytest.raises(U5SuccessorVerificationError, match="member set is not exact"):
        restore_u5_portable_bundle(extra_bundle, fresh, U5_ROOT)
