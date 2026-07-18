from __future__ import annotations

import json
import zipfile
from collections import defaultdict
from pathlib import Path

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
    record = load_verified_finalized_selection(REPO)
    stored = REPO / FINALIZED_SPEC_PATH

    assert stored.read_bytes() == canonical_json_bytes(record)
    assert FinalizedSelectionRecord.model_validate_json(stored.read_bytes()) == record
    assert record.prereg_commit_sha == "2ecdf38"
    assert record.successor_prereg_commit_sha == "a77aabcb2aa607f987f562ad6523245d05680784"
    assert record.predecessor_v1_artifacts_excluded is True
    assert record.selection_strata == SELECTION_STRATA
    assert record.selected_case_count == 11
    assert tuple(item.stratum for item in record.selected_cases) == SELECTION_STRATA
    assert all(0 < item.candidate_count <= 64 for item in record.pool_counts)
    assert record.u3_candidate_count == 63
    assert record.round6_exposure_case_count == 193
    assert record.read_only_repeatable_read is True
    assert record.model_outcomes_observed is False
    assert record.provider_calls == record.model_calls == record.training_calls == 0
    assert record.actual_cost_usd == "0.00"


def test_portable_archive_is_exact_and_all_selected_cases_are_eligible() -> None:
    record = load_verified_finalized_selection(REPO)
    archive_path = REPO / record.portable_archive_path
    assert sha256_bytes(archive_path.read_bytes()) == record.portable_archive_sha256

    with zipfile.ZipFile(archive_path) as archive:
        assert tuple(sorted(archive.namelist())) == tuple(sorted(ARCHIVE_MEMBERS))
        selected = [json.loads(line) for line in archive.read("selected_cases.jsonl").splitlines()]
        decisions = {
            row["candidate"]["candidate_id"]: row
            for row in (
                json.loads(line) for line in archive.read("exposure_decisions.jsonl").splitlines()
            )
        }
        manifest = json.loads(archive.read("manifest.json"))

    assert len(selected) == 11
    assert all(decisions[row["candidate_id"]]["eligible"] for row in selected)
    party_answerables = [
        row
        for row in selected
        if row["stratum"]
        in {
            "party_at_vote_control_answerable",
            "party_at_vote_switcher_answerable",
        }
    ]
    assert len(party_answerables) == 2
    assert all(row["params"]["congress"] == "119" for row in party_answerables)
    assert all(row["params"]["vote_year"] == 2026 for row in party_answerables)
    assert all(
        row["task_specific_target_event_ids"]
        == [
            task_event_identity(
                row["template_id"],
                (row["params"]["person_id"],),
                row["params"]["vote_event_id"],
            )
        ]
        for row in party_answerables
    )
    assert manifest["selection_set_sha256"] == record.selection_set_sha256
    assert manifest["u3_candidate_count"] == 63
    assert manifest["round6_exposure_case_count"] == 193


def test_old_blocker_history_is_preserved() -> None:
    record = load_verified_finalized_selection(REPO)
    old = REPO / "lab/qualification/specs/u8b_preflight_finalization_blocked.json"
    assert sha256_bytes(old.read_bytes()) == record.preserved_blocker_file_sha256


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
