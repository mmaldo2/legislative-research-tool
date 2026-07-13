"""U5 proof-first tests for strict episode outcome ownership."""

import io
import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from lab.graders import REFUSAL
from lab.qualification.models import EpisodeOutcome, OutcomeKind
from lab.qualification.outcomes import classify_episode_outcome, legacy_outcome_for_row
from lab.solvers import NO_ANSWER, EvaluatorValidationError
from lab.trace import RunContext, TraceRecord


@pytest.mark.parametrize(
    ("answer", "extras", "kind"),
    [
        ({"agreements": 1, "shared_events": 2}, {"result_subtype": "success"}, OutcomeKind.SUCCESS),
        (REFUSAL, {"result_subtype": "success"}, OutcomeKind.MODEL_REFUSAL),
        (NO_ANSWER, {"result_subtype": "error_no_submit"}, OutcomeKind.MODEL_MALFORMATION),
        (
            NO_ANSWER,
            {"result_subtype": "error_context_overflow"},
            OutcomeKind.CONTROLLED_EXHAUSTION,
        ),
        (
            NO_ANSWER,
            {"result_subtype": "error_max_tool_calls"},
            OutcomeKind.CONTROLLED_EXHAUSTION,
        ),
        (NO_ANSWER, {"result_subtype": "agent_infra"}, OutcomeKind.APPARATUS_FAILURE),
    ],
)
def test_known_terminal_paths_have_one_typed_owner(answer, extras, kind):
    outcome = classify_episode_outcome(answer=answer, extras=extras)
    assert outcome.kind == kind


def test_tool_failure_outranks_downstream_model_no_answer():
    outcome = classify_episode_outcome(
        answer=NO_ANSWER,
        extras={
            "result_subtype": "error_no_submit",
            "trajectory": [{"tool": "get_member_vote_positions", "result": '{"error":"db"}'}],
        },
    )
    assert outcome.kind == OutcomeKind.TOOL_FAILURE


def test_semantic_not_found_supports_model_refusal_not_tool_failure():
    outcome = classify_episode_outcome(
        answer=REFUSAL,
        extras={
            "result_subtype": "success",
            "trajectory": [
                {
                    "tool": "get_member_vote_positions",
                    "result": '{"error":"Member not found in House Congress 118."}',
                }
            ],
        },
    )
    assert outcome.kind == OutcomeKind.MODEL_REFUSAL


def test_unknown_and_contradictory_subtypes_fail_closed_as_apparatus():
    unknown = classify_episode_outcome(answer=NO_ANSWER, extras={"result_subtype": "future_magic"})
    contradictory = classify_episode_outcome(answer=NO_ANSWER, extras={"result_subtype": "success"})
    assert unknown.kind == contradictory.kind == OutcomeKind.APPARATUS_FAILURE
    assert unknown.claim_excluded and contradictory.claim_excluded


def test_outcome_enum_and_invariants_reject_unknown_or_contradictory_payloads():
    with pytest.raises(ValidationError):
        EpisodeOutcome(kind="invented", code="x", answer_disposition="no_answer")
    with pytest.raises(ValidationError):
        EpisodeOutcome(
            kind=OutcomeKind.SUCCESS,
            code="completed",
            answer_disposition="no_answer",
            claim_excluded=False,
        )


def test_historical_compatibility_is_diagnostic_only_and_never_qualified():
    outcome = legacy_outcome_for_row({"trace_schema_version": "v2", "result_subtype": None})
    assert outcome.kind == OutcomeKind.APPARATUS_FAILURE
    assert outcome.code == "legacy_outcome_ambiguous"
    assert outcome.claim_excluded


def _pair_fixture():
    from lab.harness import Instance
    from lab.qualification.coverage import (
        VerifiedCoverageBinding,
        build_pairwise_coverage_authority,
        expectation_from_authority,
    )

    params = {
        "person_a": "A000001",
        "person_b": "B000002",
        "congress": "118",
        "chamber": "house",
    }
    expected = {
        "A000001": (("us-house-118-2023-0001", "yea"),),
        "B000002": (("us-house-118-2023-0001", "yea"),),
    }
    prompt = "frozen prompt"
    authority = build_pairwise_coverage_authority(
        candidate_id="c" * 64,
        prompt=prompt,
        params=params,
        expected_records=expected,
        resolution_names=("Alpha", "Beta"),
        source_snapshot_sha256="1" * 64,
        u3_root_sha256="2" * 64,
        u4_root_sha256="3" * 64,
        u4_manifest_sha256="4" * 64,
    )
    trajectory = []
    for person_id, name in (("A000001", "Alpha"), ("B000002", "Beta")):
        trajectory.append(
            {
                "tool": "find_people",
                "arguments": {"name": name, "congress": "118", "chamber": "house"},
                "result": json.dumps({"people": [{"person_id": person_id}], "count": 1}),
            }
        )
    for person_id in ("A000001", "B000002"):
        trajectory.append(
            {
                "tool": "get_member_vote_positions",
                "arguments": {"person_id": person_id, "congress": "118", "chamber": "house"},
                "result": json.dumps(
                    {
                        "person_id": person_id,
                        "congress": "118",
                        "chamber": "house",
                        "count": 1,
                        "legend": {
                            "id_prefix": "us-house-118-2023-000",
                            "options": ["yea"],
                            "columns": ["vote_event_id_suffix", "option_idx"],
                        },
                        "rows": [["1", 0]],
                    }
                ),
            }
        )
    trajectory.append(
        {
            "tool": "submit_answer",
            "arguments": {"agreements": 1, "shared_events": 1},
            "result": json.dumps({"status": "recorded"}),
        }
    )
    inst = Instance(
        instance_id="lift.pairwise2_118house:42:A000001:B000002",
        template_id="lift.pairwise2_118house",
        tier="C",
        params=params,
        prompt=prompt,
        gold={"agreements": 1, "shared_events": 1},
        grader="fields",
        is_refusal=False,
    )
    binding = VerifiedCoverageBinding(
        authority=authority,
        expectation=expectation_from_authority(authority),
        expected_answer={"agreements": 1, "shared_events": 1},
    )
    return inst, trajectory, binding


def _wire_admission(monkeypatch):
    import lab.harness as harness_module

    decision = SimpleNamespace(
        request=SimpleNamespace(execution_mode=SimpleNamespace(value="qualification_only")),
        authorization_digest="a" * 64,
    )
    monkeypatch.setattr(harness_module, "_enforce_run_admission", lambda *_a, **_k: decision)
    monkeypatch.setattr(
        "lab.qualification.admission.enforce_runtime_component_subset",
        lambda *_a, **_k: decision,
    )


def _wire_coverage(monkeypatch, binding):
    registry_token = object()
    monkeypatch.setattr(
        "lab.harness._resolve_verified_coverage_binding",
        lambda *_args, **_kwargs: (binding, "5" * 64),
    )
    monkeypatch.setattr(
        "lab.harness._load_admitted_coverage_registry",
        lambda *_args, **_kwargs: registry_token,
    )
    monkeypatch.setattr(
        "lab.experiments.sft_corpus._admitted_pairwise_binding",
        lambda _row, _coverage, registry: binding if registry is registry_token else None,
    )


class _ScriptedSolver:
    name = "scripted-agent"
    kind = "agent"
    policy = {"name": "scripted-agent"}

    def __init__(self, answer, trajectory, *, raises=None, result_subtype="success"):
        self.answer = answer
        self.raises = raises
        self.trace_extras = {
            "trajectory": trajectory,
            "result_subtype": result_subtype,
            "raw": "",
        }

    def solve(self, _inst):
        if self.raises is not None:
            raise self.raises
        return self.answer


def test_production_writer_persists_success_coverage_and_outcome(monkeypatch):
    from lab.harness import solve_grade_write

    _wire_admission(monkeypatch)
    inst, trajectory, binding = _pair_fixture()
    _wire_coverage(monkeypatch, binding)
    solver = _ScriptedSolver({"agreements": 1, "shared_events": 1}, trajectory)
    fh = io.StringIO()
    rows = list(
        solve_grade_write(
            [inst],
            [solver],
            RunContext("g", "c", {}),
            42,
            fh,
        )
    )
    assert len(rows) == 1
    record = TraceRecord.model_validate_json(fh.getvalue())
    assert record.outcome.kind == OutcomeKind.SUCCESS
    assert record.coverage_assessment.status.value == "complete"
    assert record.verdict.subscores["grounded"] == 1.0
    from lab.experiments.sft_corpus import training_reward_for_row

    assert training_reward_for_row(json.loads(fh.getvalue())) == 1


def test_training_reward_rejects_self_consistent_persisted_gold_tamper(monkeypatch):
    from lab.experiments.sft_corpus import training_reward_for_row
    from lab.harness import solve_grade_write

    _wire_admission(monkeypatch)
    inst, trajectory, binding = _pair_fixture()
    _wire_coverage(monkeypatch, binding)
    solver = _ScriptedSolver({"agreements": 1, "shared_events": 1}, trajectory)
    fh = io.StringIO()
    list(
        solve_grade_write(
            [inst],
            [solver],
            RunContext("g", "c", {}),
            42,
            fh,
        )
    )
    row = json.loads(fh.getvalue())
    forged = {"agreements": 0, "shared_events": 1}
    row["gold"] = forged
    row["answer"] = forged
    row["verdict"]["subscores"]["answer_correct"] = 1.0
    row["verdict"]["subscores"]["grounded"] = 0.0

    assert training_reward_for_row(row) is None


@pytest.mark.parametrize(
    ("answer", "result_subtype", "is_refusal", "gold", "expected", "stops"),
    [
        (NO_ANSWER, "error_no_submit", False, 1, OutcomeKind.MODEL_MALFORMATION, False),
        (NO_ANSWER, "error_max_turns", False, 1, OutcomeKind.CONTROLLED_EXHAUSTION, False),
        (1, "error_max_turns", False, 1, OutcomeKind.CONTROLLED_EXHAUSTION, False),
        (REFUSAL, "success", True, REFUSAL, OutcomeKind.MODEL_REFUSAL, False),
        (NO_ANSWER, "future_magic", False, 1, OutcomeKind.APPARATUS_FAILURE, True),
        (NO_ANSWER, "agent_infra", False, 1, OutcomeKind.APPARATUS_FAILURE, True),
    ],
)
def test_typed_terminal_owners_traverse_the_production_writer(
    monkeypatch, answer, result_subtype, is_refusal, gold, expected, stops
):
    from lab.harness import Instance, TypedEvaluationIncidentError, solve_grade_write

    _wire_admission(monkeypatch)
    inst = Instance(
        instance_id="typed:42:case",
        template_id="typed.test",
        tier="C",
        params={},
        prompt="typed outcome case",
        gold=gold,
        grader="refusal_correct" if is_refusal else "exact_int",
        is_refusal=is_refusal,
    )
    solver = _ScriptedSolver(answer, [], result_subtype=result_subtype)
    fh = io.StringIO()

    def operation():
        return list(solve_grade_write([inst], [solver], RunContext("g", "c", {}), 42, fh))

    if stops:
        with pytest.raises(TypedEvaluationIncidentError):
            operation()
    else:
        operation()
    record = TraceRecord.model_validate_json(fh.getvalue())
    assert record.outcome.kind == expected
    assert record.outcome.claim_excluded is stops


def test_missing_certificate_is_written_as_apparatus_and_stops(monkeypatch):
    from lab.harness import TypedEvaluationIncidentError, solve_grade_write

    _wire_admission(monkeypatch)
    inst, trajectory, _binding = _pair_fixture()
    solver = _ScriptedSolver({"agreements": 1, "shared_events": 1}, trajectory)
    fh = io.StringIO()
    with pytest.raises(TypedEvaluationIncidentError, match="coverage"):
        list(solve_grade_write([inst], [solver], RunContext("g", "c", {}), 42, fh))
    record = TraceRecord.model_validate_json(fh.getvalue())
    assert record.outcome.kind == OutcomeKind.APPARATUS_FAILURE
    assert record.coverage_assessment.failure_code.value == "missing_certificate"
    assert record.verdict.subscores["grounded"] is None


def test_acknowledged_empty_persistence_writes_evaluator_incident(monkeypatch):
    from lab.harness import TypedEvaluationIncidentError, solve_grade_write

    _wire_admission(monkeypatch)
    inst, trajectory, _binding = _pair_fixture()
    solver = _ScriptedSolver(NO_ANSWER, trajectory)
    fh = io.StringIO()
    with pytest.raises(TypedEvaluationIncidentError, match="acknowledged submit"):
        list(
            solve_grade_write(
                [inst],
                [solver],
                RunContext("g", "c", {}),
                42,
                fh,
            )
        )
    record = TraceRecord.model_validate_json(fh.getvalue())
    assert record.outcome.kind == OutcomeKind.EVALUATOR_VALIDATOR_FAILURE
    assert record.outcome.code == "submission_persistence_mismatch"
    assert record.verdict is None


def test_mapper_exception_writes_evaluator_incident_not_model_no_answer(monkeypatch):
    from lab.harness import TypedEvaluationIncidentError, solve_grade_write

    _wire_admission(monkeypatch)
    inst, trajectory, _binding = _pair_fixture()
    solver = _ScriptedSolver(
        NO_ANSWER,
        trajectory,
        raises=EvaluatorValidationError("missing fields registry"),
    )
    fh = io.StringIO()
    with pytest.raises(TypedEvaluationIncidentError, match="missing fields registry"):
        list(solve_grade_write([inst], [solver], RunContext("g", "c", {}), 42, fh))
    record = TraceRecord.model_validate_json(fh.getvalue())
    assert record.outcome.kind == OutcomeKind.EVALUATOR_VALIDATOR_FAILURE
    assert record.answer == NO_ANSWER
    assert record.verdict is None


@pytest.mark.parametrize(
    "mutation",
    [
        "removed_record",
        "missing_query",
        "wrong_scope",
        "wrong_resolution_name",
        "resolution_has_more",
        "duplicate",
        "malformed",
        "tool_error",
        "has_more",
        "next_cursor",
        "next_page",
        "extra_evidence_tool",
    ],
)
def test_coverage_mutations_fail_through_writer_grounding_and_classification(monkeypatch, mutation):
    from lab.harness import TypedEvaluationIncidentError, solve_grade_write

    _wire_admission(monkeypatch)
    inst, trajectory, binding = _pair_fixture()
    _wire_coverage(monkeypatch, binding)
    calls = [item for item in trajectory if item.get("tool") == "get_member_vote_positions"]
    if mutation == "removed_record":
        payload = json.loads(calls[0]["result"])
        payload["rows"] = []
        payload["count"] = 0
        calls[0]["result"] = json.dumps(payload)
    elif mutation == "missing_query":
        trajectory.remove(calls[0])
    elif mutation == "wrong_scope":
        calls[0]["arguments"]["congress"] = "117"
    elif mutation == "wrong_resolution_name":
        trajectory[0]["arguments"]["name"] = "A000001"
    elif mutation == "resolution_has_more":
        payload = json.loads(trajectory[0]["result"])
        payload["has_more"] = True
        trajectory[0]["result"] = json.dumps(payload)
    elif mutation == "duplicate":
        trajectory.append(json.loads(json.dumps(calls[0])))
    elif mutation == "malformed":
        calls[0]["result"] = calls[0]["result"][:-1]
    elif mutation == "tool_error":
        calls[0]["result"] = json.dumps({"error": "failed"})
    elif mutation in {"has_more", "next_cursor", "next_page"}:
        payload = json.loads(calls[0]["result"])
        payload[mutation] = True if mutation == "has_more" else "page-2"
        calls[0]["result"] = json.dumps(payload)
    elif mutation == "extra_evidence_tool":
        trajectory.insert(-1, {"tool": "get_vote_event", "arguments": {}, "result": "{}"})
    solver = _ScriptedSolver({"agreements": 1, "shared_events": 1}, trajectory)
    fh = io.StringIO()

    def operation():
        return list(solve_grade_write([inst], [solver], RunContext("g", "c", {}), 42, fh))

    model_owned = {
        "missing_query",
        "wrong_scope",
        "wrong_resolution_name",
        "duplicate",
        "extra_evidence_tool",
    }
    if mutation in model_owned:
        operation()
    else:
        with pytest.raises(TypedEvaluationIncidentError):
            operation()
    record = TraceRecord.model_validate_json(fh.getvalue())
    assert record.verdict.subscores["grounded"] is None
    assert record.coverage_assessment.status.value != "complete"
    expected = (
        OutcomeKind.MODEL_MALFORMATION if mutation in model_owned else OutcomeKind.TOOL_FAILURE
    )
    assert record.outcome.kind == expected
    if mutation in model_owned:
        from lab.experiments.sft_corpus import training_reward_for_row

        assert training_reward_for_row(json.loads(fh.getvalue())) == 0


def test_grader_exception_writes_typed_incident_before_stop(monkeypatch):
    from lab.harness import TypedEvaluationIncidentError, solve_grade_write

    _wire_admission(monkeypatch)
    inst, trajectory, binding = _pair_fixture()
    _wire_coverage(monkeypatch, binding)
    solver = _ScriptedSolver({"agreements": 1, "shared_events": 1}, trajectory)
    monkeypatch.setattr(
        "lab.harness.grade", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("grader boom"))
    )
    fh = io.StringIO()
    with pytest.raises(TypedEvaluationIncidentError, match="grader boom"):
        list(solve_grade_write([inst], [solver], RunContext("g", "c", {}), 42, fh))
    record = TraceRecord.model_validate_json(fh.getvalue())
    assert record.outcome.kind == OutcomeKind.EVALUATOR_VALIDATOR_FAILURE
    assert record.outcome.code == "grader_error" and record.verdict is None
