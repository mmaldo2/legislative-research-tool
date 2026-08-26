"""One strict terminal outcome taxonomy shared by writers and consumers."""

from __future__ import annotations

import json
from typing import Any

from lab.graders import REFUSAL

from .models import AnswerDisposition, EpisodeOutcome, OutcomeKind

_CONTROLLED_EXHAUSTION = frozenset(
    {
        "timeout",
        "error_max_turns",
        "error_max_budget",
        "error_context_overflow",
        "error_max_tool_calls",
    }
)
_MODEL_MALFORMATION = frozenset({"error_malformed_exhaustion", "error_no_submit"})
_APPARATUS = frozenset({"sandbox_infra", "agent_infra", "model_drift", "agent_error_unclassified"})
_KNOWN_SUCCESS = frozenset({None, "success"})


def _disposition(answer: Any) -> AnswerDisposition:
    from lab.solvers import NO_ANSWER

    if answer == NO_ANSWER:
        return AnswerDisposition.NO_ANSWER
    if answer == REFUSAL:
        return AnswerDisposition.REFUSED
    return AnswerDisposition.ANSWERED


def _critical_tool_error(trajectory: Any) -> bool:
    for step in trajectory or []:
        if not isinstance(step, dict) or step.get("tool") in {None, "submit_answer", "run_python"}:
            continue
        if step.get("error_kind"):
            return True
        raw = step.get("result")
        if not isinstance(raw, str):
            continue
        try:
            payload = json.loads(raw)
        except (ValueError, TypeError):
            continue
        if isinstance(payload, dict) and "error" in payload:
            message = str(payload["error"]).lower()
            if "not found" in message or "not in the data" in message:
                continue
            return True
    return False


def classify_episode_outcome(*, answer: Any, extras: dict[str, Any] | None) -> EpisodeOutcome:
    extras = dict(extras or {})
    subtype = extras.get("result_subtype")
    disposition = _disposition(answer)
    if any(
        isinstance(step, dict) and step.get("tool") == "__mechanism_error__"
        for step in extras.get("trajectory") or []
    ):
        return EpisodeOutcome(
            kind=OutcomeKind.EVALUATOR_VALIDATOR_FAILURE,
            code="mechanism_validator_error",
            answer_disposition=disposition,
            claim_excluded=True,
            result_subtype=subtype,
        )
    if _critical_tool_error(extras.get("trajectory")):
        return EpisodeOutcome(
            kind=OutcomeKind.TOOL_FAILURE,
            code="critical_tool_error",
            answer_disposition=disposition,
            claim_excluded=True,
            result_subtype=subtype,
        )
    if subtype in _APPARATUS:
        return EpisodeOutcome(
            kind=OutcomeKind.APPARATUS_FAILURE,
            code=subtype,
            answer_disposition=disposition,
            claim_excluded=True,
            result_subtype=subtype,
        )
    if subtype in _CONTROLLED_EXHAUSTION:
        return EpisodeOutcome(
            kind=OutcomeKind.CONTROLLED_EXHAUSTION,
            code=subtype,
            answer_disposition=disposition,
            claim_excluded=False,
            result_subtype=subtype,
        )
    if subtype in _MODEL_MALFORMATION:
        if disposition != AnswerDisposition.NO_ANSWER:
            return EpisodeOutcome(
                kind=OutcomeKind.APPARATUS_FAILURE,
                code="contradictory_malformation_with_answer",
                answer_disposition=disposition,
                claim_excluded=True,
                result_subtype=subtype,
            )
        return EpisodeOutcome(
            kind=OutcomeKind.MODEL_MALFORMATION,
            code=subtype,
            answer_disposition=disposition,
            claim_excluded=False,
            result_subtype=subtype,
        )
    if subtype not in _KNOWN_SUCCESS:
        return EpisodeOutcome(
            kind=OutcomeKind.APPARATUS_FAILURE,
            code="unknown_result_subtype",
            answer_disposition=disposition,
            claim_excluded=True,
            result_subtype=str(subtype),
        )
    if disposition == AnswerDisposition.NO_ANSWER:
        return EpisodeOutcome(
            kind=OutcomeKind.APPARATUS_FAILURE
            if subtype == "success"
            else OutcomeKind.MODEL_MALFORMATION,
            code="contradictory_success_without_answer"
            if subtype == "success"
            else "model_no_answer",
            answer_disposition=disposition,
            claim_excluded=subtype == "success",
            result_subtype=subtype,
        )
    if disposition == AnswerDisposition.REFUSED:
        return EpisodeOutcome(
            kind=OutcomeKind.MODEL_REFUSAL,
            code="model_refusal",
            answer_disposition=disposition,
            claim_excluded=False,
            result_subtype=subtype,
        )
    return EpisodeOutcome(
        kind=OutcomeKind.SUCCESS,
        code="completed",
        answer_disposition=disposition,
        claim_excluded=False,
        result_subtype=subtype,
    )


def evaluator_failure(
    *, code: str, detail: str, answer: Any, result_subtype: str | None = None
) -> EpisodeOutcome:
    return EpisodeOutcome(
        kind=OutcomeKind.EVALUATOR_VALIDATOR_FAILURE,
        code=code,
        answer_disposition=_disposition(answer),
        claim_excluded=True,
        result_subtype=result_subtype,
        detail=detail,
    )


def apparatus_failure(
    *, code: str, detail: str | None, answer: Any, result_subtype: str | None = None
) -> EpisodeOutcome:
    return EpisodeOutcome(
        kind=OutcomeKind.APPARATUS_FAILURE,
        code=code,
        answer_disposition=_disposition(answer),
        claim_excluded=True,
        result_subtype=result_subtype,
        detail=detail,
    )


def tool_failure(
    *, code: str, detail: str | None, answer: Any, result_subtype: str | None = None
) -> EpisodeOutcome:
    return EpisodeOutcome(
        kind=OutcomeKind.TOOL_FAILURE,
        code=code,
        answer_disposition=_disposition(answer),
        claim_excluded=True,
        result_subtype=result_subtype,
        detail=detail,
    )


def model_malformation(
    *, code: str, detail: str | None, answer: Any, result_subtype: str | None = None
) -> EpisodeOutcome:
    return EpisodeOutcome(
        kind=OutcomeKind.MODEL_MALFORMATION,
        code=code,
        answer_disposition=_disposition(answer),
        claim_excluded=False,
        result_subtype=result_subtype,
        detail=detail,
    )


def legacy_outcome_for_row(row: dict[str, Any]) -> EpisodeOutcome:
    """Historical v2 rows are readable but their missing/free-form authority is ambiguous."""
    return EpisodeOutcome(
        kind=OutcomeKind.APPARATUS_FAILURE,
        code="legacy_outcome_ambiguous",
        answer_disposition=_disposition(row.get("answer")),
        claim_excluded=True,
        result_subtype=row.get("result_subtype"),
        detail="diagnostic-only compatibility; cannot confer U5 qualification",
    )


def is_apparatus_outcome(outcome: EpisodeOutcome) -> bool:
    return outcome.kind in {
        OutcomeKind.EVALUATOR_VALIDATOR_FAILURE,
        OutcomeKind.APPARATUS_FAILURE,
        OutcomeKind.TOOL_FAILURE,
    }


def typed_outcome_for_row(row: dict[str, Any]) -> EpisodeOutcome | None:
    payload = row.get("outcome")
    # Strict models accept enum wire values through JSON validation, matching json.loads JSONL
    # consumers; model_validate(dict) would incorrectly require live Enum instances.
    return EpisodeOutcome.model_validate_json(json.dumps(payload)) if payload is not None else None


def coverage_assessment_for_row(row: dict[str, Any]):
    from .models import CoverageAssessment

    payload = row.get("coverage_assessment")
    return (
        CoverageAssessment.model_validate_json(json.dumps(payload)) if payload is not None else None
    )


def typed_row_claim_excluded(row: dict[str, Any]) -> bool | None:
    outcome = typed_outcome_for_row(row)
    return outcome.claim_excluded if outcome is not None else None


def typed_row_completed(row: dict[str, Any]) -> bool | None:
    outcome = typed_outcome_for_row(row)
    if outcome is None:
        return None
    return not outcome.claim_excluded and outcome.kind in {
        OutcomeKind.SUCCESS,
        OutcomeKind.MODEL_REFUSAL,
    }
