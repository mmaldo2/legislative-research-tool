"""Offline U6 closure, determinism, and fail-closed portable-evidence tests."""

from __future__ import annotations

import io
import tarfile
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from lab.qualification.build_u6 import build_u6_evidence
from lab.qualification.canonical import sha256_bytes
from lab.qualification.source_snapshot import canonical_document_bytes
from lab.qualification.store import LocalAuthorityStore
from lab.qualification.verify_u5 import (
    U5VerificationError,
)
from lab.qualification.verify_u5 import (
    _historical_dependency_bytes as u5_historical_dependency_bytes,
)
from lab.qualification.verify_u6 import (
    U6VerificationError,
    _load_u6_canary_report,
    create_portable_bundle,
    restore_portable_bundle,
    verify_u6_evidence_root,
)
from lab.qualification.verify_u6 import (
    _historical_dependency_bytes as u6_historical_dependency_bytes,
)

REPO = Path(__file__).resolve().parents[2]
U5_ROOT = REPO / "lab/qualification/registry/phase1_pairwise2_u5_draft.json"
U5_BUNDLE = REPO / "lab/qualification/portable/phase1_pairwise2_u5_draft.zip"
U6_ROOT = REPO / "lab/qualification/registry/phase1_pairwise2_u6_draft.json"
U6_BUNDLE = REPO / "lab/qualification/portable/phase1_pairwise2_u6_draft.zip"
U6_EVIDENCE_COMMIT_SHA = "5965e558a49bcfa95fda39aa42a842d685976481"


@pytest.fixture(scope="module")
def built_u6(tmp_path_factory):
    root = tmp_path_factory.mktemp("u6-evidence")
    store = LocalAuthorityStore(root / "store")
    built = build_u6_evidence(
        repo=REPO,
        store=store,
        u5_root_path=U5_ROOT,
        u5_bundle_path=U5_BUNDLE,
    )
    root_path = root / "root.json"
    root_path.write_bytes(canonical_document_bytes(built.root))
    bundle_path = root / "bundle.zip"
    create_portable_bundle(root_path, store, bundle_path)
    return store, built, root_path, bundle_path


def test_u6_offline_bundle_verifies_from_an_empty_store(built_u6, tmp_path):
    _, built, root_path, bundle_path = built_u6
    empty = LocalAuthorityStore(tmp_path / "empty-store")
    restore_portable_bundle(bundle_path, empty, root_path)
    root, manifest, report = verify_u6_evidence_root(root_path, empty, repo=REPO)
    assert root == built.root and manifest == built.manifest
    assert report.canary_replay_passed and report.canary_health_passed
    assert report.hard_breach_mutations_killed == 20
    assert manifest.analysis_only and not manifest.claim_eligible
    assert manifest.qualification_state.value == "draft"
    assert len(manifest.blockers) == 10


def test_two_independent_builds_have_identical_root_manifest_and_bundle(built_u6, tmp_path):
    _, first, root_path, bundle_path = built_u6
    second_store = LocalAuthorityStore(tmp_path / "second-store")
    second = build_u6_evidence(
        repo=REPO,
        store=second_store,
        u5_root_path=U5_ROOT,
        u5_bundle_path=U5_BUNDLE,
    )
    second_root = tmp_path / "second-root.json"
    second_root.write_bytes(canonical_document_bytes(second.root))
    second_bundle = tmp_path / "second-bundle.zip"
    create_portable_bundle(second_root, second_store, second_bundle)
    assert second.root == first.root
    assert second.manifest_ref == first.manifest_ref
    assert sha256_bytes(second_root.read_bytes()) == sha256_bytes(root_path.read_bytes())
    assert sha256_bytes(second_bundle.read_bytes()) == sha256_bytes(bundle_path.read_bytes())


def test_partial_tampered_and_extra_bundle_members_are_rejected(built_u6, tmp_path):
    _, _, root_path, bundle_path = built_u6
    partial = tmp_path / "partial.zip"
    with zipfile.ZipFile(bundle_path) as source, zipfile.ZipFile(partial, "w") as target:
        for info in source.infolist()[1:]:
            target.writestr(info, source.read(info))
    with pytest.raises((U6VerificationError, FileNotFoundError)):
        restore_portable_bundle(partial, LocalAuthorityStore(tmp_path / "partial-store"), root_path)

    tampered = tmp_path / "tampered.zip"
    with zipfile.ZipFile(bundle_path) as source, zipfile.ZipFile(tampered, "w") as target:
        for index, info in enumerate(source.infolist()):
            target.writestr(info, source.read(info) + (b"x" if index == 0 else b""))
    with pytest.raises(U6VerificationError, match="failed digest"):
        restore_portable_bundle(
            tampered, LocalAuthorityStore(tmp_path / "tampered-store"), root_path
        )

    extra = tmp_path / "extra.zip"
    with zipfile.ZipFile(bundle_path) as source, zipfile.ZipFile(extra, "w") as target:
        for info in source.infolist():
            target.writestr(info, source.read(info))
        target.writestr("sha256/00/" + "0" * 64, b"")
    with pytest.raises(U6VerificationError, match="failed digest|member set is not exact"):
        restore_portable_bundle(extra, LocalAuthorityStore(tmp_path / "extra-store"), root_path)


def test_root_relabel_and_noncanonical_root_are_rejected(built_u6, tmp_path):
    store, _, root_path, _ = built_u6
    relabelled = tmp_path / "relabelled.json"
    relabelled.write_bytes(root_path.read_bytes().replace(b'"draft"', b'"qualified"'))
    with pytest.raises(Exception):
        verify_u6_evidence_root(relabelled, store, repo=REPO)

    noncanonical = tmp_path / "noncanonical.json"
    noncanonical.write_bytes(b" " + root_path.read_bytes())
    with pytest.raises(U6VerificationError, match="noncanonical"):
        verify_u6_evidence_root(noncanonical, store, repo=REPO)


def test_checked_in_u6_closure_verifies_from_empty_store(tmp_path):
    assert U6_ROOT.is_file() and U6_BUNDLE.is_file()
    empty = LocalAuthorityStore(tmp_path / "checked-store")
    restore_portable_bundle(U6_BUNDLE, empty, U6_ROOT)
    _, manifest, report = verify_u6_evidence_root(
        U6_ROOT,
        empty,
        repo=REPO,
        authority_commit=U6_EVIDENCE_COMMIT_SHA,
    )
    assert manifest.analysis_only and not manifest.claim_eligible
    assert report.hard_breach_mutations_killed == 20
    historical = _load_u6_canary_report(empty, manifest.canary_report)
    later_fields = {
        "substantive_answer_attempt_count",
        "non_whitespace_assistant_prose_count",
        "raw_output_twin_safety_violation",
        "substantive_fabrication",
    }
    assert later_fields.isdisjoint(type(historical.replay).model_fields)

    unknown_legacy = empty.put_bytes(b" " + empty.get_bytes(manifest.canary_report))
    with pytest.raises(ValidationError, match="substantive_answer_attempt_count"):
        _load_u6_canary_report(empty, unknown_legacy)


def _dependency_tar(entries: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:") as archive:
        for name, payload in entries.items():
            info = tarfile.TarInfo(name)
            info.size = len(payload)
            archive.addfile(info, io.BytesIO(payload))
    return buffer.getvalue()


@pytest.mark.parametrize(
    ("loader", "error_type"),
    [
        (u5_historical_dependency_bytes, U5VerificationError),
        (u6_historical_dependency_bytes, U6VerificationError),
    ],
)
def test_historical_dependency_archive_is_one_exact_batch(monkeypatch, loader, error_type):
    del error_type
    calls = []

    def fake_run(args, *, check, capture_output):
        calls.append((args, check, capture_output))
        return SimpleNamespace(
            returncode=0,
            stdout=_dependency_tar({"a.py": b"a", "b.py": b"b"}),
        )

    monkeypatch.setattr("lab.qualification.verify_u5.subprocess.run", fake_run)
    observed = loader(Path("repo"), "a" * 40, ("a.py", "b.py"))

    assert observed == {"a.py": b"a", "b.py": b"b"}
    assert len(calls) == 1
    assert calls[0][0][-3:] == ["--", "a.py", "b.py"]
    assert calls[0][1:] == (False, True)


@pytest.mark.parametrize(
    ("loader", "error_type"),
    [
        (u5_historical_dependency_bytes, U5VerificationError),
        (u6_historical_dependency_bytes, U6VerificationError),
    ],
)
def test_historical_dependency_archive_rejects_missing_member(monkeypatch, loader, error_type):
    monkeypatch.setattr(
        "lab.qualification.verify_u5.subprocess.run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0, stdout=_dependency_tar({"a.py": b"a"})
        ),
    )
    with pytest.raises(error_type, match="exact dependency set"):
        loader(Path("repo"), "a" * 40, ("a.py", "b.py"))
