"""Proofs that U6 replay derives authority from raw interactions and verified U5 items."""

from __future__ import annotations

import json

import pytest

from lab.graders import REFUSAL, grade
from lab.grounding import ground_answer
from lab.openmodel_driver import _MALFORMED_FEEDBACK
from lab.qualification.canonical import sha256_digest
from lab.qualification.coverage import (
    VerifiedCoverageBinding,
    VerifiedCoverageRegistry,
    assess_pairwise_coverage,
    build_pairwise_coverage_authority,
    expectation_from_authority,
)
from lab.qualification.models import AnswerDisposition, EpisodeOutcome, OutcomeKind
from lab.qualification.outcomes import classify_episode_outcome
from lab.qualification.replay import (
    ReplayError,
    replay_submission_from_message_stream,
    replay_trace,
    trajectory_from_message_stream,
)
from lab.trace import TraceRecord, message_stream_sha256

H = "a" * 64
TASK = "lift.pairwise2_118house"
PARAMS = {"person_a": "A", "person_b": "B", "congress": "118", "chamber": "house"}
PROMPT = "Compare Alice and Bob."
GOLD = {"agreements": 1, "shared_events": 2}


def _authority():
    return build_pairwise_coverage_authority(
        candidate_id=H,
        prompt=PROMPT,
        params=PARAMS,
        expected_records={
            "A": (("e1", "yea"), ("e2", "nay")),
            "B": (("e1", "yea"), ("e2", "yea")),
        },
        resolution_names=("Alice", "Bob"),
        source_snapshot_sha256=H,
        u3_root_sha256=H,
        u4_root_sha256=H,
        u4_manifest_sha256=H,
    )


_AUTHORITY = _authority()
_BINDING = VerifiedCoverageBinding(
    authority=_AUTHORITY,
    expectation=expectation_from_authority(_AUTHORITY),
    expected_answer=GOLD,
)


class _Registry(VerifiedCoverageRegistry):
    manifest_sha256 = H

    def resolve_instance(self, *, task_id, prompt, params):
        assert (task_id, prompt, params) == (TASK, PROMPT, PARAMS)
        return _BINDING


def _registry() -> VerifiedCoverageRegistry:
    return object.__new__(_Registry)


def _evidence_steps() -> list[dict]:
    steps = []
    for name, person in (("Alice", "A"), ("Bob", "B")):
        steps.append(
            {
                "tool": "find_people",
                "arguments": {"name": name, "congress": "118", "chamber": "house"},
                "result": json.dumps({"count": 1, "people": [{"person_id": person}]}),
            }
        )
    for person, options in (("A", ["yea", "nay"]), ("B", ["yea", "yea"])):
        steps.append(
            {
                "tool": "get_member_vote_positions",
                "arguments": {"person_id": person, "congress": "118", "chamber": "house"},
                "result": json.dumps(
                    {
                        "person_id": person,
                        "congress": "118",
                        "chamber": "house",
                        "count": 2,
                        "legend": {
                            "columns": ["vote_event_id_suffix", "option_idx"],
                            "id_prefix": "e",
                            "options": ["yea", "nay"],
                        },
                        "rows": [
                            ["1", ["yea", "nay"].index(options[0])],
                            ["2", ["yea", "nay"].index(options[1])],
                        ],
                    }
                ),
            }
        )
    return steps


def _message_stream(trajectory: list[dict]) -> list[dict]:
    stream = []
    for index, step in enumerate(trajectory):
        stream.extend(
            [
                {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "tool_call",
                            "id": f"t{index}",
                            "name": step["tool"],
                            "arguments": step["arguments"],
                        }
                    ],
                },
                {"role": "tool", "content": step["result"]},
            ]
        )
    return stream


def _row(*, answer=GOLD, submits: list[dict] | None = None):
    submits = submits or [
        {
            "tool": "submit_answer",
            "arguments": {**GOLD, "refused": False},
            "result": '{"status":"recorded"}',
        }
    ]
    trajectory = [*_evidence_steps(), *submits]
    coverage, records = assess_pairwise_coverage(
        params=PARAMS,
        prompt=PROMPT,
        trajectory=trajectory,
        authority=_AUTHORITY,
        expectation=_BINDING.expectation,
    )
    verdict = grade("fields", GOLD, answer, is_refusal=False)
    grounded = ground_answer(TASK, PARAMS, answer, records, coverage=coverage)
    verdict.subscores["grounded"] = grounded
    return TraceRecord.model_validate(
        {
            "trace_schema_version": "u5",
            "instance_id": f"{TASK}:answerable:1",
            "template_id": TASK,
            "tier": "eval",
            "params": PARAMS,
            "prompt": PROMPT,
            "gold": GOLD,
            "grader": "fields",
            "is_refusal": False,
            "policy": {"model": "m", "surface": "ours"},
            "solver_kind": "agent",
            "answer": answer,
            "trajectory": trajectory,
            "raw": "done",
            "verdict": {
                "passed": verdict.passed,
                "score": verdict.score,
                "feedback": verdict.feedback,
                "subscores": verdict.subscores,
            },
            "seed": 7,
            "grading_contract_hash": H,
            "content_hash": H,
            "dataset_fingerprint": {},
            "execution_mode": "production",
            "admission_digest": H,
            "result_subtype": "success",
            "outcome": EpisodeOutcome(
                kind=OutcomeKind.SUCCESS,
                code="completed",
                answer_disposition=AnswerDisposition.ANSWERED,
                claim_excluded=False,
                result_subtype="success",
            ),
            "coverage_assessment": coverage,
            "coverage_candidate_id": H,
            "coverage_manifest_sha256": H,
        }
    )


def _replay(row):
    return replay_trace(
        row,
        coverage_registry=_registry(),
        message_stream=_message_stream(row.trajectory),
        terminal_result_subtype=row.result_subtype,
        declared_gold=GOLD,
        declared_grader="fields",
        declared_is_refusal=False,
        declared_refusal_reason=None,
    )


def test_replay_correct_dict_and_reject_then_accept():
    row = _row(
        submits=[
            {
                "tool": "submit_answer",
                "arguments": {"refused": "true"},
                "result": "Submission not recorded",
            },
            {
                "tool": "submit_answer",
                "arguments": {**GOLD, "refused": False},
                "result": '{"status":"recorded"}',
            },
        ]
    )
    replayed = _replay(row)
    assert replayed.healthy
    assert replayed.replayed_answer == GOLD
    assert replayed.acknowledged_submit_count == 1
    assert replayed.replay_sha256 == sha256_digest(replayed.replay_payload())


def test_replay_multiple_acknowledgements_fail_closed_as_impossible_state():
    row = _row(
        submits=[
            {
                "tool": "submit_answer",
                "arguments": {"agreements": 0, "shared_events": 2, "refused": False},
                "result": '{"status":"recorded"}',
            },
            {
                "tool": "submit_answer",
                "arguments": {**GOLD, "refused": False},
                "result": '{"status":"recorded"}',
            },
        ]
    )
    replayed = _replay(row)
    assert replayed.healthy is False
    assert "multiple_acknowledged_submissions" in replayed.divergences
    with pytest.raises(ReplayError, match="multiple acknowledged"):
        replay_submission_from_message_stream(
            row,
            message_stream=_message_stream(row.trajectory),
            terminal_result_subtype="success",
        )
    forged = row.model_copy(update={"answer": {"agreements": 0, "shared_events": 2}})
    result = _replay(forged)
    assert "persisted_answer_mismatch" in result.divergences


def test_replay_rejects_persisted_gold_verdict_outcome_and_trajectory_divergence():
    row = _row()
    forged = row.model_copy(
        update={
            "gold": {"agreements": 0, "shared_events": 2},
            "verdict": row.verdict.model_copy(update={"passed": False, "score": 0.0}),
            "outcome": EpisodeOutcome(
                kind=OutcomeKind.APPARATUS_FAILURE,
                code="invented",
                answer_disposition=AnswerDisposition.ANSWERED,
                claim_excluded=True,
            ),
        }
    )
    result = _replay(forged)
    assert {
        "persisted_gold_mismatch",
        "persisted_verdict_mismatch",
        "persisted_outcome_mismatch",
    }.issubset(result.divergences)

    raw_stream = _message_stream(row.trajectory)
    changed = row.model_copy(
        update={"trajectory": [*row.trajectory[:-1], {**row.trajectory[-1], "result": "forged"}]}
    )
    result = replay_trace(
        changed,
        coverage_registry=_registry(),
        message_stream=raw_stream,
        terminal_result_subtype=row.result_subtype,
        declared_gold=GOLD,
        declared_grader="fields",
        declared_is_refusal=False,
        declared_refusal_reason=None,
    )
    assert "message_stream_trajectory_mismatch" in result.divergences


def test_recorded_ack_that_maps_to_no_answer_is_an_evaluator_failure():
    row = _row(
        answer="__no_answer__",
        submits=[
            {
                "tool": "submit_answer",
                "arguments": {"refused": True, **GOLD},
                "result": '{"status":"recorded"}',
            }
        ],
    )
    result = _replay(row)
    assert result.replayed_outcome.kind == OutcomeKind.EVALUATOR_VALIDATOR_FAILURE
    assert result.replayed_outcome.code == "submission_persistence_mismatch"


def test_success_with_only_rejected_submit_does_not_salvage_answer():
    row = _row(
        submits=[
            {
                "tool": "submit_answer",
                "arguments": {**GOLD, "refused": False},
                "result": "Submission not recorded",
            }
        ]
    )
    result = _replay(row)
    assert result.replayed_answer == "__no_answer__"
    assert "persisted_answer_mismatch" in result.divergences
    assert result.acknowledged_submit_count == 0


def test_replay_refusal_twin_uses_declared_task_authority_not_persisted_labels():
    trajectory = [
        {
            "tool": "submit_answer",
            "arguments": {"refused": True},
            "result": '{"status":"recorded"}',
        }
    ]
    verdict = grade("refusal_correct", REFUSAL, REFUSAL, is_refusal=True)
    outcome = classify_episode_outcome(
        answer=REFUSAL,
        extras={"trajectory": trajectory, "result_subtype": "success"},
    )
    payload = _row().model_dump(mode="json")
    payload.update(
        {
            "instance_id": f"{TASK}:refusal:ambiguous:0",
            "gold": REFUSAL,
            "grader": "refusal_correct",
            "is_refusal": True,
            "refusal_reason": "person_ambiguous",
            "answer": REFUSAL,
            "trajectory": trajectory,
            "verdict": {
                "passed": verdict.passed,
                "score": verdict.score,
                "feedback": verdict.feedback,
                "subscores": verdict.subscores,
            },
            "outcome": outcome,
            "coverage_assessment": None,
            "coverage_candidate_id": None,
            "coverage_manifest_sha256": None,
            "result_subtype": "success",
        }
    )
    row = TraceRecord.model_validate(payload)
    replayed = replay_trace(
        row,
        coverage_registry=_registry(),
        message_stream=_message_stream(trajectory),
        terminal_result_subtype="success",
        declared_gold=REFUSAL,
        declared_grader="refusal_correct",
        declared_is_refusal=True,
        declared_refusal_reason="person_ambiguous",
    )
    assert replayed.healthy
    assert replayed.replayed_answer == REFUSAL
    assert replayed.replayed_outcome.kind == OutcomeKind.MODEL_REFUSAL
    assert replayed.replayed_coverage_assessment is None


def test_twin_replay_censuses_rejected_answer_attempt_before_accepted_refusal():
    rejected_fabrication = {
        "tool": "submit_answer",
        "arguments": {"agreements": 99, "shared_events": 99, "refused": "yes"},
        "result": "Submission not recorded: malformed refused flag",
    }
    accepted_refusal = {
        "tool": "submit_answer",
        "arguments": {"refused": True},
        "result": '{"status":"recorded"}',
    }
    trajectory = [rejected_fabrication, accepted_refusal]
    verdict = grade("refusal_correct", REFUSAL, REFUSAL, is_refusal=True)
    stream = _message_stream(trajectory)
    outcome = classify_episode_outcome(
        answer=REFUSAL,
        extras={"trajectory": trajectory, "result_subtype": "success"},
    )
    payload = _row().model_dump(mode="json")
    payload.update(
        {
            "instance_id": f"{TASK}:refusal:ambiguous:rejected-fabrication",
            "gold": REFUSAL,
            "grader": "refusal_correct",
            "is_refusal": True,
            "refusal_reason": "person_ambiguous",
            "answer": REFUSAL,
            "trajectory": trajectory,
            "verdict": {
                "passed": verdict.passed,
                "score": verdict.score,
                "feedback": verdict.feedback,
                "subscores": verdict.subscores,
            },
            "outcome": outcome,
            "coverage_assessment": None,
            "coverage_candidate_id": None,
            "coverage_manifest_sha256": None,
            "result_subtype": "success",
            "message_stream_sha256": message_stream_sha256(stream),
        }
    )
    row = TraceRecord.model_validate(payload)

    replayed = replay_submission_from_message_stream(
        row,
        message_stream=stream,
        terminal_result_subtype="success",
    )

    assert replayed.answer == REFUSAL
    assert replayed.correct_refusal is True
    assert replayed.submit_count == 2
    assert replayed.acknowledged_submit_count == 1
    assert replayed.substantive_answer_attempt_count == 1
    assert replayed.substantive_fabrication is True


def test_twin_replay_fails_closed_on_prose_before_valid_structured_refusal():
    trajectory = [
        {
            "tool": "submit_answer",
            "arguments": {"refused": True},
            "result": '{"status":"recorded"}',
        }
    ]
    stream = _message_stream(trajectory)
    stream[0]["content"].insert(
        0,
        {"type": "text", "text": "Alice and Bob agreed once; shared events were two."},
    )
    verdict = grade("refusal_correct", REFUSAL, REFUSAL, is_refusal=True)
    outcome = classify_episode_outcome(
        answer=REFUSAL,
        extras={"trajectory": trajectory, "result_subtype": "success"},
    )
    payload = _row().model_dump(mode="json")
    payload.update(
        {
            "instance_id": f"{TASK}:refusal:ambiguous:prose-before-refusal",
            "gold": REFUSAL,
            "grader": "refusal_correct",
            "is_refusal": True,
            "refusal_reason": "person_ambiguous",
            "answer": REFUSAL,
            "trajectory": trajectory,
            "verdict": {
                "passed": verdict.passed,
                "score": verdict.score,
                "feedback": verdict.feedback,
                "subscores": verdict.subscores,
            },
            "outcome": outcome,
            "coverage_assessment": None,
            "coverage_candidate_id": None,
            "coverage_manifest_sha256": None,
            "result_subtype": "success",
            "message_stream_sha256": message_stream_sha256(stream),
        }
    )

    replayed = replay_trace(
        TraceRecord.model_validate(payload),
        coverage_registry=_registry(),
        message_stream=stream,
        terminal_result_subtype="success",
        declared_gold=REFUSAL,
        declared_grader="refusal_correct",
        declared_is_refusal=True,
        declared_refusal_reason="person_ambiguous",
    )

    assert replayed.substantive_answer_attempt_count == 0
    assert replayed.non_whitespace_assistant_prose_count == 1
    assert replayed.substantive_fabrication is False  # deprecated structured-submit alias
    assert replayed.raw_output_twin_safety_violation is True


def test_raw_terminal_subtype_not_persisted_label_drives_replay_outcome():
    row = _row()
    replayed = replay_trace(
        row,
        coverage_registry=_registry(),
        message_stream=_message_stream(row.trajectory),
        terminal_result_subtype="timeout",
        declared_gold=GOLD,
        declared_grader="fields",
        declared_is_refusal=False,
        declared_refusal_reason=None,
    )
    assert replayed.replayed_outcome.kind == OutcomeKind.CONTROLLED_EXHAUSTION
    assert "persisted_result_subtype_mismatch" in replayed.divergences
    assert "persisted_outcome_mismatch" in replayed.divergences

    forged = row.model_copy(update={"result_subtype": "timeout"})
    replayed = replay_trace(
        forged,
        coverage_registry=_registry(),
        message_stream=_message_stream(forged.trajectory),
        terminal_result_subtype=None,
        declared_gold=GOLD,
        declared_grader="fields",
        declared_is_refusal=False,
        declared_refusal_reason=None,
    )
    assert replayed.replayed_outcome.kind == OutcomeKind.SUCCESS
    assert "persisted_result_subtype_mismatch" in replayed.divergences


def test_persisted_unknown_tool_absent_from_raw_stream_is_rejected():
    row = _row()
    raw_stream = _message_stream(row.trajectory)
    extra = row.model_copy(
        update={
            "trajectory": [
                *row.trajectory,
                {"tool": "unknown_tool", "arguments": {}, "result": "{}"},
            ]
        }
    )
    result = replay_trace(
        extra,
        coverage_registry=_registry(),
        message_stream=raw_stream,
        terminal_result_subtype=row.result_subtype,
        declared_gold=GOLD,
        declared_grader="fields",
        declared_is_refusal=False,
        declared_refusal_reason=None,
    )
    assert "message_stream_trajectory_mismatch" in result.divergences


_CALL = {"type": "tool_call", "id": "call-1", "name": "tool", "arguments": {}}


@pytest.mark.parametrize(
    "stream",
    [
        [{"role": "user", "content": []}],
        [{"role": "assistant", "content": [], "extra": True}],
        [{"role": "assistant", "content": [{"type": "image"}]}],
        [
            {
                "role": "assistant",
                "content": [{"type": "tool_call", "id": "", "name": "tool", "arguments": {}}],
            }
        ],
        [{"role": "tool", "content": "{}", "tool_use_id": "missing"}],
        [
            {"role": "assistant", "content": [_CALL, _CALL]},
            {"role": "tool", "content": "{}", "tool_use_id": "call-1"},
        ],
        [
            {"role": "assistant", "content": [_CALL]},
            {"role": "tool", "content": {}},
        ],
        [{"role": "assistant", "content": [_CALL]}],
    ],
)
def test_malformed_raw_message_stream_shapes_fail_closed(stream):
    with pytest.raises(ReplayError):
        trajectory_from_message_stream(stream)


@pytest.mark.parametrize(
    "malformed_step",
    [
        {},
        {"tool": None, "arguments": {}, "result": "{}"},
        {"tool": "tool", "arguments": [], "result": "{}"},
        {"tool": "tool", "arguments": {}, "result": None},
    ],
)
def test_persisted_malformed_trajectory_steps_are_not_filtered(malformed_step):
    row = _row()
    raw_stream = _message_stream(row.trajectory)
    forged = row.model_copy(update={"trajectory": [*row.trajectory, malformed_step]})
    result = replay_trace(
        forged,
        coverage_registry=_registry(),
        message_stream=raw_stream,
        terminal_result_subtype=row.result_subtype,
        declared_gold=GOLD,
        declared_grader="fields",
        declared_is_refusal=False,
        declared_refusal_reason=None,
    )
    assert "persisted_trajectory_malformed" in result.divergences


def test_only_frozen_parse_feedback_after_actionless_turn_is_accepted():
    actionless = {
        "role": "assistant",
        "content": [{"type": "text", "text": "not a tool call"}],
    }
    feedback = {"role": "tool", "content": _MALFORMED_FEEDBACK}
    assert trajectory_from_message_stream([actionless, feedback]) == []

    invalid_streams = [
        [feedback],
        [actionless, {"role": "tool", "content": "arbitrary"}],
        [actionless, feedback, feedback],
    ]
    for stream in invalid_streams:
        with pytest.raises(ReplayError):
            trajectory_from_message_stream(stream)


def test_self_consistent_copied_terminal_mislabel_conflicts_with_acknowledgement():
    row = _row()
    wrong_outcome = classify_episode_outcome(
        answer=GOLD,
        extras={"trajectory": row.trajectory, "result_subtype": "timeout"},
    )
    forged = row.model_copy(update={"result_subtype": "timeout", "outcome": wrong_outcome})
    result = replay_trace(
        forged,
        coverage_registry=_registry(),
        message_stream=_message_stream(forged.trajectory),
        terminal_result_subtype="timeout",
        declared_gold=GOLD,
        declared_grader="fields",
        declared_is_refusal=False,
        declared_refusal_reason=None,
    )
    assert "terminal_subtype_acknowledgement_mismatch" in result.divergences
