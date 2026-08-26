from __future__ import annotations

from dataclasses import asdict

import pytest

from lab.eval_v2.contracts import (
    AdmissionVerdict,
    AnswerVerdict,
    EvidenceState,
    OutcomeOwner,
    QualificationVerdict,
    SampleEvaluation,
    SubmissionMappingError,
    malformed_submission_evaluation,
    normalize_model_boolean,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (True, True),
        (False, False),
        ("true", True),
        ("TRUE", True),
        (" false ", False),
        ("False", False),
    ],
)
def test_model_boolean_mapping_accepts_only_explicit_boolean_forms(
    raw: object, expected: bool
) -> None:
    assert normalize_model_boolean(raw) is expected


@pytest.mark.parametrize("raw", [1, 0, None, "", "yes", "0", [], {}])
def test_model_boolean_mapping_rejects_ambiguous_coercions(raw: object) -> None:
    with pytest.raises(SubmissionMappingError, match="expected a JSON boolean"):
        normalize_model_boolean(raw)


def test_answer_evidence_and_admission_remain_independent() -> None:
    evaluation = SampleEvaluation(
        answer_verdict=AnswerVerdict.PASS,
        evidence_qualification=QualificationVerdict.FAIL,
        corpus_admission=AdmissionVerdict.REJECT,
        evidence_state=EvidenceState.TRUNCATED,
        owner=OutcomeOwner.MODEL,
        reason="answer is correct but the evidence payload is incomplete",
    )

    assert evaluation.answer_verdict is AnswerVerdict.PASS
    assert evaluation.evidence_qualification is QualificationVerdict.FAIL
    assert evaluation.corpus_admission is AdmissionVerdict.REJECT
    assert "correct" not in asdict(evaluation)


def test_corpus_admission_requires_answer_and_evidence_passes() -> None:
    with pytest.raises(ValueError, match="corpus admission requires"):
        SampleEvaluation(
            answer_verdict=AnswerVerdict.PASS,
            evidence_qualification=QualificationVerdict.FAIL,
            corpus_admission=AdmissionVerdict.ADMIT,
            evidence_state=EvidenceState.TRUNCATED,
            owner=OutcomeOwner.MODEL,
        )


def test_every_evidence_state_has_a_distinct_serialized_value() -> None:
    serialized = {state.value for state in EvidenceState}

    assert serialized == {
        "observed",
        "complete_empty",
        "scope_unavailable",
        "not_queried",
        "truncated",
        "tool_error",
    }


def test_mapping_errors_are_visible_apparatus_owned_outcomes() -> None:
    error = SubmissionMappingError("refused", "yes")
    evaluation = malformed_submission_evaluation(error)

    assert evaluation.answer_verdict is AnswerVerdict.MALFORMED
    assert evaluation.evidence_qualification is QualificationVerdict.NOT_EVALUATED
    assert evaluation.corpus_admission is AdmissionVerdict.NOT_EVALUATED
    assert evaluation.owner is OutcomeOwner.APPARATUS
    assert "refused" in (evaluation.reason or "")
