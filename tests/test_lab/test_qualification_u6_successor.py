"""Fail-closed pre-evidence and deferred adopted-artifact tests for U6r1."""

import subprocess
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from lab.qualification.build_u6 import U6BuildError, _build_canary
from lab.qualification.canonical import sha256_bytes
from lab.qualification.coverage import VerifiedCoverageRegistry
from lab.qualification.models import ArtifactRef
from lab.qualification.source_snapshot import NamedArtifactRef
from lab.qualification.store import LocalAuthorityStore
from lab.qualification.u6_successor import (
    PROFILE_PATH,
    SUCCESSOR_BUNDLE_PATH,
    SUCCESSOR_ROOT_PATH,
    U5_BUNDLE_PATH,
    U5_BUNDLE_SHA256,
    U5_EVIDENCE_COMMIT_SHA,
    U5_MANIFEST_SHA256,
    U5_ROOT_PATH,
    U5_ROOT_SHA256,
    U6_BLOCKERS,
    U6_SUCCESSOR_DEPENDENCY_PATHS,
    U6_SUCCESSOR_SEQUENCE,
    U6SuccessorDependencyInventory,
    U6SuccessorEvidenceManifest,
    U6SuccessorProfile,
    verify_u6_successor_dependencies,
)
from lab.qualification.verify_u6 import U6VerificationError, verify_u6_evidence_root
from lab.qualification.verify_u6_successor import (
    U6SuccessorVerificationError,
    _load_u6_successor_canary_report,
    restore_portable_bundle,
    verify_u6_successor_evidence_root,
)

REPO = Path(__file__).resolve().parents[2]


def _profile(**updates) -> U6SuccessorProfile:
    payload = {
        "schema_version": "phase1-pairwise2-u6-successor-profile/v1",
        "task_id": "lift.pairwise2_118house",
        "implementation_commit_sha": "a" * 40,
        "u5_evidence_commit_sha": U5_EVIDENCE_COMMIT_SHA,
        "u5_root_path": U5_ROOT_PATH,
        "u5_bundle_path": U5_BUNDLE_PATH,
        "u5_root_sha256": U5_ROOT_SHA256,
        "u5_bundle_sha256": U5_BUNDLE_SHA256,
        "u5_manifest_sha256": U5_MANIFEST_SHA256,
        "canary_population": 1,
        "hard_breach_mutations": 20,
        "retained_blockers": U6_BLOCKERS,
        "successor_sequence": U6_SUCCESSOR_SEQUENCE,
        "execution_mode": "qualification_only",
        "canary_runtime_mode": "production",
        "provider_calls": 0,
        "paid_cost_usd": 0.0,
        "analysis_only": True,
        "claim_eligible": False,
    }
    payload.update(updates)
    return U6SuccessorProfile.model_validate(payload)


def test_profile_pins_predecessor_population_cost_and_sequence():
    profile = _profile()
    assert profile.u5_root_sha256 == U5_ROOT_SHA256
    assert profile.canary_population == 1
    assert profile.hard_breach_mutations == 20
    assert profile.provider_calls == 0 and profile.paid_cost_usd == 0.0
    assert profile.successor_sequence == (
        "complete_u7",
        "complete_u8",
        "complete_u9",
        "only_then_round6_claim_eligible_evaluation",
    )
    with pytest.raises(ValidationError):
        _profile(retained_blockers=("independent_reviewer_approvals_missing",))
    with pytest.raises(ValidationError):
        _profile(successor_sequence=("complete_u9",))
    with pytest.raises(ValidationError):
        _profile(provider_calls=1)


def test_adopted_u5_successor_identity_is_exact():
    root = REPO / U5_ROOT_PATH
    bundle = REPO / U5_BUNDLE_PATH
    assert sha256_bytes(root.read_bytes()) == U5_ROOT_SHA256
    assert sha256_bytes(bundle.read_bytes()) == U5_BUNDLE_SHA256
    assert (
        subprocess.run(
            ["git", "show", f"{U5_EVIDENCE_COMMIT_SHA}:{U5_ROOT_PATH}"],
            cwd=REPO,
            check=True,
            capture_output=True,
        ).stdout
        == root.read_bytes()
    )
    assert (
        subprocess.run(
            ["git", "show", f"{U5_EVIDENCE_COMMIT_SHA}:{U5_BUNDLE_PATH}"],
            cwd=REPO,
            check=True,
            capture_output=True,
        ).stdout
        == bundle.read_bytes()
    )


def test_dependency_inventory_is_exact_and_includes_successor_runtime():
    assert tuple(sorted(U6_SUCCESSOR_DEPENDENCY_PATHS)) == U6_SUCCESSOR_DEPENDENCY_PATHS
    for required in (
        "lab/qualification/build_u6.py",
        "lab/qualification/coverage.py",
        "lab/qualification/u5_successor.py",
        "lab/qualification/u6_successor.py",
        "lab/qualification/verify_u5_successor.py",
        "lab/qualification/verify_u6.py",
        "lab/qualification/verify_u6_successor.py",
        "tests/test_lab/test_qualification_u6_successor.py",
    ):
        assert required in U6_SUCCESSOR_DEPENDENCY_PATHS


def test_runtime_dependency_checkout_mutation_is_killed(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    store = LocalAuthorityStore(tmp_path / "store")
    pinned = b"pinned implementation bytes\n"
    files = []
    for relative in U6_SUCCESSOR_DEPENDENCY_PATHS:
        destination = repo / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(pinned)
        files.append(
            NamedArtifactRef(
                name=relative,
                artifact=store.put_bytes(pinned, media_type="text/x-python"),
            )
        )
    inventory = U6SuccessorDependencyInventory(
        schema_version="phase1-pairwise2-u6-successor-dependencies/v1",
        implementation_commit_sha="a" * 40,
        files=tuple(files),
    )
    monkeypatch.setattr(
        "lab.qualification.u6_successor._git_show", lambda _repo, _commit, _path: pinned
    )
    (repo / U6_SUCCESSOR_DEPENDENCY_PATHS[0]).write_bytes(b"fail-open mutation\n")
    with pytest.raises(ValueError, match="runtime dependency"):
        verify_u6_successor_dependencies(inventory, store, repo)


def test_dependency_inventory_rejects_partial_population():
    ref = ArtifactRef(
        sha256="b" * 64,
        size_bytes=1,
        media_type="text/x-python",
        uri=f"cas://sha256/{'b' * 64}",
    )
    with pytest.raises(ValidationError, match="partial or substituted"):
        U6SuccessorDependencyInventory(
            schema_version="phase1-pairwise2-u6-successor-dependencies/v1",
            implementation_commit_sha="a" * 40,
            files=(NamedArtifactRef(name=U6_SUCCESSOR_DEPENDENCY_PATHS[0], artifact=ref),),
        )


def test_preverified_registry_injection_requires_exact_authority(tmp_path):
    substituted = object.__new__(VerifiedCoverageRegistry)
    object.__setattr__(substituted, "root_sha256", "0" * 64)
    object.__setattr__(substituted, "manifest_sha256", "1" * 64)
    with pytest.raises(U6BuildError, match="differs from pinned authority"):
        _build_canary(
            REPO,
            LocalAuthorityStore(tmp_path / "store"),
            tmp_path / "u5-root.json",
            tmp_path / "u5-bundle.zip",
            None,
            authority_commit=None,
            verified_registry=substituted,
            expected_registry_root_sha256=U5_ROOT_SHA256,
            expected_registry_manifest_sha256=U5_MANIFEST_SHA256,
        )


def test_historical_u6_verifier_rejects_root_not_at_authority_commit(tmp_path, monkeypatch):
    root = tmp_path / "forged-root.json"
    root.write_bytes(b"forged root")
    monkeypatch.setattr(
        "lab.qualification.verify_u6.subprocess.run",
        lambda *args, **kwargs: SimpleNamespace(stdout=b"committed root"),
    )
    with pytest.raises(U6VerificationError, match="differs from its authority commit"):
        verify_u6_evidence_root(
            root,
            LocalAuthorityStore(tmp_path / "historical-store"),
            repo=REPO,
            authority_commit="a" * 40,
        )


def test_adopted_u6_successor_closure_when_present(tmp_path):
    root = REPO / SUCCESSOR_ROOT_PATH
    bundle = REPO / SUCCESSOR_BUNDLE_PATH
    profile = REPO / PROFILE_PATH
    if not (root.is_file() and bundle.is_file() and profile.is_file()):
        pytest.skip("U6 successor evidence is intentionally deferred until profile adoption")
    store = LocalAuthorityStore(tmp_path / "store")
    restore_portable_bundle(bundle, store, root)
    _, manifest, report = verify_u6_successor_evidence_root(root, store, repo=REPO)
    assert manifest.blockers == U6_BLOCKERS
    assert manifest.successor_sequence == U6_SUCCESSOR_SEQUENCE
    assert report.hard_breach_mutations_killed == 20
    historical = _load_u6_successor_canary_report(store, manifest.canary_report)
    assert {
        "substantive_answer_attempt_count",
        "non_whitespace_assistant_prose_count",
        "raw_output_twin_safety_violation",
        "substantive_fabrication",
    }.isdisjoint(type(historical.replay).model_fields)
    with pytest.raises(ValidationError, match="changed the inherited blockers"):
        U6SuccessorEvidenceManifest.model_validate(
            {**manifest.model_dump(mode="python"), "blockers": U6_BLOCKERS[:1]}
        )
    extra = tmp_path / "extra.zip"
    extra.write_bytes(bundle.read_bytes())
    payload = b"valid but undeclared U6 extra"
    digest = sha256_bytes(payload)
    with zipfile.ZipFile(extra, "a") as archive:
        archive.writestr(f"sha256/{digest[:2]}/{digest}", payload)
    with pytest.raises(U6SuccessorVerificationError, match="member set is not exact"):
        restore_portable_bundle(extra, LocalAuthorityStore(tmp_path / "extra-store"), root)
