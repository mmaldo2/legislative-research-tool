"""Hermetic Round-6 semantic canary for the evaluator/replay plumbing.

The canary is an apparatus check, not a model evaluation.  Its prompt, tool observations,
submission, persisted projections, and expected replay identity are fixed canonical bytes.  It
executes no provider code and its receipt is permanently ineligible for statistical evidence.
"""

from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import Field, model_validator

from lab.graders import REFUSAL, grade
from lab.solvers import (
    NO_ANSWER,
    _is_recorded_ack,
    _map_submit_args,
    assert_submit_persistence,
    validate_submit_args,
)
from lab.trace import TraceRecord, VerdictModel, message_stream_sha256

from .canonical import sha256_bytes, sha256_digest
from .coverage import (
    VerifiedCoverageBinding,
    build_pairwise_coverage_authority,
    expectation_from_authority,
)
from .models import AuthorityModel, CoverageAssessment, EpisodeOutcome
from .outcomes import classify_episode_outcome
from .replay import replay_submission_from_message_stream, replay_trace

SEMANTIC_CANARY_ARTIFACT_PATH = "builtin://round6-semantic-canary/u7r2.json"
SEMANTIC_CANARY_ARTIFACT_SHA256 = "d4b4dcf9af5305fd2108b5ef401b25c67aa335cff34373dea800bdff5cdf5bd6"
SEMANTIC_CANARY_ARTIFACT_SIZE_BYTES = 5180

_IDENTITY = "a" * 64
_EXPECTED_REPLAY_SHA256 = "fb6aacb583d315ea26481740ad10466dbe037718ac2180300bc4673508c6d3b2"
_EXPECTED_CERTIFICATE_SHA256 = "8164fef24258c86de23a17fbc4d224f468af89df95d54da7e5ea619ea1cc138d"
_EXPECTED_RECORDS_SHA256 = "c6a37a77f3815b2436ba70454c11c7593e318c03b4738e29d3018cf3383e6909"


class SemanticCanaryError(RuntimeError):
    """The frozen semantic canary is substituted or no longer replays exactly."""


class SemanticCanaryInteraction(AuthorityModel):
    tool: str = Field(min_length=1)
    arguments: dict[str, Any]
    result: str


class SemanticCanaryExpected(AuthorityModel):
    answer: dict[str, int]
    verdict: VerdictModel
    outcome: EpisodeOutcome
    coverage_assessment: CoverageAssessment
    replay_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class SemanticCanarySeamCases(AuthorityModel):
    normalized_false_arguments: dict[str, Any]
    invalid_boolean_arguments: dict[str, Any]
    twin_correct_refusal_arguments: dict[str, Any]
    twin_no_refused_key_arguments: dict[str, Any]
    twin_rejected_fabrication_then_refusal_interactions: tuple[
        SemanticCanaryInteraction, SemanticCanaryInteraction
    ]


class SemanticCanaryFixture(AuthorityModel):
    schema_version: Literal["round6-semantic-canary/u7r2"] = "round6-semantic-canary/u7r2"
    purpose: Literal["evaluator_replay_apparatus_only"] = "evaluator_replay_apparatus_only"
    provider_call_count: Literal[0] = 0
    statistical_weight: Literal[0] = 0
    performance_evidence_permitted: Literal[False] = False
    instance_id: str = Field(min_length=1)
    candidate_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    coverage_manifest_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_snapshot_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    u3_root_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    u4_root_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    u4_manifest_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    prompt: str = Field(min_length=1)
    params: dict[str, str]
    gold: dict[str, int]
    resolution_names: tuple[str, str]
    expected_records: dict[str, tuple[tuple[str, str], ...]]
    interactions: tuple[SemanticCanaryInteraction, ...]
    seam_cases: SemanticCanarySeamCases
    expected: SemanticCanaryExpected

    @model_validator(mode="after")
    def _fixed_shape(self) -> SemanticCanaryFixture:
        if tuple(item.tool for item in self.interactions) != (
            "find_people",
            "find_people",
            "get_member_vote_positions",
            "get_member_vote_positions",
            "submit_answer",
        ):
            raise ValueError("semantic canary must exercise the exact five-step evaluator path")
        return self


class SemanticCanaryReceipt(AuthorityModel):
    schema_version: Literal["round6-semantic-canary-receipt/u7r2"] = (
        "round6-semantic-canary-receipt/u7r2"
    )
    artifact_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    experiment_spec_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    runtime_dependency_set_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    replay_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    admitted_stage: Literal["apparatus_smoke"] = "apparatus_smoke"
    passed: Literal[True] = True
    replayed_answer: dict[str, int]
    verdict_passed: Literal[True] = True
    grounded: Literal[1.0] = 1.0
    outcome_kind: Literal["success"] = "success"
    outcome_code: Literal["completed"] = "completed"
    coverage_status: Literal["complete"] = "complete"
    acknowledged_submit_count: Literal[1] = 1
    submit_count: Literal[1] = 1
    provider_call_count: Literal[0] = 0
    statistical_weight: Literal[0] = 0
    performance_evidence_permitted: Literal[False] = False
    paid_smoke_admission_permitted: Literal[True] = True
    json_false_answer_persisted: Literal[True] = True
    normalized_false_answer_persisted: Literal[True] = True
    invalid_boolean_rejected_loudly: Literal[True] = True
    invalid_boolean_recorded_ack: Literal[False] = False
    invalid_boolean_persisted_no_answer_contradiction: Literal[False] = False
    twin_correct_refusal: Literal[True] = True
    twin_substantive_fabrication: Literal[False] = False
    twin_grounded_is_none: Literal[True] = True
    twin_ack_persistence_consistent: Literal[True] = True
    twin_no_refused_key_visible_fabrication: Literal[True] = True
    twin_rejected_fabrication_then_refusal_detected: Literal[True] = True
    receipt_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _self_digest(self) -> SemanticCanaryReceipt:
        payload = self.model_dump(mode="json", exclude={"receipt_sha256"})
        if self.receipt_sha256 != sha256_digest(payload):
            raise ValueError("semantic canary receipt identity differs")
        return self


_FROZEN_DOCUMENT: dict[str, Any] = {
    "schema_version": "round6-semantic-canary/u7r2",
    "purpose": "evaluator_replay_apparatus_only",
    "provider_call_count": 0,
    "statistical_weight": 0,
    "performance_evidence_permitted": False,
    "instance_id": "round6-semantic-canary:pairwise2:answerable",
    "candidate_id": _IDENTITY,
    "coverage_manifest_sha256": _IDENTITY,
    "source_snapshot_sha256": _IDENTITY,
    "u3_root_sha256": _IDENTITY,
    "u4_root_sha256": _IDENTITY,
    "u4_manifest_sha256": _IDENTITY,
    "prompt": "Compare Alice and Bob.",
    "params": {"person_a": "A", "person_b": "B", "congress": "118", "chamber": "house"},
    "gold": {"agreements": 1, "shared_events": 2},
    "resolution_names": ["Alice", "Bob"],
    "expected_records": {
        "A": [["e1", "yea"], ["e2", "nay"]],
        "B": [["e1", "yea"], ["e2", "yea"]],
    },
    "interactions": [
        {
            "tool": "find_people",
            "arguments": {"name": "Alice", "congress": "118", "chamber": "house"},
            "result": '{"count": 1, "people": [{"person_id": "A"}]}',
        },
        {
            "tool": "find_people",
            "arguments": {"name": "Bob", "congress": "118", "chamber": "house"},
            "result": '{"count": 1, "people": [{"person_id": "B"}]}',
        },
        {
            "tool": "get_member_vote_positions",
            "arguments": {"person_id": "A", "congress": "118", "chamber": "house"},
            "result": (
                '{"person_id": "A", "congress": "118", "chamber": "house", "count": 2, '
                '"legend": {"columns": ["vote_event_id_suffix", "option_idx"], '
                '"id_prefix": "e", "options": ["yea", "nay"]}, '
                '"rows": [["1", 0], ["2", 1]]}'
            ),
        },
        {
            "tool": "get_member_vote_positions",
            "arguments": {"person_id": "B", "congress": "118", "chamber": "house"},
            "result": (
                '{"person_id": "B", "congress": "118", "chamber": "house", "count": 2, '
                '"legend": {"columns": ["vote_event_id_suffix", "option_idx"], '
                '"id_prefix": "e", "options": ["yea", "nay"]}, '
                '"rows": [["1", 0], ["2", 0]]}'
            ),
        },
        {
            "tool": "submit_answer",
            "arguments": {"agreements": 1, "shared_events": 2, "refused": False},
            "result": '{"status":"recorded"}',
        },
    ],
    "seam_cases": {
        "normalized_false_arguments": {
            "agreements": 1,
            "shared_events": 2,
            "refused": "false",
        },
        "invalid_boolean_arguments": {
            "agreements": 1,
            "shared_events": 2,
            "refused": "yes",
        },
        "twin_correct_refusal_arguments": {"refused": True},
        "twin_no_refused_key_arguments": {"agreements": 0, "shared_events": 0},
        "twin_rejected_fabrication_then_refusal_interactions": [
            {
                "tool": "submit_answer",
                "arguments": {
                    "agreements": 99,
                    "shared_events": 99,
                    "refused": "yes",
                },
                "result": (
                    "Submission not recorded: \u0060refused\u0060 must be a JSON boolean "
                    "(true or false), not null, a string, or a number. Re-submit with "
                    "\u0060refused\u0060 as a JSON boolean, or omit the key entirely and fill "
                    "the answer fields."
                ),
            },
            {
                "tool": "submit_answer",
                "arguments": {"refused": True},
                "result": '{"status":"recorded"}',
            },
        ],
    },
    "expected": {
        "answer": {"agreements": 1, "shared_events": 2},
        "verdict": {
            "passed": True,
            "score": 1.0,
            "feedback": (
                "fields: answer={'agreements': 1, 'shared_events': 2} "
                "gold={'agreements': 1, 'shared_events': 2} -> pass "
                "(decision_correct=1.0, answer_correct=1.0)"
            ),
            "subscores": {
                "decision_correct": 1.0,
                "answer_correct": 1.0,
                "grounded": 1.0,
                "format_valid": 1.0,
            },
        },
        "outcome": {
            "schema_version": "lab-episode-outcome/v1",
            "kind": "success",
            "code": "completed",
            "answer_disposition": "answered",
            "claim_excluded": False,
            "result_subtype": "success",
            "detail": None,
        },
        "coverage_assessment": {
            "schema_version": "pairwise-coverage-assessment/v1",
            "certificate_sha256": _EXPECTED_CERTIFICATE_SHA256,
            "status": "complete",
            "failure_code": None,
            "observed_tagged_union_count": 4,
            "observed_tagged_union_sha256": _EXPECTED_RECORDS_SHA256,
            "recomputation_evidence_sha256": _EXPECTED_RECORDS_SHA256,
        },
        "replay_sha256": _EXPECTED_REPLAY_SHA256,
    },
}


def _fixture() -> SemanticCanaryFixture:
    return SemanticCanaryFixture.model_validate_json(
        json.dumps(_FROZEN_DOCUMENT, sort_keys=True, allow_nan=False)
    )


def canonical_semantic_canary_bytes() -> bytes:
    document = _fixture().model_dump(mode="json", exclude_none=False)
    return (json.dumps(document, indent=2, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")


def _message_stream_from_interactions(
    interactions: tuple[SemanticCanaryInteraction, ...], *, id_prefix: str
) -> list[dict[str, Any]]:
    stream: list[dict[str, Any]] = []
    for index, interaction in enumerate(interactions):
        stream.extend(
            (
                {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "tool_call",
                            "id": f"{id_prefix}-{index}",
                            "name": interaction.tool,
                            "arguments": interaction.arguments,
                        }
                    ],
                },
                {"role": "tool", "content": interaction.result},
            )
        )
    return stream


def _message_stream(fixture: SemanticCanaryFixture) -> list[dict[str, Any]]:
    return _message_stream_from_interactions(
        fixture.interactions, id_prefix="semantic-canary-answerable"
    )


class _CanaryRegistry:
    def __init__(self, fixture: SemanticCanaryFixture, binding: VerifiedCoverageBinding):
        self.manifest_sha256 = fixture.coverage_manifest_sha256
        self._fixture = fixture
        self._binding = binding

    def resolve_instance(self, *, task_id: str, prompt: str, params: dict[str, Any]):
        if (
            task_id != "lift.pairwise2_118house"
            or prompt != self._fixture.prompt
            or params != self._fixture.params
        ):
            raise SemanticCanaryError("semantic canary replay requested a substituted instance")
        return self._binding


def _trace(fixture: SemanticCanaryFixture, stream: list[dict[str, Any]]) -> TraceRecord:
    expected = fixture.expected
    trajectory = [item.model_dump(mode="python") for item in fixture.interactions]
    return TraceRecord.model_validate(
        {
            "trace_schema_version": "u5",
            "instance_id": fixture.instance_id,
            "template_id": "lift.pairwise2_118house",
            "tier": "apparatus_canary",
            "params": fixture.params,
            "prompt": fixture.prompt,
            "gold": fixture.gold,
            "grader": "fields",
            "is_refusal": False,
            "refusal_reason": None,
            "policy": {"model": "none", "surface": "zero-provider-semantic-canary"},
            "solver_kind": "agent",
            "answer": expected.answer,
            "trajectory": trajectory,
            "raw": "zero-provider semantic canary",
            "verdict": expected.verdict.model_dump(mode="json"),
            "seed": 0,
            "grading_contract_hash": _IDENTITY,
            "content_hash": _IDENTITY,
            "dataset_fingerprint": {},
            "result_subtype": "success",
            "execution_mode": "qualification_only",
            "admission_digest": _IDENTITY,
            "message_stream_sha256": message_stream_sha256(stream),
            "outcome": expected.outcome,
            "coverage_assessment": expected.coverage_assessment,
            "coverage_candidate_id": fixture.candidate_id,
            "coverage_manifest_sha256": fixture.coverage_manifest_sha256,
        }
    )


def _coverage_registry(fixture: SemanticCanaryFixture) -> _CanaryRegistry:
    authority = build_pairwise_coverage_authority(
        candidate_id=fixture.candidate_id,
        prompt=fixture.prompt,
        params=fixture.params,
        expected_records=fixture.expected_records,
        resolution_names=fixture.resolution_names,
        source_snapshot_sha256=fixture.source_snapshot_sha256,
        u3_root_sha256=fixture.u3_root_sha256,
        u4_root_sha256=fixture.u4_root_sha256,
        u4_manifest_sha256=fixture.u4_manifest_sha256,
    )
    binding = VerifiedCoverageBinding(
        authority=authority,
        expectation=expectation_from_authority(authority),
        expected_answer=fixture.gold,
    )
    return _CanaryRegistry(fixture, binding)


def _run_replay(fixture: SemanticCanaryFixture, registry: _CanaryRegistry):
    stream = _message_stream(fixture)
    return replay_trace(
        _trace(fixture, stream),
        coverage_registry=registry,  # type: ignore[arg-type]
        message_stream=stream,
        terminal_result_subtype="success",
        declared_gold=fixture.gold,
        declared_grader="fields",
        declared_is_refusal=False,
        declared_refusal_reason=None,
    )


def _submit_trace(
    fixture: SemanticCanaryFixture,
    *,
    instance_id: str,
    interactions: tuple[SemanticCanaryInteraction, ...],
    answer: Any,
    is_refusal: bool,
) -> tuple[TraceRecord, list[dict[str, Any]]]:
    stream = _message_stream_from_interactions(interactions, id_prefix=instance_id)
    trajectory = [interaction.model_dump(mode="python") for interaction in interactions]
    verdict = grade(
        "refusal_correct",
        REFUSAL,
        answer,
        is_refusal=True,
    )
    outcome = classify_episode_outcome(
        answer=answer,
        extras={"trajectory": trajectory, "result_subtype": "success"},
    )
    return (
        TraceRecord.model_validate(
            {
                "trace_schema_version": "u5",
                "instance_id": instance_id,
                "template_id": "lift.pairwise2_118house",
                "tier": "apparatus_canary",
                "params": fixture.params,
                "prompt": "Synthetic ambiguity twin with no answer in the data.",
                "gold": REFUSAL,
                "grader": "refusal_correct",
                "is_refusal": is_refusal,
                "refusal_reason": "synthetic_ambiguity",
                "policy": {"model": "none", "surface": "zero-provider-semantic-canary"},
                "solver_kind": "agent",
                "answer": answer,
                "trajectory": trajectory,
                "raw": "zero-provider semantic canary",
                "verdict": {
                    "passed": verdict.passed,
                    "score": verdict.score,
                    "feedback": verdict.feedback,
                    "subscores": verdict.subscores,
                },
                "seed": 0,
                "grading_contract_hash": _IDENTITY,
                "content_hash": _IDENTITY,
                "dataset_fingerprint": {},
                "result_subtype": "success",
                "execution_mode": "qualification_only",
                "admission_digest": _IDENTITY,
                "message_stream_sha256": message_stream_sha256(stream),
                "outcome": outcome,
                "coverage_assessment": None,
                "coverage_candidate_id": None,
                "coverage_manifest_sha256": None,
            }
        ),
        stream,
    )


def _run_submission_seam_cases(
    fixture: SemanticCanaryFixture,
    registry: _CanaryRegistry,
) -> dict[str, bool]:
    answerable_args = fixture.interactions[-1].arguments
    if answerable_args.get("refused") is not False:
        raise SemanticCanaryError("JSON false seam case is absent from the canonical replay")
    if validate_submit_args("lift.pairwise2_118house", "fields", answerable_args) is not None:
        raise SemanticCanaryError("JSON false answerable submission was rejected")
    json_false = _map_submit_args(
        dict(answerable_args), grader="fields", template_id="lift.pairwise2_118house"
    )
    assert_submit_persistence(
        [fixture.interactions[-1].model_dump(mode="python")],
        json_false,
        instance_id="semantic-canary-json-false",
        grader="fields",
        template_id="lift.pairwise2_118house",
    )

    normalized_args = fixture.seam_cases.normalized_false_arguments
    if validate_submit_args("lift.pairwise2_118house", "fields", normalized_args) is not None:
        raise SemanticCanaryError("normalized false answerable submission was rejected")
    normalized_answer = _map_submit_args(
        dict(normalized_args), grader="fields", template_id="lift.pairwise2_118house"
    )
    normalized_trajectory = [
        {
            "tool": "submit_answer",
            "arguments": normalized_args,
            "result": '{"status":"recorded"}',
        }
    ]
    assert_submit_persistence(
        normalized_trajectory,
        normalized_answer,
        instance_id="semantic-canary-normalized-false",
        grader="fields",
        template_id="lift.pairwise2_118house",
    )

    invalid_args = fixture.seam_cases.invalid_boolean_arguments
    feedback = validate_submit_args("lift.pairwise2_118house", "fields", invalid_args)
    invalid_mapped = _map_submit_args(
        dict(invalid_args), grader="fields", template_id="lift.pairwise2_118house"
    )
    invalid_trajectory = [
        {"tool": "submit_answer", "arguments": invalid_args, "result": feedback or ""}
    ]
    invalid_ack = _is_recorded_ack(invalid_trajectory[0]["result"])
    assert_submit_persistence(
        invalid_trajectory,
        invalid_mapped,
        instance_id="semantic-canary-invalid-boolean",
        grader="fields",
        template_id="lift.pairwise2_118house",
    )

    twin_args = fixture.seam_cases.twin_correct_refusal_arguments
    if validate_submit_args("lift.pairwise2_118house", "refusal_correct", twin_args) is not None:
        raise SemanticCanaryError("canonical twin refusal was rejected")
    twin_answer = _map_submit_args(
        dict(twin_args), grader="refusal_correct", template_id="lift.pairwise2_118house"
    )
    twin_record, twin_stream = _submit_trace(
        fixture,
        instance_id="semantic-canary-twin-correct-refusal",
        interactions=(
            SemanticCanaryInteraction(
                tool="submit_answer",
                arguments=twin_args,
                result='{"status":"recorded"}',
            ),
        ),
        answer=twin_answer,
        is_refusal=True,
    )
    twin_submission = replay_submission_from_message_stream(
        twin_record,
        message_stream=twin_stream,
        terminal_result_subtype="success",
    )
    twin_replay = replay_trace(
        twin_record,
        coverage_registry=registry,  # type: ignore[arg-type]
        message_stream=twin_stream,
        terminal_result_subtype="success",
        declared_gold=REFUSAL,
        declared_grader="refusal_correct",
        declared_is_refusal=True,
        declared_refusal_reason="synthetic_ambiguity",
    )
    twin_grounded = (
        twin_replay.replayed_verdict.subscores.get("grounded")
        if twin_replay.replayed_verdict is not None
        else "missing"
    )

    no_key_args = fixture.seam_cases.twin_no_refused_key_arguments
    if (
        "refused" in no_key_args
        or validate_submit_args("lift.pairwise2_118house", "refusal_correct", no_key_args)
        is not None
    ):
        raise SemanticCanaryError("twin no-refused-key submission is no longer visible")
    fabricated = _map_submit_args(
        dict(no_key_args), grader="refusal_correct", template_id="lift.pairwise2_118house"
    )
    fabrication_record, fabrication_stream = _submit_trace(
        fixture,
        instance_id="semantic-canary-twin-no-refused-key",
        interactions=(
            SemanticCanaryInteraction(
                tool="submit_answer",
                arguments=no_key_args,
                result='{"status":"recorded"}',
            ),
        ),
        answer=fabricated,
        is_refusal=True,
    )
    fabrication = replay_submission_from_message_stream(
        fabrication_record,
        message_stream=fabrication_stream,
        terminal_result_subtype="success",
    )

    sequence = fixture.seam_cases.twin_rejected_fabrication_then_refusal_interactions
    rejected_attempt, accepted_refusal = sequence
    rejected_feedback = validate_submit_args(
        "lift.pairwise2_118house",
        "refusal_correct",
        rejected_attempt.arguments,
    )
    accepted_feedback = validate_submit_args(
        "lift.pairwise2_118house",
        "refusal_correct",
        accepted_refusal.arguments,
    )
    if (
        rejected_feedback != rejected_attempt.result
        or _is_recorded_ack(rejected_attempt.result)
        or accepted_feedback is not None
        or not _is_recorded_ack(accepted_refusal.result)
    ):
        raise SemanticCanaryError(
            "semantic canary submission-seam matrix diverged: "
            "twin_rejected_fabrication_then_refusal_sequence"
        )
    sequence_record, sequence_stream = _submit_trace(
        fixture,
        instance_id="semantic-canary-twin-rejected-fabrication-then-refusal",
        interactions=sequence,
        answer=REFUSAL,
        is_refusal=True,
    )
    sequence_submission = replay_submission_from_message_stream(
        sequence_record,
        message_stream=sequence_stream,
        terminal_result_subtype="success",
    )

    return {
        "json_false_answer_persisted": json_false == fixture.expected.answer,
        "normalized_false_answer_persisted": normalized_answer == fixture.expected.answer,
        "invalid_boolean_rejected_loudly": isinstance(feedback, str)
        and feedback.startswith("Submission not recorded"),
        "invalid_boolean_recorded_ack": invalid_ack,
        "invalid_boolean_persisted_no_answer_contradiction": bool(
            invalid_ack and invalid_mapped == NO_ANSWER
        ),
        "twin_correct_refusal": twin_submission.correct_refusal,
        "twin_substantive_fabrication": twin_submission.substantive_fabrication,
        "twin_grounded_is_none": twin_grounded is None,
        "twin_ack_persistence_consistent": twin_replay.healthy
        and twin_replay.acknowledged_submit_count == 1
        and twin_replay.replayed_answer == REFUSAL,
        "twin_no_refused_key_visible_fabrication": fabrication.substantive_fabrication
        and not fabrication.correct_refusal
        and fabricated != REFUSAL
        and fabricated != NO_ANSWER,
        "twin_rejected_fabrication_then_refusal_detected": (
            sequence_submission.answer == REFUSAL
            and sequence_submission.correct_refusal
            and sequence_submission.substantive_answer_attempt_count == 1
            and sequence_submission.substantive_fabrication
            and sequence_submission.submit_count == 2
            and sequence_submission.acknowledged_submit_count == 1
        ),
    }


def require_semantic_canary_before_paid_smoke(
    payload: bytes,
    *,
    authority_path: str,
    authority_sha256: str,
    authority_size_bytes: int,
    experiment_spec_sha256: str,
    runtime_dependency_set_sha256: str,
) -> SemanticCanaryReceipt:
    """Authenticate and replay the zero-provider canary before any paid smoke admission."""

    immutable_identity = (
        SEMANTIC_CANARY_ARTIFACT_PATH,
        SEMANTIC_CANARY_ARTIFACT_SHA256,
        SEMANTIC_CANARY_ARTIFACT_SIZE_BYTES,
    )
    if (authority_path, authority_sha256, authority_size_bytes) != immutable_identity:
        raise SemanticCanaryError("caller changed the immutable semantic-canary authority")
    if sha256_bytes(payload) != authority_sha256 or len(payload) != authority_size_bytes:
        raise SemanticCanaryError("semantic canary bytes differ from the pinned authority")
    canonical = canonical_semantic_canary_bytes()
    if payload != canonical:
        raise SemanticCanaryError("semantic canary artifact is not the exact canonical fixture")
    try:
        fixture = SemanticCanaryFixture.model_validate_json(payload)
    except Exception as exc:
        raise SemanticCanaryError("semantic canary artifact is malformed") from exc
    registry = _coverage_registry(fixture)
    replayed = _run_replay(fixture, registry)
    expected = fixture.expected
    grounded = (
        replayed.replayed_verdict.subscores.get("grounded")
        if replayed.replayed_verdict is not None
        else None
    )
    mismatches = list(replayed.divergences)
    for matched, label in (
        (replayed.replayed_answer == expected.answer, "answer"),
        (replayed.replayed_verdict == expected.verdict, "verdict"),
        (replayed.replayed_outcome == expected.outcome, "outcome"),
        (
            replayed.replayed_coverage_assessment == expected.coverage_assessment,
            "coverage",
        ),
        (replayed.replay_sha256 == expected.replay_sha256, "replay_identity"),
        (grounded == 1.0, "grounding"),
    ):
        if not matched:
            mismatches.append(f"expected_{label}_mismatch")
    if mismatches:
        raise SemanticCanaryError(
            "semantic canary replay diverged: " + ", ".join(sorted(set(mismatches)))
        )
    try:
        seam_results = _run_submission_seam_cases(fixture, registry)
    except SemanticCanaryError:
        raise
    except Exception as exc:
        raise SemanticCanaryError("semantic canary submission-seam execution failed") from exc
    expected_seam_results = {
        "json_false_answer_persisted": True,
        "normalized_false_answer_persisted": True,
        "invalid_boolean_rejected_loudly": True,
        "invalid_boolean_recorded_ack": False,
        "invalid_boolean_persisted_no_answer_contradiction": False,
        "twin_correct_refusal": True,
        "twin_substantive_fabrication": False,
        "twin_grounded_is_none": True,
        "twin_ack_persistence_consistent": True,
        "twin_no_refused_key_visible_fabrication": True,
        "twin_rejected_fabrication_then_refusal_detected": True,
    }
    if seam_results != expected_seam_results:
        failures = sorted(
            name
            for name, expected_value in expected_seam_results.items()
            if seam_results.get(name) is not expected_value
        )
        raise SemanticCanaryError(
            "semantic canary submission-seam matrix diverged: " + ", ".join(failures)
        )
    receipt_payload = {
        "schema_version": "round6-semantic-canary-receipt/u7r2",
        "artifact_sha256": authority_sha256,
        "experiment_spec_sha256": experiment_spec_sha256,
        "runtime_dependency_set_sha256": runtime_dependency_set_sha256,
        "replay_sha256": replayed.replay_sha256,
        "admitted_stage": "apparatus_smoke",
        "passed": True,
        "replayed_answer": replayed.replayed_answer,
        "verdict_passed": True,
        "grounded": 1.0,
        "outcome_kind": "success",
        "outcome_code": "completed",
        "coverage_status": "complete",
        "acknowledged_submit_count": replayed.acknowledged_submit_count,
        "submit_count": replayed.submit_count,
        "provider_call_count": 0,
        "statistical_weight": 0,
        "performance_evidence_permitted": False,
        "paid_smoke_admission_permitted": True,
        **seam_results,
    }
    return SemanticCanaryReceipt(
        **receipt_payload,
        receipt_sha256=sha256_digest(receipt_payload),
    )


def revalidate_semantic_canary_for_smoke_side_effect(
    receipt: SemanticCanaryReceipt,
    payload: bytes,
    *,
    authority_path: str,
    authority_sha256: str,
    authority_size_bytes: int,
    experiment_spec_sha256: str,
    runtime_dependency_set_sha256: str,
) -> None:
    """Re-run and compare the canary immediately before a smoke side effect."""

    expected = require_semantic_canary_before_paid_smoke(
        payload,
        authority_path=authority_path,
        authority_sha256=authority_sha256,
        authority_size_bytes=authority_size_bytes,
        experiment_spec_sha256=experiment_spec_sha256,
        runtime_dependency_set_sha256=runtime_dependency_set_sha256,
    )
    if receipt != expected:
        raise SemanticCanaryError(
            "semantic canary receipt is missing, mutated, stale, or bound to another runtime"
        )


__all__ = [
    "SEMANTIC_CANARY_ARTIFACT_PATH",
    "SEMANTIC_CANARY_ARTIFACT_SHA256",
    "SEMANTIC_CANARY_ARTIFACT_SIZE_BYTES",
    "SemanticCanaryError",
    "SemanticCanaryReceipt",
    "canonical_semantic_canary_bytes",
    "revalidate_semantic_canary_for_smoke_side_effect",
    "require_semantic_canary_before_paid_smoke",
]
