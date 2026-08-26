from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from lab.qualification.canonical import sha256_bytes, sha256_digest
from lab.qualification.oracle import _parse_prompt
from lab.qualification.source_snapshot import (
    Phase1EvidenceManifest,
    Phase1EvidenceRoot,
    SourceSnapshotManifest,
    load_source_snapshot,
)
from lab.qualification.store import LocalAuthorityStore
from lab.qualification.u3_successor import (
    OLD_BUNDLE_PATH,
    OLD_ROOT_PATH,
    SPEC_PATH,
    TASK_ID,
    SuccessorPairwiseSpec,
    U3SuccessorError,
    _full_commit_sha,
    _render_prompt,
    _training_pair,
    audit_shortcuts,
    audit_successor_boundaries,
    audit_training_exposure,
    build_successor_candidate_ledger,
    build_training_exposure_frame,
    canonical_pair_construction,
    load_successor_spec,
    regenerate_successor_items,
    source_audit_satisfies_spec,
)
from lab.qualification.verify_u3 import restore_portable_bundle


@pytest.fixture(scope="module")
def successor_inputs(tmp_path_factory):
    store = LocalAuthorityStore(tmp_path_factory.mktemp("u3-successor-store"))
    restore_portable_bundle(Path(OLD_BUNDLE_PATH), store)
    root = Phase1EvidenceRoot.model_validate_json(Path(OLD_ROOT_PATH).read_bytes())
    manifest = Phase1EvidenceManifest.model_validate_json(store.get_bytes(root.evidence_manifest))
    source_manifest = SourceSnapshotManifest.model_validate_json(
        store.get_bytes(manifest.source_manifest)
    )
    snapshot = load_source_snapshot(source_manifest, store.get_bytes(manifest.source_snapshot))
    spec, _ = load_successor_spec(Path(SPEC_PATH))
    payloads = {item.name: store.get_bytes(item.artifact) for item in manifest.training_inputs}
    exposure = build_training_exposure_frame(payloads, spec)
    ledger = build_successor_candidate_ledger(snapshot, spec, exposure)
    return snapshot, spec, exposure, ledger


def test_successor_spec_is_canonical_and_order_insensitive_pair_identity():
    spec, payload = load_successor_spec(Path(SPEC_PATH))
    assert spec.schema_version == "phase1-pairwise2-spec/v2"
    assert payload.endswith(b"\n")
    assert canonical_pair_construction("A000001", "B000001") == canonical_pair_construction(
        "B000001", "A000001"
    )
    assert _full_commit_sha("a" * 40, "commit") == "a" * 40
    with pytest.raises(ValueError, match="Git object SHA"):
        _full_commit_sha("a" * 64, "commit")


def test_successor_population_is_fresh_valid_and_exact(successor_inputs):
    snapshot, spec, exposure, ledger = successor_inputs
    assert len(exposure.supervised_target_member_ids) == 269
    assert len(exposure.model_visible_member_ids) == 1252
    assert len(exposure.pair_constructions) == 131
    answerable = ledger.rates["answerable_pair"]
    ambiguity = ledger.rates["ambiguity_twin"]
    assert (answerable.accepted, answerable.not_selected, answerable.rejected) == (30, 23, 0)
    assert (ambiguity.accepted, ambiguity.not_selected, ambiguity.rejected) == (7, 3, 0)
    audit = audit_training_exposure(snapshot, ledger, exposure)
    assert audit.internally_passed
    assert len(audit.selected_member_ids) == 68
    assert audit.selected_model_visible_member_ids == audit.selected_member_ids
    boundary = audit_successor_boundaries(snapshot, ledger, spec)
    assert boundary.passed and not boundary.missing_classes
    shortcut = audit_shortcuts(snapshot, ledger, spec)
    assert shortcut.passed
    assert shortcut.maximum_exact_accuracy == pytest.approx(2 / 30)
    ambiguity_items = [
        item for item in regenerate_successor_items(snapshot, ledger) if item["is_refusal"]
    ]
    assert len(ambiguity_items) == 7
    for item in ambiguity_items:
        query_a, query_b, congress, chamber = _parse_prompt(item["prompt"])
        assert query_a and query_b and congress == "118" and chamber == "house"
        assert item["refusal_reason"] == "person_ambiguous"


def test_exposure_mutations_must_fire(successor_inputs):
    snapshot, _, exposure, ledger = successor_inputs
    selected = next(
        item
        for item in ledger.candidates
        if item.construction_class == "answerable_pair" and item.disposition == "accepted"
    )
    pair = (selected.entity_tuple[0], selected.entity_tuple[1])
    prompt = _render_prompt(snapshot, pair)
    from lab.qualification.source_snapshot import _pair_gold

    agreements, shared = _pair_gold(snapshot, *pair)
    construction = canonical_pair_construction(*pair)
    mutations = (
        exposure.model_copy(
            update={
                "supervised_target_member_ids": tuple(
                    sorted((*exposure.supervised_target_member_ids, pair[0]))
                )
            }
        ),
        exposure.model_copy(
            update={
                "pair_constructions": tuple(sorted((*exposure.pair_constructions, construction)))
            }
        ),
        exposure.model_copy(
            update={
                "prompt_sha256": tuple(
                    sorted((*exposure.prompt_sha256, sha256_bytes(prompt.encode())))
                )
            }
        ),
        exposure.model_copy(
            update={
                "pair_bound_gold_sha256": tuple(
                    sorted(
                        (
                            *exposure.pair_bound_gold_sha256,
                            sha256_digest(
                                {
                                    "construction": construction,
                                    "gold": {
                                        "agreements": agreements,
                                        "shared_events": shared,
                                    },
                                }
                            ),
                        )
                    )
                )
            }
        ),
    )
    for mutated in mutations:
        assert not audit_training_exposure(snapshot, ledger, mutated).internally_passed


def test_ambiguity_floor_fails_without_top_up_and_smaller_n_is_prefix(successor_inputs):
    snapshot, spec, exposure, ledger = successor_inputs
    with pytest.raises(U3SuccessorError, match="ambiguity universe has 10.*floor is 11"):
        build_successor_candidate_ledger(
            snapshot, spec.model_copy(update={"ambiguity_universe_floor": 11}), exposure
        )
    smaller = build_successor_candidate_ledger(
        snapshot, spec.model_copy(update={"n_ambiguity_twins": 3}), exposure
    )
    full_prefix = [
        item.entity_tuple
        for item in ledger.candidates
        if item.construction_class == "ambiguity_twin" and item.disposition == "accepted"
    ][:3]
    smaller_selected = [
        item.entity_tuple
        for item in smaller.candidates
        if item.construction_class == "ambiguity_twin" and item.disposition == "accepted"
    ]
    assert smaller_selected == full_prefix


def test_training_input_closure_rejects_extra_or_hash_divergent_payload(successor_inputs):
    _, spec, _, _ = successor_inputs
    with pytest.raises(U3SuccessorError, match="missing or expanded"):
        build_training_exposure_frame({"extra.jsonl": b"{}\n"}, spec)


def test_non_id_training_keys_fail_closed_but_frozen_synthetic_refusal_is_explicit():
    refusal = {
        "template_id": TASK_ID,
        "key": [f"{TASK_ID}:4520:refusal:NX-4520-0000", 0],
        "reason": "refusal_correct",
    }
    assert _training_pair(refusal) is None
    with pytest.raises(U3SuccessorError, match="does not bind two Bioguide IDs"):
        _training_pair(
            {
                "template_id": TASK_ID,
                "key": [f"{TASK_ID}:4520:Jane-Doe:John-Doe", 0],
            }
        )


def test_frozen_source_error_ceiling_and_boundary_minimum_are_live(successor_inputs):
    _, spec, _, _ = successor_inputs
    audit = SimpleNamespace(
        qualification_satisfied=True,
        undetected_error_upper_bound_95=spec.tolerated_source_error_rate,
    )
    assert source_audit_satisfies_spec(audit, spec)
    audit.undetected_error_upper_bound_95 += 1e-6
    assert not source_audit_satisfies_spec(audit, spec)
    with pytest.raises(ValueError, match="minimum_boundary_evidence_per_class"):
        SuccessorPairwiseSpec.model_validate(
            {**spec.model_dump(mode="json"), "minimum_boundary_evidence_per_class": 2}
        )
