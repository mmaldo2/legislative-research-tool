from __future__ import annotations

import json
import shutil
import zipfile
from pathlib import Path

import pytest

from lab.qualification.canonical import canonical_json_bytes, sha256_bytes
from lab.qualification.source_snapshot import canonical_document_bytes
from lab.qualification.store import LocalAuthorityStore
from lab.qualification.u4_evidence import (
    ProductionExecutorBinding,
    U4AssessmentSet,
    U4DependencyInventory,
    U4EvidenceManifest,
    U4EvidenceRoot,
)
from lab.qualification.verify_u4 import (
    U4VerificationError,
    _verify_dependencies,
    restore_portable_bundle,
    verify_u4_evidence_root,
)

ROOT = Path("lab/qualification/registry/phase1_pairwise2_u4_draft.json")
BUNDLE = Path("lab/qualification/portable/phase1_pairwise2_u4_draft.zip")


def test_u4_offline_verifier_module_exists():
    assert callable(verify_u4_evidence_root)


def _load_authority(store, ref, model_type):
    return model_type.model_validate_json(store.get_bytes(ref))


def _write_root(tmp_path, root, manifest, store, name):
    manifest_ref = store.put_bytes(canonical_document_bytes(manifest))
    changed_root = root.model_copy(update={"evidence_manifest": manifest_ref})
    path = tmp_path / name
    path.write_bytes(canonical_document_bytes(changed_root))
    return path


def test_offline_verifier_kills_wrong_computation_and_partial_population(tmp_path):
    store = LocalAuthorityStore(tmp_path / "cas")
    restore_portable_bundle(BUNDLE, store, ROOT)
    root = U4EvidenceRoot.model_validate_json(ROOT.read_bytes())
    manifest = _load_authority(store, root.evidence_manifest, U4EvidenceManifest)

    binding = manifest.trace_bindings[0]
    executor = _load_authority(store, binding.executor_binding, ProductionExecutorBinding)
    assessment_set = _load_authority(store, manifest.assessments, U4AssessmentSet)

    def mutated_root(mutator, name):
        trace = json.loads(store.get_bytes(binding.trace))
        mutator(trace)
        trace_ref = store.put_bytes(canonical_json_bytes(trace))
        executor_ref = store.put_bytes(
            canonical_document_bytes(executor.model_copy(update={"trace_sha256": trace_ref.sha256}))
        )
        changed_binding = binding.model_copy(
            update={"trace": trace_ref, "executor_binding": executor_ref}
        )
        changed_items = tuple(
            item.model_copy(update={"trace_sha256": trace_ref.sha256})
            if item.candidate_id == binding.candidate_id
            else item
            for item in assessment_set.items
        )
        changed_assessments = store.put_bytes(
            canonical_document_bytes(assessment_set.model_copy(update={"items": changed_items}))
        )
        changed_manifest = manifest.model_copy(
            update={
                "trace_bindings": (changed_binding, *manifest.trace_bindings[1:]),
                "assessments": changed_assessments,
            }
        )
        return _write_root(tmp_path, root, changed_manifest, store, name)

    wrong_root = mutated_root(
        lambda trace: trace["calculation"].__setitem__(
            "agreements", trace["calculation"]["agreements"] + 1
        ),
        "wrong-compute.json",
    )
    with pytest.raises(U4VerificationError, match="calculation"):
        verify_u4_evidence_root(wrong_root, store)

    hidden_root = mutated_root(
        lambda trace: trace["calls"][0]["arguments"].__setitem__("canonical_id", "HIDDEN"),
        "hidden-id.json",
    )
    with pytest.raises(U4VerificationError, match="find_people arguments"):
        verify_u4_evidence_root(hidden_root, store)

    accounting_root = mutated_root(
        lambda trace: trace["budget_usage"].__setitem__("tool_calls", 4),
        "wrong-accounting.json",
    )
    with pytest.raises(U4VerificationError, match="budget usage"):
        verify_u4_evidence_root(accounting_root, store)

    def mutate_self_consistent_observation(trace, call_index, mutator):
        call = trace["calls"][call_index]
        old_size = call["observation_bytes"]
        mutator(call["observation"])
        raw = json.dumps(call["observation"], separators=(",", ":"))
        call["observation_raw_text"] = raw
        call["observation_digest"] = sha256_bytes(raw.encode("utf-8"))
        call["observation_bytes"] = len(raw.encode("utf-8"))
        delta = call["observation_bytes"] - old_size
        trace["budget_usage"]["observation_bytes"] += delta
        trace["budget_usage"]["context_upper_bound_bytes"] += delta

    for marker, value in (
        ("error", "synthetic tool failure"),
        ("truncated", True),
        ("has_more", True),
        ("next_cursor", "cursor-2"),
        ("next_page", 2),
    ):
        marker_root = mutated_root(
            lambda trace, marker=marker, value=value: mutate_self_consistent_observation(
                trace, 2, lambda observation: observation.__setitem__(marker, value)
            ),
            f"position-{marker}.json",
        )
        with pytest.raises(U4VerificationError, match="live oracle contract"):
            verify_u4_evidence_root(marker_root, store)

    resolution_error_root = mutated_root(
        lambda trace: mutate_self_consistent_observation(
            trace,
            0,
            lambda observation: observation.__setitem__("error", "synthetic tool failure"),
        ),
        "resolution-error.json",
    )
    with pytest.raises(U4VerificationError, match="find_people observation.*live oracle"):
        verify_u4_evidence_root(resolution_error_root, store)

    malformed_person_root = mutated_root(
        lambda trace: mutate_self_consistent_observation(
            trace,
            0,
            lambda observation: observation["people"][0].pop("name"),
        ),
        "resolution-malformed-person.json",
    )
    with pytest.raises(U4VerificationError, match="find_people observation.*live oracle"):
        verify_u4_evidence_root(malformed_person_root, store)

    for label, options in (
        ("unknown", ["not-a-vote"]),
        ("duplicate", ["yea", "yea"]),
    ):
        legend_root = mutated_root(
            lambda trace, options=options: mutate_self_consistent_observation(
                trace,
                2,
                lambda observation: observation["legend"].__setitem__("options", options),
            ),
            f"position-legend-{label}.json",
        )
        with pytest.raises(U4VerificationError, match="position observation.*live oracle"):
            verify_u4_evidence_root(legend_root, store)

    partial_manifest = manifest.model_copy(update={"trace_bindings": manifest.trace_bindings[:-1]})
    partial_root = _write_root(tmp_path, root, partial_manifest, store, "partial.json")
    with pytest.raises(U4VerificationError, match="partial or substituted"):
        verify_u4_evidence_root(partial_root, store)


def test_bundle_restore_rejects_duplicate_and_unexpected_valid_members(tmp_path):
    duplicate = tmp_path / "duplicate.zip"
    payload = b"{}"
    digest = sha256_bytes(payload)
    name = f"sha256/{digest[:2]}/{digest}"
    with zipfile.ZipFile(duplicate, "w") as zf:
        zf.writestr(name, payload)
        zf.writestr(name, payload)
    with pytest.raises(U4VerificationError, match="duplicate"):
        restore_portable_bundle(duplicate, LocalAuthorityStore(tmp_path / "duplicate-cas"))

    extra = tmp_path / "extra.zip"
    shutil.copyfile(BUNDLE, extra)
    extra_payload = b"unreachable but digest-valid"
    extra_digest = sha256_bytes(extra_payload)
    with zipfile.ZipFile(extra, "a") as zf:
        zf.writestr(f"sha256/{extra_digest[:2]}/{extra_digest}", extra_payload)
    with pytest.raises(U4VerificationError, match="member set is not exact"):
        restore_portable_bundle(extra, LocalAuthorityStore(tmp_path / "extra-cas"), ROOT)


def test_dependency_policy_tuples_cannot_disable_verification(tmp_path):
    store = LocalAuthorityStore(tmp_path / "cas")
    restore_portable_bundle(BUNDLE, store, ROOT)
    root = U4EvidenceRoot.model_validate_json(ROOT.read_bytes())
    manifest = _load_authority(store, root.evidence_manifest, U4EvidenceManifest)
    inventory = _load_authority(store, manifest.dependency_inventory, U4DependencyInventory)
    for field in ("production_symbols", "prohibited_oracle_imports"):
        mutated = inventory.model_copy(update={field: ()})
        with pytest.raises(U4VerificationError, match="policy is partial or substituted"):
            _verify_dependencies(mutated, store, Path.cwd(), authority_commit=None)
