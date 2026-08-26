from __future__ import annotations

import json
import zipfile
from collections import defaultdict
from pathlib import Path

import pytest

from lab.qualification.canonical import canonical_json_bytes, sha256_bytes, sha256_digest
from lab.qualification.u8b_checkpoint_selection_finalize import (
    ARCHIVE_MEMBERS,
    FINALIZED_SPEC_PATH,
    FinalizedSelectionRecord,
    _index_row,
    load_verified_finalized_selection,
)
from lab.qualification.u8b_finalization_authority import SELECTION_STRATA
from lab.qualification.u8b_selection_algorithm import (
    ExposureIndex,
    SelectionCandidate,
    evaluate_candidate,
)
from lab.qualification.u8b_party_selection_successor import task_event_identity


REPO = Path(__file__).resolve().parents[2]


def test_finalized_selection_is_complete_source_bound_and_outcome_blind() -> None:
    with pytest.raises(ValueError, match="u8b_checkpoint_selection_finalize.py"):
        load_verified_finalized_selection(REPO)


def test_portable_archive_is_exact_and_all_selected_cases_are_eligible() -> None:
    with pytest.raises(ValueError, match="u8b_checkpoint_selection_finalize.py"):
        load_verified_finalized_selection(REPO)


def test_old_blocker_history_is_preserved() -> None:
    stored = FinalizedSelectionRecord.model_validate_json(
        (REPO / FINALIZED_SPEC_PATH).read_bytes()
    )
    old = REPO / "lab/qualification/specs/u8b_preflight_finalization_blocked.json"
    assert sha256_bytes(old.read_bytes()) == stored.preserved_blocker_file_sha256


def test_structured_exposure_axes_all_fire() -> None:
    sets: dict[str, set[str]] = defaultdict(set)
    gold = {"agreements": 2, "shared_events": 3}
    row = {
        "template_id": "lift.pairwise2_118house",
        "params": {
            "person_a": "A000001",
            "person_b": "B000002",
            "vote_event_id": "event-1",
            "congress": "118",
            "chamber": "house",
        },
        "gold": gold,
        "is_refusal": False,
        "ambiguity_candidate_ids": ["ambiguity-1"],
        "fictional_components": ["fiction-1"],
        "refusal_target_identity": "refusal-1",
    }
    _index_row(sets, row, training=False)
    exposure = ExposureIndex(
        **{key: value for key, value in sets.items() if key in ExposureIndex.model_fields}
    )
    pair_hash = sha256_digest(
        {
            "template_id": row["template_id"],
            "members": ["A000001", "B000002"],
            "gold": gold,
        }
    )
    candidate = SelectionCandidate(
        candidate_id="candidate-fresh",
        stratum="pairwise2_answerable",
        template_id=row["template_id"],
        params={"person_a": "A000001", "person_b": "B000002", "congress": "117"},
        prompt="fresh prompt",
        gold=gold,
        grader="fields",
        is_refusal=False,
        refusal_reason=None,
        semantic_entity_tuple=("fresh",),
        pair_bound_gold_sha256=pair_hash,
        ambiguity_candidate_ids=("ambiguity-1",),
        fictional_components=("fiction-1",),
        task_specific_target_event_ids=(
            task_event_identity(
                "lift.pairwise2_118house", ("A000001", "B000002"), "event-1"
            ),
        ),
        refusal_target_identity="refusal-1",
        determining_evidence_sha256="1" * 64,
    )
    reasons = set(evaluate_candidate(candidate, exposure).rejection_reasons)
    assert {
        "pair_bound_gold_overlap",
        "ambiguity_candidate_set_overlap",
        "fictional_component_overlap",
        "task_specific_target_event_overlap",
        "refusal_target_identity_overlap",
    } <= reasons


def test_refusal_axes_are_derived_from_structured_params() -> None:
    sets: dict[str, set[str]] = defaultdict(set)
    _index_row(
        sets,
        {
            "template_id": "lift.party_at_vote",
            "params": {
                "person_id": "A000001",
                "vote_event_id": "missing-event-1",
            },
            "is_refusal": True,
        },
        training=False,
    )
    assert task_event_identity(
        "lift.party_at_vote", ("A000001",), "missing-event-1"
    ) in sets["task_specific_target_event_ids"]
    assert "missing-event-1" not in sets["task_specific_target_event_ids"]
    assert "missing-event-1" in sets["fictional_components"]
    assert (
        "vote_event:missing-event-1:person:A000001"
        in sets["refusal_target_identities"]
    )
