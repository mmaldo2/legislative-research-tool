"""Offline U5 closure, determinism, and fail-closed substitution tests."""

import copy
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from lab.qualification.build_u5 import U5BuildError, build_u5_evidence
from lab.qualification.canonical import sha256_bytes, sha256_digest
from lab.qualification.coverage import (
    CoverageCertificateError,
    load_verified_u5_coverage_registry,
)
from lab.qualification.source_snapshot import canonical_document_bytes
from lab.qualification.store import LocalAuthorityStore
from lab.qualification.u5_evidence import U5EvidenceManifest, U5EvidenceRoot
from lab.qualification.u6_evidence import U5_COMMIT_SHA
from lab.qualification.verify_u5 import (
    U5VerificationError,
    create_portable_bundle,
    restore_portable_bundle,
    verify_u5_evidence_root,
)

REPO = Path(__file__).resolve().parents[2]
U4_ROOT = REPO / "lab/qualification/registry/phase1_pairwise2_u4_draft.json"
U4_BUNDLE = REPO / "lab/qualification/portable/phase1_pairwise2_u4_draft.zip"
U5_ROOT = REPO / "lab/qualification/registry/phase1_pairwise2_u5_draft.json"
U5_BUNDLE = REPO / "lab/qualification/portable/phase1_pairwise2_u5_draft.zip"


@pytest.fixture(scope="module")
def built_u5(tmp_path_factory):
    root = tmp_path_factory.mktemp("u5-evidence")
    store = LocalAuthorityStore(root / "store")
    built = build_u5_evidence(
        repo=REPO,
        store=store,
        u4_root_path=U4_ROOT,
        u4_bundle_path=U4_BUNDLE,
    )
    root_path = root / "root.json"
    root_path.write_bytes(canonical_document_bytes(built.root))
    bundle_path = root / "bundle.zip"
    create_portable_bundle(root_path, store, bundle_path)
    return root, store, built, root_path, bundle_path


def _admitted_paths_and_decision(root_path, bundle_path, store_path):
    from lab.qualification.coverage import CoverageRegistryPaths

    root_sha256 = sha256_bytes(root_path.read_bytes())
    return (
        CoverageRegistryPaths(
            root_path=root_path,
            bundle_path=bundle_path,
            store_path=store_path,
            repo=REPO,
        ),
        SimpleNamespace(
            request=SimpleNamespace(input_artifacts=(SimpleNamespace(sha256=root_sha256),))
        ),
    )


def _complete_training_row(registry, binding, trace):
    from lab.qualification.models import (
        AnswerDisposition,
        CoverageAssessment,
        CoverageAssessmentStatus,
        EpisodeOutcome,
        OutcomeKind,
    )

    certificate = binding.authority.certificate
    records = binding.authority.expected_records
    left = {
        event: option
        for person, event, option in records
        if person == certificate.ordered_people[0]
    }
    right = {
        event: option
        for person, event, option in records
        if person == certificate.ordered_people[1]
    }
    shared = [
        event
        for event in left.keys() & right.keys()
        if left[event] in {"yea", "nay"} and right[event] in {"yea", "nay"}
    ]
    answer = {
        "agreements": sum(left[event] == right[event] for event in shared),
        "shared_events": len(shared),
    }
    return {
        "trace_schema_version": "u5",
        "instance_id": f"{certificate.task_id}:qualified-test",
        "template_id": certificate.task_id,
        "tier": "C",
        "params": {
            "person_a": certificate.ordered_people[0],
            "person_b": certificate.ordered_people[1],
            "congress": certificate.congress,
            "chamber": certificate.chamber,
        },
        "prompt": trace["public_input"]["prompt"],
        "gold": answer,
        "grader": "fields",
        "is_refusal": False,
        "policy": {"name": "qualified-test"},
        "solver_kind": "agent",
        "answer": answer,
        "trajectory": [
            {
                "tool": call["tool"],
                "arguments": call["arguments"],
                "result": call["observation_raw_text"],
            }
            for call in trace["calls"]
        ],
        "raw": json.dumps(answer, sort_keys=True),
        "verdict": {
            "passed": True,
            "score": 1.0,
            "feedback": "ok",
            "subscores": {"answer_correct": 1.0, "grounded": 1.0},
        },
        "seed": 42,
        "grading_contract_hash": "g" * 64,
        "content_hash": "c" * 64,
        "dataset_fingerprint": {},
        "result_subtype": "success",
        "outcome": EpisodeOutcome(
            kind=OutcomeKind.SUCCESS,
            code="completed",
            answer_disposition=AnswerDisposition.ANSWERED,
            claim_excluded=False,
            result_subtype="success",
        ).model_dump(mode="json"),
        "coverage_assessment": CoverageAssessment(
            certificate_sha256=binding.expectation.certificate_sha256,
            status=CoverageAssessmentStatus.COMPLETE,
            observed_tagged_union_count=certificate.expected_tagged_union_count,
            observed_tagged_union_sha256=certificate.expected_tagged_union_sha256,
            recomputation_evidence_sha256=certificate.recomputation_evidence_sha256,
        ).model_dump(mode="json"),
        "coverage_candidate_id": certificate.candidate_id,
        "coverage_manifest_sha256": registry.manifest_sha256,
    }


def test_u5_offline_bundle_verifies_from_an_empty_store(built_u5, tmp_path):
    _, _, built, root_path, bundle_path = built_u5
    empty = LocalAuthorityStore(tmp_path / "empty-store")
    restore_portable_bundle(bundle_path, empty, root_path)
    root, manifest, report = verify_u5_evidence_root(root_path, empty, repo=REPO)
    assert root == built.root and manifest == built.manifest
    assert report.selected_passed == 30 and report.heldout_passed == 23
    assert report.record_deletion_implications_rejected == 122364
    assert manifest.qualification_state.value == "draft" and not manifest.claim_eligible


def test_two_independent_builds_have_identical_root_manifest_and_bundle(built_u5, tmp_path):
    _, _, first, root_path, bundle_path = built_u5
    second_store = LocalAuthorityStore(tmp_path / "second-store")
    second = build_u5_evidence(
        repo=REPO,
        store=second_store,
        u4_root_path=U4_ROOT,
        u4_bundle_path=U4_BUNDLE,
    )
    second_root = tmp_path / "second-root.json"
    second_root.write_bytes(canonical_document_bytes(second.root))
    second_bundle = tmp_path / "second-bundle.zip"
    create_portable_bundle(second_root, second_store, second_bundle)
    assert second.root == first.root
    assert second.manifest_ref == first.manifest_ref
    assert sha256_bytes(second_root.read_bytes()) == sha256_bytes(root_path.read_bytes())
    assert sha256_bytes(second_bundle.read_bytes()) == sha256_bytes(bundle_path.read_bytes())


def test_partial_or_tampered_bundle_is_rejected(built_u5, tmp_path):
    _, _, _, root_path, bundle_path = built_u5
    partial = tmp_path / "partial.zip"
    with zipfile.ZipFile(bundle_path) as source, zipfile.ZipFile(partial, "w") as target:
        for info in source.infolist()[1:]:
            target.writestr(info, source.read(info))
    with pytest.raises((U5VerificationError, FileNotFoundError)):
        restore_portable_bundle(partial, LocalAuthorityStore(tmp_path / "partial-store"), root_path)

    tampered = tmp_path / "tampered.zip"
    with zipfile.ZipFile(bundle_path) as source, zipfile.ZipFile(tampered, "w") as target:
        for index, info in enumerate(source.infolist()):
            payload = source.read(info) + (b"x" if index == 0 else b"")
            target.writestr(info, payload)
    with pytest.raises(U5VerificationError, match="failed digest"):
        restore_portable_bundle(tampered, LocalAuthorityStore(tmp_path / "tampered-store"))

    empty = tmp_path / "empty.zip"
    with zipfile.ZipFile(empty, "w"):
        pass
    with pytest.raises(U5VerificationError, match="empty"):
        restore_portable_bundle(empty, LocalAuthorityStore(tmp_path / "empty-bundle-store"))


def test_runtime_registry_is_resolved_from_the_verified_u5_closure(built_u5, tmp_path):
    _, source_store, built, root_path, bundle_path = built_u5
    registry = load_verified_u5_coverage_registry(
        root_path=root_path,
        bundle_path=bundle_path,
        store_path=tmp_path / "runtime-store",
        repo=REPO,
    )
    first = built.manifest.coverage_bindings[0]
    resolved = registry.resolve(first.candidate_id)
    assert resolved.authority.candidate_id == first.candidate_id
    assert resolved.expectation.certificate_sha256 == sha256_digest(resolved.authority.certificate)
    assert registry.manifest_sha256 == built.manifest_ref.sha256
    trace = json.loads(source_store.get_bytes(first.u4_trace))
    certificate = resolved.authority.certificate
    params = {
        "person_a": certificate.ordered_people[0],
        "person_b": certificate.ordered_people[1],
        "congress": certificate.congress,
        "chamber": certificate.chamber,
    }
    assert (
        registry.resolve_instance(
            task_id=certificate.task_id, prompt=trace["public_input"]["prompt"], params=params
        )
        == resolved
    )
    with pytest.raises(CoverageCertificateError, match="instance identity"):
        registry.resolve_instance(
            task_id=certificate.task_id,
            prompt=trace["public_input"]["prompt"] + " changed",
            params=params,
        )
    from lab.harness import (
        _load_admitted_coverage_registry,
        _resolve_verified_coverage_binding,
    )
    from lab.qualification.coverage import CoverageRegistryPaths

    decision = SimpleNamespace(
        request=SimpleNamespace(input_artifacts=(SimpleNamespace(sha256=registry.root_sha256),))
    )
    instance = SimpleNamespace(
        template_id=certificate.task_id,
        prompt=trace["public_input"]["prompt"],
        params=params,
    )
    paths = CoverageRegistryPaths(
        root_path=root_path,
        bundle_path=bundle_path,
        store_path=tmp_path / "admitted-runtime-store",
        repo=REPO,
    )
    admitted_registry = _load_admitted_coverage_registry(paths, decision)
    admitted, manifest_sha256 = _resolve_verified_coverage_binding(admitted_registry, instance)
    assert admitted == resolved and manifest_sha256 == registry.manifest_sha256
    with pytest.raises(CoverageCertificateError, match="not bound by run admission"):
        _load_admitted_coverage_registry(
            paths,
            SimpleNamespace(request=SimpleNamespace(input_artifacts=())),
        )
    with pytest.raises(CoverageCertificateError, match="absent"):
        registry.resolve("f" * 64)


def test_admitted_registry_rejects_different_repo_root(built_u5, tmp_path):
    from lab.harness import _load_admitted_coverage_registry
    from lab.qualification.coverage import CoverageRegistryPaths

    _, _, _, root_path, bundle_path = built_u5
    paths, decision = _admitted_paths_and_decision(
        root_path, bundle_path, tmp_path / "wrong-repo-store"
    )
    substituted = CoverageRegistryPaths(
        root_path=paths.root_path,
        bundle_path=paths.bundle_path,
        store_path=paths.store_path,
        repo=tmp_path,
    )
    with pytest.raises(CoverageCertificateError, match="executing repository"):
        _load_admitted_coverage_registry(substituted, decision)


def test_training_reward_requires_exact_admitted_u5_binding(built_u5, tmp_path):
    from lab.experiments.sft_corpus import _training_reward_for_row
    from lab.harness import _load_admitted_coverage_registry

    _, source_store, built, root_path, bundle_path = built_u5
    paths, decision = _admitted_paths_and_decision(
        root_path, bundle_path, tmp_path / "reward-store"
    )
    registry = _load_admitted_coverage_registry(paths, decision)
    first = built.manifest.coverage_bindings[0]
    binding = registry.resolve(first.candidate_id)
    trace = json.loads(source_store.get_bytes(first.u4_trace))
    row = _complete_training_row(registry, binding, trace)
    assert _training_reward_for_row(row, registry) == 1

    mutations = []
    for path, value in (
        (("coverage_candidate_id",), "f" * 64),
        (("coverage_manifest_sha256",), "e" * 64),
        (("coverage_assessment", "certificate_sha256"), "d" * 64),
        (("coverage_assessment", "observed_tagged_union_count"), 0),
        (("coverage_assessment", "observed_tagged_union_sha256"), "b" * 64),
        (("coverage_assessment", "recomputation_evidence_sha256"), "a" * 64),
        (("prompt",), row["prompt"] + " changed"),
        (("params", "person_a"), "X000000"),
    ):
        changed = copy.deepcopy(row)
        target = changed
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value
        mutations.append(changed)
    assert all(_training_reward_for_row(changed, registry) is None for changed in mutations)

    missing_query = copy.deepcopy(row)
    missing_index = next(
        index
        for index, step in enumerate(missing_query["trajectory"])
        if step["tool"] == "get_member_vote_positions"
    )
    missing_query["trajectory"].pop(missing_index)
    assert _training_reward_for_row(missing_query, registry) is None

    substituted_observation = copy.deepcopy(row)
    position_step = next(
        step
        for step in substituted_observation["trajectory"]
        if step["tool"] == "get_member_vote_positions"
    )
    position_payload = json.loads(position_step["result"])
    position_payload["rows"].pop()
    position_payload["count"] -= 1
    position_step["result"] = json.dumps(position_payload, separators=(",", ":"))
    assert _training_reward_for_row(substituted_observation, registry) is None

    forged_grounding = copy.deepcopy(row)
    forged_grounding["verdict"]["subscores"]["grounded"] = 0.0
    assert _training_reward_for_row(forged_grounding, registry) is None


def test_select_corpus_rows_cannot_export_shape_only_u5_authority(built_u5, tmp_path):
    from lab.experiments.sft_corpus import select_corpus_rows
    from lab.harness import _load_admitted_coverage_registry

    _, source_store, built, root_path, bundle_path = built_u5
    paths, decision = _admitted_paths_and_decision(
        root_path, bundle_path, tmp_path / "selection-store"
    )
    registry = _load_admitted_coverage_registry(paths, decision)
    first = built.manifest.coverage_bindings[0]
    row = _complete_training_row(
        registry,
        registry.resolve(first.candidate_id),
        json.loads(source_store.get_bytes(first.u4_trace)),
    )
    assert not select_corpus_rows([row])[0]
    selected, tallies, _ = select_corpus_rows(
        [row], coverage_registry_paths=paths, admission_decision=decision
    )
    assert selected[(row["instance_id"], 0)] == "training_reward"
    assert tallies["answerable_kept"] == 1


def test_partial_manifest_and_inconsistent_root_are_rejected(built_u5, tmp_path):
    _, store, built, _, _ = built_u5
    payload = built.manifest.model_dump(mode="python")
    payload["coverage_bindings"] = tuple(payload["coverage_bindings"][:-1])
    with pytest.raises(ValidationError, match="exact 53"):
        U5EvidenceManifest.model_validate(payload)

    inconsistent = built.root.model_copy(update={"blockers": ("substituted",)})
    inconsistent_path = tmp_path / "inconsistent-root.json"
    inconsistent_path.write_bytes(canonical_document_bytes(inconsistent))
    with pytest.raises(U5VerificationError, match="blockers disagree"):
        verify_u5_evidence_root(inconsistent_path, store, repo=REPO)


def test_stale_u4_root_or_bundle_cannot_seed_u5(tmp_path):
    stale_root = tmp_path / "stale-u4-root.json"
    root_payload = json.loads(U4_ROOT.read_bytes())
    root_payload["blockers"] = sorted([*root_payload["blockers"], "substituted"])
    stale_root.write_bytes(json.dumps(root_payload, sort_keys=True, indent=2).encode() + b"\n")
    with pytest.raises(U5BuildError, match="U4 root file identity"):
        build_u5_evidence(
            repo=REPO,
            store=LocalAuthorityStore(tmp_path / "stale-root-store"),
            u4_root_path=stale_root,
            u4_bundle_path=U4_BUNDLE,
        )


def test_public_verifier_and_loader_reject_cas_consistent_stale_predecessor(built_u5, tmp_path):
    _, store, built, _, _ = built_u5
    stale_u4 = store.put_bytes(store.get_bytes(built.manifest.u4_root) + b"stale")
    stale_manifest = built.manifest.model_copy(update={"u4_root": stale_u4})
    stale_manifest_ref = store.put_bytes(canonical_document_bytes(stale_manifest))
    stale_root = built.root.model_copy(update={"evidence_manifest": stale_manifest_ref})
    stale_root_path = tmp_path / "stale-u5-root.json"
    stale_root_path.write_bytes(canonical_document_bytes(stale_root))
    stale_bundle = tmp_path / "stale-u5-bundle.zip"
    create_portable_bundle(stale_root_path, store, stale_bundle)
    with pytest.raises((U5VerificationError, U5BuildError)):
        verify_u5_evidence_root(stale_root_path, store, repo=REPO)
    with pytest.raises((U5VerificationError, U5BuildError)):
        load_verified_u5_coverage_registry(
            root_path=stale_root_path,
            bundle_path=stale_bundle,
            store_path=tmp_path / "stale-runtime-store",
            repo=REPO,
        )

    stale_bundle = tmp_path / "stale-u4-bundle.zip"
    stale_bundle.write_bytes(U4_BUNDLE.read_bytes() + b"substituted")
    with pytest.raises(U5BuildError, match="U4 portable bundle identity"):
        build_u5_evidence(
            repo=REPO,
            store=LocalAuthorityStore(tmp_path / "stale-bundle-store"),
            u4_root_path=U4_ROOT,
            u4_bundle_path=stale_bundle,
        )


def test_legacy_root_cannot_be_relabelled_as_u5():
    with pytest.raises(ValidationError):
        U5EvidenceRoot.model_validate_json(U4_ROOT.read_bytes())


def test_checked_in_u5_closure_verifies_and_loads_from_empty_store(tmp_path):
    assert U5_ROOT.is_file() and U5_BUNDLE.is_file()
    store = LocalAuthorityStore(tmp_path / "checked-u5-store")
    restore_portable_bundle(U5_BUNDLE, store, U5_ROOT)
    root, manifest, report = verify_u5_evidence_root(
        U5_ROOT,
        store,
        repo=REPO,
        authority_commit=U5_COMMIT_SHA,
    )
    assert root.qualification_state.value == "draft" and not root.claim_eligible
    assert len(manifest.coverage_bindings) == 53
    assert report.record_deletion_implications_rejected == 122364
    registry = load_verified_u5_coverage_registry(
        root_path=U5_ROOT,
        bundle_path=U5_BUNDLE,
        store_path=tmp_path / "checked-u5-runtime-store",
        repo=REPO,
        authority_commit=U5_COMMIT_SHA,
    )
    assert registry.root_sha256 == sha256_bytes(U5_ROOT.read_bytes())
