"""Typed scientific outcomes for the clean evaluation path."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class AnswerVerdict(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    MALFORMED = "malformed"
    NOT_EVALUATED = "not_evaluated"


class QualificationVerdict(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    NOT_EVALUATED = "not_evaluated"


class AdmissionVerdict(StrEnum):
    ADMIT = "admit"
    REJECT = "reject"
    NOT_EVALUATED = "not_evaluated"


class EvidenceState(StrEnum):
    OBSERVED = "observed"
    COMPLETE_EMPTY = "complete_empty"
    SCOPE_UNAVAILABLE = "scope_unavailable"
    NOT_QUERIED = "not_queried"
    TRUNCATED = "truncated"
    TOOL_ERROR = "tool_error"


class OutcomeOwner(StrEnum):
    MODEL = "model"
    EVALUATOR = "evaluator"
    APPARATUS = "apparatus"


class SubmissionMappingError(ValueError):
    """An evaluator-seam value cannot be mapped without ambiguous coercion."""

    def __init__(self, field: str, raw_value: object) -> None:
        self.field = field
        self.raw_type = type(raw_value).__name__
        super().__init__(
            f"{field}: expected a JSON boolean or normalized 'true'/'false'; "
            f"got {self.raw_type}"
        )


@dataclass(frozen=True, slots=True)
class SampleEvaluation:
    """The three scientific decisions and their evidence provenance."""

    answer_verdict: AnswerVerdict
    evidence_qualification: QualificationVerdict
    corpus_admission: AdmissionVerdict
    evidence_state: EvidenceState
    owner: OutcomeOwner
    reason: str | None = None

    def __post_init__(self) -> None:
        if self.corpus_admission is AdmissionVerdict.ADMIT and (
            self.answer_verdict is not AnswerVerdict.PASS
            or self.evidence_qualification is not QualificationVerdict.PASS
        ):
            raise ValueError("corpus admission requires answer and evidence passes")
        if (
            self.evidence_state is EvidenceState.TOOL_ERROR
            and self.owner is not OutcomeOwner.APPARATUS
        ):
            raise ValueError("tool_error evidence must be apparatus-owned")


def normalize_model_boolean(raw_value: object, *, field: str = "value") -> bool:
    """Accept only explicit boolean representations at the model/evaluator seam."""

    if isinstance(raw_value, bool):
        return raw_value
    if isinstance(raw_value, str):
        normalized = raw_value.strip().casefold()
        if normalized == "true":
            return True
        if normalized == "false":
            return False
    raise SubmissionMappingError(field, raw_value)


def malformed_submission_evaluation(error: SubmissionMappingError) -> SampleEvaluation:
    """Turn ambiguous seam data into a loud, non-scientific apparatus outcome."""

    return SampleEvaluation(
        answer_verdict=AnswerVerdict.MALFORMED,
        evidence_qualification=QualificationVerdict.NOT_EVALUATED,
        corpus_admission=AdmissionVerdict.NOT_EVALUATED,
        evidence_state=EvidenceState.NOT_QUERIED,
        owner=OutcomeOwner.APPARATUS,
        reason=str(error),
    )


__all__ = [
    "AdmissionVerdict",
    "AnswerVerdict",
    "EvidenceState",
    "OutcomeOwner",
    "QualificationVerdict",
    "SampleEvaluation",
    "SubmissionMappingError",
    "malformed_submission_evaluation",
    "normalize_model_boolean",
]
