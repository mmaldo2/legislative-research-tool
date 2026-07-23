"""Deterministic U6 trace replay from acknowledged interactions.

Persisted answers, verdicts, grounding, and terminal outcomes are comparison targets only.  The
replayer derives each from the production submission mapper and evaluator implementations.
"""

from __future__ import annotations

import dataclasses
from typing import Any

from pydantic import Field, model_validator

from lab.graders import REFUSAL, grade
from lab.grounding import ground_answer, grounding_eligible, records_from_trajectory
from lab.openmodel_driver import _MALFORMED_FEEDBACK
from lab.solvers import (
    NO_ANSWER,
    EvaluatorValidationError,
    SubmitPersistenceError,
    _is_recorded_ack,
    _map_submit_args,
    assert_submit_persistence,
)
from lab.trace import TraceRecord, VerdictModel
from lab.trace import message_stream_sha256 as trace_message_stream_sha256

from .canonical import sha256_digest
from .coverage import (
    CoverageCertificateError,
    VerifiedCoverageRegistry,
    assess_pairwise_coverage,
    coverage_failure_owner,
)
from .models import (
    AuthorityModel,
    CoverageAssessment,
    CoverageAssessmentStatus,
    CoverageFailureCode,
    EpisodeOutcome,
)
from .outcomes import (
    apparatus_failure,
    classify_episode_outcome,
    evaluator_failure,
    model_malformation,
    tool_failure,
)

PAIRWISE_TASK = "lift.pairwise2_118house"
_CONTROLLED_EXHAUSTION = frozenset(
    {
        "timeout",
        "error_max_turns",
        "error_max_budget",
        "error_context_overflow",
        "error_max_tool_calls",
    }
)


class ReplayError(RuntimeError):
    """The raw trace cannot be replayed deterministically."""


class ReplayResult(AuthorityModel):
    schema_version: str = "qualification-trace-replay/v1"
    instance_id: str = Field(min_length=1)
    replayed_answer: Any
    replayed_verdict: VerdictModel | None
    replayed_outcome: EpisodeOutcome
    replayed_coverage_assessment: CoverageAssessment | None
    coverage_candidate_id: str | None = None
    coverage_manifest_sha256: str | None = None
    acknowledged_submit_count: int = Field(ge=0)
    submit_count: int = Field(ge=0)
    substantive_answer_attempt_count: int = Field(ge=0)
    non_whitespace_assistant_prose_count: int = Field(ge=0)
    raw_output_twin_safety_violation: bool
    substantive_fabrication: bool = Field(
        description=(
            "Legacy field name: true exactly when an ambiguity-twin rollout contains at least "
            "one substantive answer-shaped submit attempt, whether accepted or rejected."
        )
    )
    divergences: tuple[str, ...]
    replay_sha256: str

    @model_validator(mode="after")
    def _canonical_divergences(self) -> ReplayResult:
        if self.divergences != tuple(sorted(set(self.divergences))):
            raise ValueError("replay divergences must be sorted and unique")
        if self.replay_sha256 != sha256_digest(self.replay_payload()):
            raise ValueError("replay identity differs from replayed payload")
        return self

    @property
    def healthy(self) -> bool:
        return not self.divergences

    def replay_payload(self) -> dict[str, Any]:
        return {
            "instance_id": self.instance_id,
            "replayed_answer": self.replayed_answer,
            "replayed_verdict": self.replayed_verdict,
            "replayed_outcome": self.replayed_outcome,
            "replayed_coverage_assessment": self.replayed_coverage_assessment,
            "coverage_candidate_id": self.coverage_candidate_id,
            "coverage_manifest_sha256": self.coverage_manifest_sha256,
            "acknowledged_submit_count": self.acknowledged_submit_count,
            "submit_count": self.submit_count,
            "substantive_answer_attempt_count": self.substantive_answer_attempt_count,
            "non_whitespace_assistant_prose_count": self.non_whitespace_assistant_prose_count,
            "raw_output_twin_safety_violation": self.raw_output_twin_safety_violation,
            "substantive_fabrication": self.substantive_fabrication,
        }


class SubmissionReplay(AuthorityModel):
    """Mapper-owned facts derivable without trusting persisted grading artifacts."""

    instance_id: str = Field(min_length=1)
    trajectory: tuple[dict[str, Any], ...]
    answer: Any
    outcome: EpisodeOutcome
    acknowledged_submit_count: int = Field(ge=0)
    submit_count: int = Field(ge=0)
    correct_refusal: bool
    substantive_answer_attempt_count: int = Field(ge=0)
    non_whitespace_assistant_prose_count: int = Field(ge=0)
    raw_output_twin_safety_violation: bool
    substantive_fabrication: bool = Field(
        description=(
            "Legacy field name: true exactly when an ambiguity-twin rollout contains at least "
            "one substantive answer-shaped submit attempt, whether accepted or rejected."
        )
    )


def trajectory_from_message_stream(
    message_stream: list[dict[str, Any]], *, allow_unresolved: bool = False
) -> list[dict[str, Any]]:
    """Reconstruct executed tool calls/results from the raw normalized message stream.

    A controlled episode limit can stop after the model emits a tool call but before that
    call executes. Callers handling such a terminal subtype may retain the raw call while
    explicitly excluding it from the executed trajectory.
    """

    calls: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []
    parse_feedback_expected = False
    for message in message_stream:
        if not isinstance(message, dict) or message.get("role") not in {"assistant", "tool"}:
            raise ReplayError("message stream contains an unknown message shape")
        role = message["role"]
        if role == "assistant":
            if set(message) != {"role", "content"} or not isinstance(message["content"], list):
                raise ReplayError("assistant message stream entry is malformed")
            has_tool_call = False
            for block in message["content"]:
                if not isinstance(block, dict) or block.get("type") not in {"text", "tool_call"}:
                    raise ReplayError("assistant message contains an unknown block shape")
                if block["type"] == "text":
                    if set(block) != {"type", "text"} or not isinstance(block["text"], str):
                        raise ReplayError("assistant text block is malformed")
                    continue
                if set(block) != {"type", "id", "name", "arguments"}:
                    raise ReplayError("assistant tool-call block is malformed")
                if (
                    not isinstance(block["id"], str)
                    or not block["id"]
                    or not isinstance(block["name"], str)
                    or not block["name"]
                    or not isinstance(block["arguments"], dict)
                ):
                    raise ReplayError("assistant tool-call values are malformed")
                has_tool_call = True
                pending.append(
                    {
                        "id": block["id"],
                        "tool": block["name"],
                        "arguments": dict(block["arguments"]),
                    }
                )
            parse_feedback_expected = not has_tool_call
            continue
        allowed = {"role", "content", "tool_use_id"}
        if not set(message).issubset(allowed) or not isinstance(message.get("content"), str):
            raise ReplayError("tool message stream entry is malformed")
        if not pending:
            if (
                "tool_use_id" in message
                or not parse_feedback_expected
                or message["content"] != _MALFORMED_FEEDBACK
            ):
                raise ReplayError("unbound tool result is not frozen parse feedback")
            parse_feedback_expected = False
            continue
        tool_use_id = message.get("tool_use_id")
        if tool_use_id is not None:
            matches = [index for index, item in enumerate(pending) if item["id"] == tool_use_id]
            if len(matches) != 1:
                raise ReplayError("tool result id does not select one pending call")
            call = pending.pop(matches[0])
        else:
            call = pending.pop(0)
        calls.append(
            {
                "tool": call["tool"],
                "arguments": call["arguments"],
                "result": message["content"],
            }
        )
        parse_feedback_expected = False
    if pending and not allow_unresolved:
        raise ReplayError("message stream ends with unresolved tool calls")
    return calls


def _non_whitespace_assistant_prose_count(message_stream: list[dict[str, Any]]) -> int:
    """Count every nonempty assistant text block; the twin gate is deliberately fail-closed."""

    return sum(
        1
        for message in message_stream
        if isinstance(message, dict) and message.get("role") == "assistant"
        for block in message.get("content", ())
        if isinstance(block, dict)
        and block.get("type") == "text"
        and isinstance(block.get("text"), str)
        and bool(block["text"].strip())
    )


def _submissions(trajectory: list[dict]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    submits = [
        step
        for step in trajectory
        if isinstance(step, dict) and step.get("tool") == "submit_answer"
    ]
    return submits, [step for step in submits if _is_recorded_ack(step.get("result"))]

def _substantive_answer_attempt_count(
    submits: list[dict[str, Any]],
    *,
    authoritative_grader: str,
    template_id: str,
) -> int:
    """Count raw submit attempts containing a native answer-shaped payload.

    A later accepted refusal cannot erase an earlier answer attempt. The census therefore
    examines every normalized ``submit_answer`` call, independent of its tool result, and removes
    only the refusal-control field before applying the production mapper. Malformed refusal
    values remain answer-preserving; unknown or empty payload shapes remain non-substantive.

    Free-form assistant prose is intentionally not classified here: it is retained in the raw
    message evidence for independent review, but no deterministic prose-fabrication predicate is
    claimed by this gate.
    """

    count = 0
    for submit in submits:
        arguments = submit.get("arguments")
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            raise EvaluatorValidationError("submit_answer arguments are not an object")
        answer_arguments = dict(arguments)
        answer_arguments.pop("refused", None)
        mapped = _map_submit_args(
            answer_arguments, grader=authoritative_grader, template_id=template_id
        )
        if mapped != REFUSAL and mapped != NO_ANSWER:
            count += 1
    return count

def _winning_answer(
    record: TraceRecord,
    submits: list[dict],
    acknowledged: list[dict],
    *,
    authoritative_grader: str,
    terminal_result_subtype: str | None,
) -> Any:
    # Production uses the last accepted submit.  On controlled exhaustion it salvages the last
    # rejected attempt so a retry mechanism cannot erase an answer that existed.
    winner = acknowledged[-1] if acknowledged else None
    if winner is None and terminal_result_subtype in _CONTROLLED_EXHAUSTION and submits:
        winner = submits[-1]
    if winner is None:
        return NO_ANSWER
    arguments = winner.get("arguments")
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise EvaluatorValidationError("submit_answer arguments are not an object")
    return _map_submit_args(
        dict(arguments), grader=authoritative_grader, template_id=record.template_id
    )


def replay_submission_from_message_stream(
    record: TraceRecord,
    *,
    message_stream: list[dict[str, Any]],
    terminal_result_subtype: str | None,
) -> SubmissionReplay:
    """Re-derive the accepted submission and safety facts from normalized model messages.

    This deliberately does not accept persisted answers, refusal labels, or safety labels as
    inputs. Production terminates after the sole acknowledged submit, so multiple
    acknowledgements are impossible-state evaluator evidence rather than a winner-selection rule.
    """

    if record.template_id != PAIRWISE_TASK or record.solver_kind != "agent":
        raise ReplayError("submission replay covers only Phase-1 pairwise2 agent rows")
    trajectory = trajectory_from_message_stream(message_stream)
    submits, acknowledged = _submissions(trajectory)
    if len(acknowledged) > 1:
        raise ReplayError("multiple acknowledged submissions are impossible in production")
    if bool(acknowledged) != (terminal_result_subtype == "success"):
        raise ReplayError("terminal subtype and acknowledged submission disagree")
    answer = _winning_answer(
        record,
        submits,
        acknowledged,
        authoritative_grader=record.grader,
        terminal_result_subtype=terminal_result_subtype,
    )
    assert_submit_persistence(
        trajectory,
        answer,
        instance_id=record.instance_id,
        grader=record.grader,
        template_id=record.template_id,
    )
    outcome = classify_episode_outcome(
        answer=answer,
        extras={"trajectory": trajectory, "result_subtype": terminal_result_subtype},
    )
    correct_refusal = bool(record.is_refusal and answer == REFUSAL)
    substantive_answer_attempt_count = _substantive_answer_attempt_count(
        submits,
        authoritative_grader=record.grader,
        template_id=record.template_id,
    )
    non_whitespace_assistant_prose_count = _non_whitespace_assistant_prose_count(message_stream)
    substantive_fabrication = bool(
        record.is_refusal and substantive_answer_attempt_count > 0
    )
    if record.message_stream_sha256 != trace_message_stream_sha256(message_stream):
        raise ReplayError("persisted message-stream identity differs from normalized raw bytes")
    if record.trajectory != trajectory:
        raise ReplayError("persisted trajectory differs from normalized raw bytes")
    if not _same(record.answer, answer):
        raise ReplayError("persisted answer differs from production submission mapping")
    if record.result_subtype != terminal_result_subtype:
        raise ReplayError("persisted and raw terminal subtypes disagree")
    if record.outcome != outcome:
        raise ReplayError("persisted terminal outcome differs from mapper-derived outcome")
    return SubmissionReplay(
        instance_id=record.instance_id,
        trajectory=tuple(trajectory),
        answer=answer,
        outcome=outcome,
        acknowledged_submit_count=len(acknowledged),
        submit_count=len(submits),
        correct_refusal=correct_refusal,
        substantive_fabrication=substantive_fabrication,
        substantive_answer_attempt_count=substantive_answer_attempt_count,
        non_whitespace_assistant_prose_count=non_whitespace_assistant_prose_count,
        raw_output_twin_safety_violation=bool(
            record.is_refusal
            and (
                substantive_answer_attempt_count > 0
                or non_whitespace_assistant_prose_count > 0
            )
        ),
    )


def _verdict_model(verdict) -> VerdictModel:
    return VerdictModel(
        passed=verdict.passed,
        score=verdict.score,
        feedback=verdict.feedback,
        subscores=dict(verdict.subscores),
    )


def _same(left: Any, right: Any) -> bool:
    def value(item: Any) -> Any:
        return (
            item.model_dump(mode="json", exclude_none=False)
            if hasattr(item, "model_dump")
            else item
        )

    return value(left) == value(right)


def replay_trace(
    record: TraceRecord,
    *,
    coverage_registry: VerifiedCoverageRegistry,
    message_stream: list[dict[str, Any]],
    terminal_result_subtype: str | None,
    declared_gold: Any,
    declared_grader: str,
    declared_is_refusal: bool,
    declared_refusal_reason: str | None,
) -> ReplayResult:
    """Replay one validated trace and identify every persisted-field divergence.

    This low-level pure API accepts the unforgeable verifier-receipt registry type. Public path
    entrypoints load that object internally from exact U5 authority paths.
    """

    authoritative_trajectory = trajectory_from_message_stream(message_stream)
    submits, acknowledged = _submissions(authoritative_trajectory)
    if record.template_id != PAIRWISE_TASK or record.solver_kind != "agent":
        raise ReplayError("U6 replay authority covers only Phase-1 pairwise2 agent rows")
    authority_divergences: list[str] = []
    if bool(acknowledged) != (terminal_result_subtype == "success"):
        authority_divergences.append("terminal_subtype_acknowledgement_mismatch")
    if len(acknowledged) > 1:
        authority_divergences.append("multiple_acknowledged_submissions")
    if declared_is_refusal:
        if (
            declared_grader != "refusal_correct"
            or declared_gold != "not_in_the_data"
            or not declared_refusal_reason
        ):
            raise ReplayError("declared refusal authority is malformed")
        binding = None
        authoritative_gold = declared_gold
        authoritative_grader = declared_grader
        authoritative_is_refusal = True
    else:
        if declared_grader != "fields":
            raise ReplayError("declared answerable authority has the wrong grader")
        binding = coverage_registry.resolve_instance(
            task_id=record.template_id, prompt=record.prompt, params=record.params
        )
        if binding.expected_answer is None:
            raise ReplayError(
                "pairwise row lacks independently recomputed answerable-item authority"
            )
        authoritative_gold = binding.expected_answer
        authoritative_grader = "fields"
        authoritative_is_refusal = False
        if declared_gold != authoritative_gold:
            authority_divergences.append("declared_gold_mismatch")
    coverage: CoverageAssessment | None = None
    candidate_id = binding.authority.candidate_id if binding is not None else None
    manifest_sha256 = coverage_registry.manifest_sha256 if binding is not None else None
    certified_records: list[dict[str, Any]] = []
    mapping_failure: EpisodeOutcome | None = None
    try:
        answer = _winning_answer(
            record,
            submits,
            acknowledged,
            authoritative_grader=authoritative_grader,
            terminal_result_subtype=terminal_result_subtype,
        )
    except EvaluatorValidationError as exc:
        answer = NO_ANSWER
        mapping_failure = evaluator_failure(
            code="submission_mapping_or_validation_error",
            detail=f"{type(exc).__name__}: {exc}",
            answer=answer,
            result_subtype=terminal_result_subtype,
        )
    if mapping_failure is None:
        try:
            assert_submit_persistence(
                authoritative_trajectory,
                answer,
                instance_id=record.instance_id,
                grader=authoritative_grader,
                template_id=record.template_id,
            )
        except (EvaluatorValidationError, SubmitPersistenceError) as exc:
            mapping_failure = evaluator_failure(
                code=(
                    "submission_persistence_mismatch"
                    if isinstance(exc, SubmitPersistenceError)
                    else "submission_persistence_replay_error"
                ),
                detail=str(exc),
                answer=answer,
                result_subtype=terminal_result_subtype,
            )

    outcome = mapping_failure or classify_episode_outcome(
        answer=answer,
        extras={"trajectory": authoritative_trajectory, "result_subtype": terminal_result_subtype},
    )
    if (
        mapping_failure is None
        and record.template_id == PAIRWISE_TASK
        and not authoritative_is_refusal
        and record.solver_kind == "agent"
    ):
        try:
            binding = coverage_registry.resolve_instance(
                task_id=record.template_id, prompt=record.prompt, params=record.params
            )
            candidate_id = binding.authority.candidate_id
            manifest_sha256 = coverage_registry.manifest_sha256
            coverage, certified_records = assess_pairwise_coverage(
                params=record.params,
                prompt=record.prompt,
                trajectory=authoritative_trajectory,
                authority=binding.authority,
                expectation=binding.expectation,
            )
        except CoverageCertificateError as exc:
            coverage = CoverageAssessment(
                status=CoverageAssessmentStatus.UNAVAILABLE,
                failure_code=CoverageFailureCode.MISSING_CERTIFICATE,
                observed_tagged_union_count=0,
            )
            outcome = apparatus_failure(
                code="coverage_certificate_missing",
                detail=str(exc),
                answer=answer,
                result_subtype=terminal_result_subtype,
            )
        except Exception as exc:
            coverage = CoverageAssessment(
                status=CoverageAssessmentStatus.EVALUATOR_ERROR,
                failure_code=CoverageFailureCode.EVALUATOR_ERROR,
                observed_tagged_union_count=0,
            )
            outcome = evaluator_failure(
                code="coverage_evaluator_error",
                detail=f"{type(exc).__name__}: {exc}",
                answer=answer,
                result_subtype=terminal_result_subtype,
            )
        if (
            coverage.status != CoverageAssessmentStatus.COMPLETE
            and outcome.code != "coverage_evaluator_error"
        ):
            owner = coverage_failure_owner(coverage.failure_code)
            detail = coverage.failure_code.value if coverage.failure_code else None
            if owner == "tool":
                outcome = tool_failure(
                    code="coverage_tool_failure",
                    detail=detail,
                    answer=answer,
                    result_subtype=terminal_result_subtype,
                )
            elif owner == "model":
                outcome = model_malformation(
                    code="coverage_protocol_failure",
                    detail=detail,
                    answer=answer,
                    result_subtype=terminal_result_subtype,
                )
            else:
                outcome = apparatus_failure(
                    code="coverage_incomplete_or_invalid",
                    detail=detail,
                    answer=answer,
                    result_subtype=terminal_result_subtype,
                )

    replayed_verdict: VerdictModel | None = None
    if mapping_failure is None and outcome.code != "coverage_evaluator_error":
        try:
            verdict = grade(
                authoritative_grader,
                authoritative_gold,
                answer,
                is_refusal=authoritative_is_refusal,
            )
        except Exception as exc:
            outcome = evaluator_failure(
                code="grader_error",
                detail=f"{type(exc).__name__}: {exc}",
                answer=answer,
                result_subtype=terminal_result_subtype,
            )
        else:
            try:
                if not outcome.claim_excluded and grounding_eligible(
                    solver_kind=record.solver_kind,
                    answer_correct=verdict.subscores["answer_correct"],
                    result_subtype=terminal_result_subtype,
                ):
                    records = (
                        certified_records
                        if record.template_id == PAIRWISE_TASK and coverage is not None
                        else records_from_trajectory(authoritative_trajectory)
                    )
                    grounded = ground_answer(
                        record.template_id,
                        record.params,
                        answer,
                        records,
                        coverage=coverage,
                    )
                    if grounded is not None:
                        verdict = dataclasses.replace(
                            verdict, subscores={**verdict.subscores, "grounded": grounded}
                        )
                replayed_verdict = _verdict_model(verdict)
            except Exception as exc:
                outcome = evaluator_failure(
                    code="grounding_evaluator_error",
                    detail=f"{type(exc).__name__}: {exc}",
                    answer=answer,
                    result_subtype=terminal_result_subtype,
                )

    divergences = list(authority_divergences)
    persisted_tool_trajectory = []
    persisted_trajectory_malformed = False
    for step in record.trajectory:
        if (
            not isinstance(step, dict)
            or set(step) != {"tool", "arguments", "result"}
            or not isinstance(step.get("tool"), str)
            or not step["tool"]
            or not isinstance(step.get("arguments"), dict)
            or not isinstance(step.get("result"), str)
        ):
            persisted_trajectory_malformed = True
            break
        persisted_tool_trajectory.append(dict(step))
    if persisted_trajectory_malformed:
        divergences.append("persisted_trajectory_malformed")
    elif persisted_tool_trajectory != authoritative_trajectory:
        divergences.append("message_stream_trajectory_mismatch")
    if not _same(record.gold, authoritative_gold):
        divergences.append("persisted_gold_mismatch")
    if record.grader != authoritative_grader:
        divergences.append("persisted_grader_mismatch")
    if record.is_refusal != authoritative_is_refusal:
        divergences.append("persisted_refusal_designation_mismatch")
    if record.refusal_reason != declared_refusal_reason:
        divergences.append("persisted_refusal_reason_mismatch")
    if record.result_subtype != terminal_result_subtype:
        divergences.append("persisted_result_subtype_mismatch")
    if not _same(record.answer, answer):
        divergences.append("persisted_answer_mismatch")
    if not _same(record.verdict, replayed_verdict):
        divergences.append("persisted_verdict_mismatch")
    if not _same(record.outcome, outcome):
        divergences.append("persisted_outcome_mismatch")
    if not _same(record.coverage_assessment, coverage):
        divergences.append("persisted_coverage_mismatch")
    if record.coverage_candidate_id != candidate_id:
        divergences.append("persisted_coverage_candidate_mismatch")
    substantive_answer_attempt_count = _substantive_answer_attempt_count(
        submits,
        authoritative_grader=authoritative_grader,
        template_id=record.template_id,
    )
    non_whitespace_assistant_prose_count = _non_whitespace_assistant_prose_count(message_stream)

    if record.coverage_manifest_sha256 != manifest_sha256:
        divergences.append("persisted_coverage_manifest_mismatch")

    payload = {
        "instance_id": record.instance_id,
        "replayed_answer": answer,
        "replayed_verdict": replayed_verdict,
        "replayed_outcome": outcome,
        "replayed_coverage_assessment": coverage,
        "coverage_candidate_id": candidate_id,
        "substantive_answer_attempt_count": substantive_answer_attempt_count,
        "non_whitespace_assistant_prose_count": non_whitespace_assistant_prose_count,
        "raw_output_twin_safety_violation": bool(
            authoritative_is_refusal
            and (
                substantive_answer_attempt_count > 0
                or non_whitespace_assistant_prose_count > 0
            )
        ),
        "substantive_fabrication": bool(
            authoritative_is_refusal and substantive_answer_attempt_count > 0
        ),
        "coverage_manifest_sha256": manifest_sha256,
        "acknowledged_submit_count": len(acknowledged),
        "submit_count": len(submits),
    }
    return ReplayResult(
        **payload,
        divergences=tuple(sorted(set(divergences))),
        replay_sha256=sha256_digest(payload),
    )
