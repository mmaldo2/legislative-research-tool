from __future__ import annotations

from copy import deepcopy

import pytest

from lab.experiments.round6_twin_intake import require_u3_pairwise2_population
from lab.qualification.source_snapshot import (
    PairwiseTaskContract,
    Phase1PairwiseSpec,
    build_candidate_ledger,
    build_source_snapshot,
    load_source_snapshot,
    regenerate_pairwise2_items,
)
from tests.test_lab.test_qualification_source import _dependencies, _rows


def _snapshot(rows: list[dict] | None = None):
    built = build_source_snapshot(rows or _rows(), dependency_digests=_dependencies())
    return load_source_snapshot(built.manifest, built.payload)


def _spec(**updates) -> Phase1PairwiseSpec:
    values = {
        "seed": 7,
        "n_answerable": 1,
        "n_ambiguity_twins": 1,
        "split": "dev",
        "train_split": "eval",
        "twin_design": "r6_ambiguous_v1",
        "ambiguous_queries": ("Alice", "Bob"),
        "training_member_ids": (),
        "task_contract": PairwiseTaskContract(
            intended_construct="pairwise vote-record comparison",
            authentic_workflow="compare two legislators over a frozen roll-call window",
            authoritative_interpretation="recorded House yea/nay positions",
            question_to_gold="count shared yea/nay events and equal positions",
            answerability_and_uniqueness="two distinct uniquely resolved people",
            legitimate_empty_answer="{agreements: 0, shared_events: 0}",
            refusal_conditions=("ambiguous entity", "missing entity"),
            accepted_answer_shape="exact integer dict",
            boundary_classes=("zero shared", "partial agreement"),
            known_shortcuts=("always refuse",),
            shortcut_evidence_status="missing",
            permitted_conclusions=("exact task envelope only",),
            prohibited_conclusions=("general legislative reliability",),
            known_limitations=("one Congress",),
        ),
    }
    values.update(updates)
    return Phase1PairwiseSpec(**values)


def test_candidate_ledger_records_selected_and_unselected_without_top_up():
    rows = _rows()
    for index, (pid, name) in enumerate(
        (("C000001", "Rep. Cedar, Carol [D-CC-3]"), ("D000001", "Rep. Delta, Dan [R-DD-4]")),
        start=3,
    ):
        rows.extend(
            [
                {
                    "table": "people",
                    "identity": pid,
                    "values": {"id": pid, "name": name, "bioguide_id": pid, "party": "D"},
                },
                {
                    "table": "vote_records",
                    "identity": f"e1|{pid}",
                    "values": {
                        "id": index,
                        "vote_event_id": "e1",
                        "person_id": pid,
                        "option": "yea",
                    },
                },
            ]
        )
    ledger = build_candidate_ledger(_snapshot(rows), _spec(n_ambiguity_twins=0))
    answerable = [x for x in ledger.candidates if x.construction_class == "answerable_pair"]
    assert len(answerable) == 2
    assert [x.disposition for x in answerable].count("accepted") == 1
    assert [x.disposition for x in answerable].count("not_selected") == 1
    assert ledger.rates["answerable_pair"].total == 2


def test_candidate_rejection_does_not_draw_a_replacement():
    rows = deepcopy(_rows())
    rows[3]["values"]["name"] = "Rep. Able, Alice [D-AA-1]"
    rows[4]["values"]["name"] = "Rep. Able, Alice [R-BB-2]"
    ledger = build_candidate_ledger(_snapshot(rows), _spec(n_ambiguity_twins=0))
    candidate = next(x for x in ledger.candidates if x.construction_class == "answerable_pair")
    assert candidate.disposition == "rejected"
    assert "unintended_name_ambiguity" in candidate.rejection_reasons
    assert ledger.accepted_count == 0


def test_ambiguity_twins_bind_matches_and_reject_overlap_or_train_entities():
    ledger = build_candidate_ledger(_snapshot(), _spec())
    twin = next(x for x in ledger.candidates if x.construction_class == "ambiguity_twin")
    assert twin.disposition == "accepted"
    assert twin.entity_tuple == ("Alice", "Bob")
    assert twin.resolved_members == (("A000001",), ("B000001",))

    overlapping = deepcopy(_rows())
    overlapping[3]["values"]["name"] = "Rep. Able, Alice Bob [D-AA-1]"
    bad = build_candidate_ledger(_snapshot(overlapping), _spec())
    twin = next(x for x in bad.candidates if x.construction_class == "ambiguity_twin")
    assert twin.disposition == "rejected"
    assert "overlapping_entity_resolution" in twin.rejection_reasons

    contaminated = build_candidate_ledger(_snapshot(), _spec(training_member_ids=("A000001",)))
    twin = next(x for x in contaminated.candidates if x.construction_class == "ambiguity_twin")
    assert twin.disposition == "rejected"
    assert "training_entity_overlap" in twin.rejection_reasons


def test_candidate_identity_is_canonical_and_binds_rules():
    first = build_candidate_ledger(_snapshot(), _spec())
    reordered = build_candidate_ledger(_snapshot(list(reversed(_rows()))), _spec())
    assert first.ledger_sha256 == reordered.ledger_sha256
    assert build_candidate_ledger(_snapshot(), _spec(seed=8)).ledger_sha256 != first.ledger_sha256


def test_answerable_member_training_overlap_is_a_hard_rejection():
    ledger = build_candidate_ledger(
        _snapshot(), _spec(n_ambiguity_twins=0, training_member_ids=("A000001",))
    )
    candidate = next(
        item for item in ledger.candidates if item.construction_class == "answerable_pair"
    )
    assert candidate.disposition == "rejected"
    assert "training_entity_overlap" in candidate.rejection_reasons


def test_candidate_ledger_rejects_duplicate_semantic_identities():
    with pytest.raises(ValueError, match="ambiguous queries must be unique"):
        _spec(ambiguous_queries=("Alice", "Alice"))


def test_candidate_ledger_self_digest_must_fire_on_tampering():
    ledger = build_candidate_ledger(_snapshot(), _spec())
    payload = ledger.model_dump(mode="python")
    payload["accepted_count"] += 1
    with pytest.raises(ValueError, match="accepted_count"):
        type(ledger).model_validate(payload)


def test_round6_intake_cannot_top_up_or_use_a_rejected_u3_candidate():
    rows = deepcopy(_rows())
    rows[3]["values"]["name"] = "Rep. Able, Alice [D-AA-1]"
    rows[4]["values"]["name"] = "Rep. Able, Alice [R-BB-2]"
    spec = _spec(n_ambiguity_twins=0)
    ledger = build_candidate_ledger(_snapshot(rows), spec)
    with pytest.raises(RuntimeError, match="no top-up allowed"):
        require_u3_pairwise2_population(_snapshot(rows), ledger, spec)


def test_round6_intake_rejects_ledger_from_stale_spec():
    snapshot = _snapshot()
    spec = _spec(n_ambiguity_twins=0)
    ledger = build_candidate_ledger(snapshot, spec)
    with pytest.raises(RuntimeError, match="stale.*specification"):
        require_u3_pairwise2_population(snapshot, ledger, _spec(seed=8, n_ambiguity_twins=0))


def test_candidate_determining_closure_moves_with_vote_row():
    original = build_candidate_ledger(_snapshot(), _spec(n_ambiguity_twins=0))
    changed_rows = deepcopy(_rows())
    changed_rows[-1]["values"]["option"] = "yea"
    changed = build_candidate_ledger(_snapshot(changed_rows), _spec(n_ambiguity_twins=0))
    first = next(x for x in original.candidates if x.construction_class == "answerable_pair")
    second = next(x for x in changed.candidates if x.construction_class == "answerable_pair")
    assert first.determining_closure.row_refs_sha256 != second.determining_closure.row_refs_sha256


def test_candidate_resolution_universe_moves_when_a_nonmatch_becomes_a_match():
    rows = deepcopy(_rows())
    rows.extend(
        [
            {
                "table": "people",
                "identity": "C000001",
                "values": {
                    "id": "C000001",
                    "name": "Rep. Cedar, Carol [D-CC-3]",
                    "bioguide_id": "C000001",
                    "party": "D",
                },
            },
            {
                "table": "vote_records",
                "identity": "e1|C000001",
                "values": {
                    "id": 3,
                    "vote_event_id": "e1",
                    "person_id": "C000001",
                    "option": "yea",
                },
            },
        ]
    )
    before = build_candidate_ledger(_snapshot(rows), _spec())
    rows[-2]["values"]["name"] = "Rep. Able, Alice [D-CC-3]"
    after = build_candidate_ledger(_snapshot(rows), _spec())
    first = next(x for x in before.candidates if x.construction_class == "ambiguity_twin")
    second = next(x for x in after.candidates if x.construction_class == "ambiguity_twin")
    assert first.resolution_universe_sha256 != second.resolution_universe_sha256


def test_accepted_prompt_and_gold_regenerate_from_frozen_bytes_only():
    spec = _spec(n_ambiguity_twins=0)
    snapshot = _snapshot()
    ledger = build_candidate_ledger(snapshot, spec)
    items = regenerate_pairwise2_items(snapshot, ledger, spec)
    assert len(items) == 1
    assert items[0]["gold"] == {"agreements": 0, "shared_events": 1}
    assert "Rep. Able, Alice" in items[0]["prompt"]
    assert items[0]["claim_eligible"] is False
