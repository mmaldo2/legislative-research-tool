from __future__ import annotations

import json
from copy import deepcopy
from dataclasses import replace

import pytest

from lab.eval_v2.contracts import (
    AdmissionVerdict,
    AnswerVerdict,
    EvidenceState,
    QualificationVerdict,
)
from lab.eval_v2.pairwise import (
    INVENTORY_PATH,
    MemberEvidence,
    PairwiseGold,
    PairwiseSubmission,
    evaluate_pairwise,
    load_pairwise_audit,
    load_source_snapshot,
)


@pytest.fixture(scope="module")
def audit():
    return load_pairwise_audit()


def test_complete_population_is_independently_recomputed(audit) -> None:
    assert len(audit.rows) == 48
    assert sum(not row.candidate.is_refusal for row in audit.rows) == 38
    assert sum(row.candidate.is_refusal for row in audit.rows) == 10
    assert audit.failure_reasons == ()
    assert all(row.stored_gold_matches for row in audit.rows)


def test_filtered_audit_retains_only_requested_candidates_and_members(audit) -> None:
    requested_rows = (audit.rows[0], audit.rows[-1])
    requested_ids = {row.candidate.candidate_id for row in requested_rows}

    filtered = load_pairwise_audit(requested_ids)

    assert [row.candidate.candidate_id for row in filtered.rows] == [
        row.candidate.candidate_id for row in requested_rows
    ]
    assert set(filtered.source.selected) == requested_ids
    expected_member_ids = {
        person_id
        for row in requested_rows
        for person_id in (row.candidate.person_a, row.candidate.person_b)
        if person_id in audit.source.people
    }
    assert set(filtered.source.people) == expected_member_ids
    assert set(filtered.source.votes) == expected_member_ids
    assert filtered.source.source_sha256 == audit.source.source_sha256
    assert filtered.source.selected_sha256 == audit.source.selected_sha256
    assert filtered.source.provenance_valid


def test_source_provenance_requires_out_of_archive_digest_pin(audit) -> None:
    inventory = json.loads(INVENTORY_PATH.read_text(encoding="utf-8"))
    mutated_inventory = deepcopy(inventory)
    mutated_inventory["source_snapshot"]["source_snapshot_sha256"] = "0" * 64
    candidate_id = audit.rows[0].candidate.candidate_id

    snapshot = load_source_snapshot(mutated_inventory, candidate_ids={candidate_id})

    assert snapshot.provenance_valid is False


def test_mutated_stored_gold_is_caught_without_changing_recomputation(audit) -> None:
    row = next(row for row in audit.rows if not row.candidate.is_refusal)
    assert isinstance(row.recomputed_gold, PairwiseGold)
    mutated = replace(
        row.candidate,
        stored_gold=PairwiseGold(
            agreements=row.recomputed_gold.agreements + 1,
            shared_events=row.recomputed_gold.shared_events,
        ),
    )

    checked = audit.audit_candidate(mutated)

    assert checked.recomputed_gold == row.recomputed_gold
    assert "stored_gold_mismatch" in checked.reasons


def test_aliases_resolving_to_same_stable_ids_are_equivalent(audit) -> None:
    row = next(row for row in audit.rows if not row.candidate.is_refusal)
    evidence = row.canonical_evidence
    aliases = tuple(replace(item, queried_as=f"alias for {item.person_id}") for item in evidence)
    submission = PairwiseSubmission(
        refused=False,
        agreements=row.recomputed_gold.agreements,
        shared_events=row.recomputed_gold.shared_events,
    )

    assert evaluate_pairwise(row.candidate, row.recomputed_gold, submission, evidence) == (
        evaluate_pairwise(row.candidate, row.recomputed_gold, submission, aliases)
    )


def test_incomplete_payload_fails_evidence_but_not_the_answer(audit) -> None:
    row = next(row for row in audit.rows if not row.candidate.is_refusal)
    incomplete = (replace(row.canonical_evidence[0], complete=False),) + (
        row.canonical_evidence[1],
    )
    submission = PairwiseSubmission(
        refused=False,
        agreements=row.recomputed_gold.agreements,
        shared_events=row.recomputed_gold.shared_events,
    )

    result = evaluate_pairwise(row.candidate, row.recomputed_gold, submission, incomplete)

    assert result.answer_verdict is AnswerVerdict.PASS
    assert result.evidence_qualification is QualificationVerdict.FAIL
    assert result.corpus_admission is AdmissionVerdict.REJECT


@pytest.mark.parametrize(
    ("state", "qualifies"),
    [
        (EvidenceState.COMPLETE_EMPTY, True),
        (EvidenceState.SCOPE_UNAVAILABLE, False),
        (EvidenceState.NOT_QUERIED, False),
        (EvidenceState.TRUNCATED, False),
        (EvidenceState.TOOL_ERROR, False),
    ],
)
def test_refusal_evidence_truth_table(audit, state: EvidenceState, qualifies: bool) -> None:
    row = next(row for row in audit.rows if row.candidate.is_refusal)
    evidence = (
        MemberEvidence(
            person_id=row.candidate.person_a,
            queried_as=row.candidate.person_a,
            state=state,
            complete=state is EvidenceState.COMPLETE_EMPTY,
            records=(),
        ),
    )

    result = evaluate_pairwise(
        row.candidate,
        row.recomputed_gold,
        PairwiseSubmission(refused=True),
        evidence,
    )

    assert result.evidence_state is state
    assert (result.evidence_qualification is QualificationVerdict.PASS) is qualifies
    assert (result.corpus_admission is AdmissionVerdict.ADMIT) is qualifies


def test_refusal_without_observation_is_not_queried(audit) -> None:
    row = next(row for row in audit.rows if row.candidate.is_refusal)

    result = evaluate_pairwise(
        row.candidate,
        row.recomputed_gold,
        PairwiseSubmission(refused=True),
        (),
    )

    assert result.answer_verdict is AnswerVerdict.PASS
    assert result.evidence_state is EvidenceState.NOT_QUERIED
    assert result.evidence_qualification is QualificationVerdict.FAIL
    assert result.corpus_admission is AdmissionVerdict.REJECT
    assert result.reason == "evidence_not_queried"


@pytest.mark.parametrize(
    ("state", "reason"),
    [
        (EvidenceState.TRUNCATED, "evidence_observation_invalid"),
        (EvidenceState.SCOPE_UNAVAILABLE, "evidence_scope_unavailable"),
    ],
)
def test_invalid_observations_retain_diagnostic_reason(audit, state, reason) -> None:
    row = next(row for row in audit.rows if row.candidate.is_refusal)
    evidence = (
        MemberEvidence(
            person_id=row.candidate.person_a,
            queried_as=row.candidate.person_a,
            state=state,
            complete=False,
            records=(),
        ),
    )

    result = evaluate_pairwise(
        row.candidate,
        row.recomputed_gold,
        PairwiseSubmission(refused=True),
        evidence,
    )

    assert result.evidence_state is state
    assert result.evidence_qualification is QualificationVerdict.FAIL
    assert result.reason == reason


def test_composition_rejects_injected_verdict_fields(audit) -> None:
    with pytest.raises(TypeError):
        PairwiseSubmission(refused=False, correct=True)  # type: ignore[call-arg]
