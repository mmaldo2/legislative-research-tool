from __future__ import annotations

from pathlib import Path

import pytest

from lab.qualification.models import ArtifactRef
from lab.qualification.store import LocalAuthorityStore
from lab.qualification.u4_evidence import (
    U3_BUNDLE_SHA256,
    U3_COMMIT_SHA,
    U3_MANIFEST_SHA256,
    U3_ROOT_SHA256,
    U4EvidenceManifest,
    U4EvidenceRoot,
    U4TraceBinding,
)
from lab.qualification.verify_u4 import restore_portable_bundle, verify_u4_evidence_root


def _ref(character: str = "a", *, digest: str | None = None) -> ArtifactRef:
    digest = digest or character * 64
    return ArtifactRef(
        uri=f"cas://sha256/{digest}",
        sha256=digest,
        size_bytes=1,
    )


def _binding(*, cohort: str = "selected", character: str = "b") -> U4TraceBinding:
    return U4TraceBinding(
        candidate_id=character * 64,
        cohort=cohort,
        prompt_sha256=("c" if cohort == "selected" else "e") * 64,
        trace=_ref(character),
        executor_binding=_ref("f"),
    )


def _manifest(**updates) -> U4EvidenceManifest:
    values = {
        "u3_commit_sha": U3_COMMIT_SHA,
        "u3_root_sha256": U3_ROOT_SHA256,
        "u3_bundle_sha256": U3_BUNDLE_SHA256,
        "u3_evidence_manifest_sha256": U3_MANIFEST_SHA256,
        "u3_root": _ref(digest=U3_ROOT_SHA256),
        "oracle_contract": _ref("2"),
        "dependency_inventory": _ref("3"),
        "trace_bindings": (_binding(), _binding(cohort="heldout", character="d")),
        "assessments": _ref("4"),
        "synthetic_challenges": _ref("5"),
        "preflight_passed": True,
        "resolved_u3_blockers": ("production_public_tool_preflight_missing",),
        "blockers": ("fresh_post_predicate_population_required",),
    }
    values.update(updates)
    return U4EvidenceManifest(**values)


def test_u4_authority_is_append_only_draft_and_pins_exact_u3():
    manifest = _manifest()
    assert manifest.qualification_state == "draft"
    assert manifest.claim_eligible is False
    assert manifest.u3_commit_sha == "1a747e4c70a21a8fb202501da0d9273894ecf77b"
    assert manifest.u3_root_sha256 == (
        "da48800f891ed3e43a8cdfeb330ca70524d538b4e19cc3dbea9853a7d5779008"
    )
    assert manifest.u3_bundle_sha256 == (
        "19de6277209d6a653e48bd5490e5488656840549ee8b8b011639bcb20917546c"
    )
    assert manifest.u3_evidence_manifest_sha256 == (
        "c49cb1b9271fda646ba6d451499eeb19b6d91d604a27967c881092e4420aba68"
    )

    with pytest.raises(ValueError, match="cannot promote|DRAFT"):
        _manifest(qualification_state="qualified")
    with pytest.raises(ValueError, match="exact U3"):
        _manifest(u3_commit_sha="f" * 40)


def test_u4_manifest_rejects_empty_duplicate_and_missing_cohorts():
    with pytest.raises(ValueError, match="trace bindings"):
        _manifest(trace_bindings=())
    duplicate = _binding()
    with pytest.raises(ValueError, match="duplicate"):
        _manifest(trace_bindings=(duplicate, duplicate))
    with pytest.raises(ValueError, match="selected and heldout"):
        _manifest(trace_bindings=(_binding(),))


def test_u4_manifest_only_resolves_the_public_preflight_blocker():
    with pytest.raises(ValueError, match="only resolve"):
        _manifest(resolved_u3_blockers=("independent_reviewer_approvals_missing",))
    with pytest.raises(ValueError, match="preflight"):
        _manifest(preflight_passed=False)
    with pytest.raises(ValueError, match="resolved blocker"):
        _manifest(blockers=("production_public_tool_preflight_missing",))


def test_u4_root_is_separate_and_cannot_silently_point_at_a_different_u3():
    manifest = _manifest()
    root = U4EvidenceRoot(
        evidence_manifest=_ref("6"),
        u3_root_sha256=U3_ROOT_SHA256,
        blockers=manifest.blockers,
    )
    assert root.schema_version != "phase1-pairwise2-evidence-root/v1"
    with pytest.raises(ValueError, match="exact U3"):
        U4EvidenceRoot(
            evidence_manifest=root.evidence_manifest,
            u3_root_sha256="0" * 64,
            blockers=root.blockers,
        )


def test_checked_in_u4_bundle_verifies_offline_without_postgres(tmp_path: Path):
    root = Path("lab/qualification/registry/phase1_pairwise2_u4_draft.json")
    bundle = Path("lab/qualification/portable/phase1_pairwise2_u4_draft.zip")
    if not root.exists() or not bundle.exists():
        pytest.fail("checked-in U4 authority artifacts are missing")

    store = LocalAuthorityStore(tmp_path / "empty-cas")
    restore_portable_bundle(bundle, store)
    verified_root, manifest, report = verify_u4_evidence_root(root, store)
    assert verified_root.qualification_state == "draft"
    assert manifest.preflight_passed is True
    assert report.selected_passed == 30
    assert report.heldout_passed > 0
    assert report.synthetic_refusals_passed > 0
    assert "production_public_tool_preflight_missing" not in manifest.blockers
    assert "fresh_post_predicate_population_required" in manifest.blockers
