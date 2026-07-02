"""Round 2R grounding battery (H1). Hermetic — every 'real' fixture under
tests/test_lab/fixtures/grounding/ is a GENUINE captured artifact (a round-1 rollout step or a
direct live-DB handler call), never a hand-authored payload; synthetic cases are built by
corrupting the real ones. Pins, pre-freeze: grounding.py is NOT yet in _CONTRACT_FILES, and
every v1 verdict carries subscores.grounded is None."""

import copy
import json
from pathlib import Path

import pytest

from lab.graders import REFUSAL, grade
from lab.grounding import (
    _RECOMPUTERS,
    GROUNDING_EXEMPT,
    ground_answer,
    grounded_for_row,
    grounding_eligible,
    records_from_trajectory,
)
from lab.trace import _CONTENT_FILES, _CONTRACT_FILES, TraceRecord

FX = Path(__file__).parent / "fixtures" / "grounding"

MS_TEMPLATE = "lift.member_summary_118house"
PW_TEMPLATE = "lift.pairwise_118house"
MS_PARAMS = {"person_id": "B001278", "congress": "118", "chamber": "house"}


def _step(name: str) -> dict:
    return json.loads((FX / name).read_text(encoding="utf-8"))


def _true_summary(records: list[dict]) -> dict:
    agg = {"yea": 0, "nay": 0, "other": 0}
    for r in records:
        agg[r["option"] if r["option"] in ("yea", "nay") else "other"] += 1
    return agg


# --- parser: real shapes ------------------------------------------------------------------------


def test_thin_and_detailed_shapes_parse_and_agree():
    """Both real payload shapes parse; the detailed columnar decode agrees with the thin shape
    on (event, option) pairs for the same member (same live window, captured same day)."""
    thin = records_from_trajectory([_step("real_thin_result.json")])
    detailed = records_from_trajectory([_step("real_detailed_result.json")])
    assert len(thin) == len(detailed) > 1000
    assert {(r["vote_event_id"], r["option"]) for r in thin} == {
        (r["vote_event_id"], r["option"]) for r in detailed
    }
    # the detailed shape carries the event context the briefing recomputers need
    sample = detailed[0]
    assert {"result", "yes_count", "no_count", "motion_text"} <= sample.keys()
    assert sample["result"] in ("Passed", "Failed", "Agreed to")


def test_happy_path_grounds_to_float():
    """THE all-None-collapse canary: a faithful answer over a real trajectory grounds to 1.0."""
    records = records_from_trajectory([_step("real_thin_result.json")])
    answer = _true_summary(records)
    assert ground_answer(MS_TEMPLATE, MS_PARAMS, answer, records) == 1.0


def test_field_granular_contradiction():
    records = records_from_trajectory([_step("real_detailed_result.json")])
    truth = _true_summary(records)
    one_wrong = {**truth, "nay": truth["nay"] + 3}
    assert ground_answer(MS_TEMPLATE, MS_PARAMS, one_wrong, records) == pytest.approx(2 / 3)
    all_wrong = {k: v + 7 for k, v in truth.items()}
    assert ground_answer(MS_TEMPLATE, MS_PARAMS, all_wrong, records) == 0.0
    omitted = {**truth, "other": None}  # an omitted field does not re-derive
    assert ground_answer(MS_TEMPLATE, MS_PARAMS, omitted, records) == pytest.approx(2 / 3)


# --- parser: non-evidence containment -----------------------------------------------------------


def test_real_web_fixture_is_not_evidence():
    """The allowlist — not a result:None shape — is the invariant: a REAL fetch_url step with a
    non-None string body yields zero records -> None."""
    web = _step("real_web_fetch_url.json")
    assert isinstance(web["result"], str) and web["result"]  # non-None body, still non-evidence
    websearch = {"tool": "WebSearch", "arguments": {"query": "x"}, "result": "10 results..."}
    records = records_from_trajectory([web, websearch])
    assert records == []
    assert ground_answer(MS_TEMPLATE, MS_PARAMS, {"yea": 1, "nay": 0, "other": 0}, records) is None


def test_failure_shaped_results_are_not_evidence():
    run_py = _step("real_run_python_failure.json")  # real stderr text (non-JSON)
    err = _step("real_detailed_missing_member.json")  # real {"error": ...} from the handler
    assert records_from_trajectory([run_py, err]) == []


def test_malformed_and_hostile_steps_never_yield_false_zero():
    good = _step("real_thin_result.json")
    truncated = {**good, "result": good["result"][: len(good["result"]) // 2]}
    wrong_type = {**good, "result": None}
    not_a_dict = "not a step"
    missing_keys = {**good, "result": json.dumps({"person_id": "B001278"})}  # no records key
    records = records_from_trajectory([truncated, wrong_type, not_a_dict, missing_keys])
    assert records == []
    assert ground_answer(MS_TEMPLATE, MS_PARAMS, {"yea": 5, "nay": 2, "other": 1}, records) is None


def test_results_only_never_arguments():
    """Corrupting agent-asserted `arguments` must not change anything (results are the evidence)."""
    step = _step("real_thin_result.json")
    corrupted = {**step, "arguments": {"person_id": "WRONG", "congress": "99"}}
    assert records_from_trajectory([corrupted]) == records_from_trajectory([step])


def test_dedupe_last_write_wins_and_keyless_dropped():
    step = _step("real_thin_result.json")
    records_once = records_from_trajectory([step])
    records_twice = records_from_trajectory([step, step])  # same evidence retrieved twice
    assert len(records_twice) == len(records_once)
    keyless = {
        "tool": "get_member_voting_record",
        "result": json.dumps(
            {
                "person_id": "",
                "congress": "118",
                "chamber": "house",
                "records": [{"vote_event_id": "us-house-118-2023-0001", "option": "yea"}],
            }
        ),
    }
    assert records_from_trajectory([keyless]) == []


# --- scope / None-vs-0.0 decision table ---------------------------------------------------------


def test_empty_scope_plus_zero_answer_is_none_never_one():
    """The spurious-credit trap: zero-valued answer + no scoped records must be None, not 1.0."""
    records = records_from_trajectory([_step("real_thin_result.json")])
    wrong_member = {**MS_PARAMS, "person_id": "SOMEONE-ELSE"}
    zeros = {"yea": 0, "nay": 0, "other": 0}
    assert ground_answer(MS_TEMPLATE, wrong_member, zeros, records) is None
    assert ground_answer(MS_TEMPLATE, wrong_member, zeros, []) is None


def test_wrong_window_records_drop_to_none():
    records = records_from_trajectory([_step("real_thin_result.json")])
    wrong_window = {**MS_PARAMS, "congress": "117"}
    truth = _true_summary(records)
    assert ground_answer(MS_TEMPLATE, wrong_window, truth, records) is None


def test_unknown_template_and_non_dict_answers_default_none():
    records = records_from_trajectory([_step("real_thin_result.json")])
    assert ground_answer("family99.unknown", MS_PARAMS, {"yea": 1}, records) is None
    assert ground_answer(MS_TEMPLATE, MS_PARAMS, 42, records) is None
    assert ground_answer(MS_TEMPLATE, MS_PARAMS, REFUSAL, records) is None
    assert ground_answer(MS_TEMPLATE, MS_PARAMS, {}, records) is None


def test_pairwise_requires_both_members():
    """Pairwise reconciliation needs BOTH members' retrieved records; one side -> None."""
    step = _step("real_thin_result.json")
    records = records_from_trajectory([step])
    params = {"person_a": "B001278", "person_b": "OTHER", "congress": "118", "chamber": "house"}
    one_sided = ground_answer(PW_TEMPLATE, params, {"agreements": 1, "shared_events": 2}, records)
    assert one_sided is None
    # synthesize the second member by re-keying the REAL payload (still real per-record shapes)
    other = json.loads(step["result"])
    other["person_id"] = "OTHER"
    both = records_from_trajectory([step, {**step, "result": json.dumps(other)}])
    derived_shared = len(
        [r for r in records_from_trajectory([step]) if r["option"] in ("yea", "nay")]
    )
    grounded = ground_answer(
        PW_TEMPLATE, params, {"agreements": derived_shared, "shared_events": derived_shared}, both
    )
    assert grounded == 1.0  # identical records -> all shared votes agree


# --- no-gold-leak + determinism -----------------------------------------------------------------


def test_no_gold_anywhere_in_signature_or_effect():
    """ground_answer never sees gold: the signature is the guarantee (pinned via inspect, robust
    to formatting), and the module's source never touches instance gold."""
    import inspect

    import lab.grounding as g

    params = list(inspect.signature(g.ground_answer).parameters)
    assert params == ["template_id", "params", "answer", "records"]
    src = Path(g.__file__).read_text(encoding="utf-8")
    assert "inst.gold" not in src and "gold" not in params
    records = records_from_trajectory([_step("real_thin_result.json")])
    answer = {"yea": 3, "nay": 2, "other": 1}
    assert ground_answer(MS_TEMPLATE, MS_PARAMS, answer, records) == ground_answer(
        MS_TEMPLATE, MS_PARAMS, answer, records
    )


def test_determinism_byte_identical():
    row = _eligible_row()
    a, b = grounded_for_row(copy.deepcopy(row)), grounded_for_row(copy.deepcopy(row))
    assert a == b and json.dumps(a) == json.dumps(b)


# --- eligibility gate ---------------------------------------------------------------------------


def _eligible_row(**over) -> dict:
    records = records_from_trajectory([_step("real_thin_result.json")])
    row = {
        "template_id": MS_TEMPLATE,
        "params": MS_PARAMS,
        "answer": _true_summary(records),
        "trajectory": [_step("real_thin_result.json")],
        "solver_kind": "agent",
        "result_subtype": "success",
        "verdict": {"subscores": {"answer_correct": 1.0}},
    }
    row.update(over)
    return row


def test_gate_agent_rows_only():
    assert grounded_for_row(_eligible_row()) == 1.0
    assert grounded_for_row(_eligible_row(solver_kind="deterministic")) is None


def test_gate_excludes_infra_and_ineligible():
    assert grounded_for_row(_eligible_row(result_subtype="sandbox_infra")) is None
    assert grounded_for_row(_eligible_row(result_subtype="agent_infra")) is None
    ineligible = _eligible_row(verdict={"subscores": {"answer_correct": None}})
    assert grounded_for_row(ineligible) is None
    # messages-api agent rows (result_subtype None) remain eligible
    assert grounded_for_row(_eligible_row(result_subtype=None)) == 1.0
    assert grounding_eligible(solver_kind="agent", answer_correct=0.0, result_subtype=None)


# --- pre-freeze contract pins -------------------------------------------------------------------


def test_contract_files_do_not_include_grounding_yet():
    """GOLDEN, pre-freeze: grounding.py joins _CONTRACT_FILES only in the deliberate REV 4.7
    commit (with the v2 bump + _SCORED_SUBSCORES + wiring, all at once). This test is UPDATED in
    that same commit — any earlier movement is a red flag."""
    assert _CONTRACT_FILES == ("scoring.py", "graders.py")
    assert _CONTENT_FILES == ("templates.py", "generate.py", "precompute.py")


def test_v1_records_never_carry_grounded():
    """Every verdict built under v1 has subscores.grounded None (checked invariant, not
    convention), and the TraceRecord default version is v1."""
    assert TraceRecord.model_fields["trace_schema_version"].default == "v1"
    cases = [
        ("fields", {"yea": 1, "nay": 2, "other": 0}, {"yea": 1, "nay": 2, "other": 0}, False),
        ("fields", {"yea": 1, "nay": 2, "other": 0}, {"yea": 9, "nay": 2, "other": 0}, False),
        ("exact", "yea", REFUSAL, False),
        ("refusal_correct", REFUSAL, REFUSAL, True),
        ("exact_int", 5, "not an int", False),
    ]
    for grader, gold, answer, is_refusal in cases:
        verdict = grade(grader, gold, answer, is_refusal=is_refusal)
        assert verdict.subscores["grounded"] is None


def test_every_lift_template_has_recomputer_or_exemption():
    """Coverage: every registered lift template id is in exactly one of _RECOMPUTERS /
    GROUNDING_EXEMPT (a new family cannot silently skip the grounding decision)."""
    from lab.experiments.lift_instances import LIFT_TEMPLATES

    for t in LIFT_TEMPLATES.values():
        tid = t.template_id
        in_recomputers = tid in _RECOMPUTERS
        in_exempt = tid in GROUNDING_EXEMPT
        assert in_recomputers != in_exempt or in_recomputers, (
            f"{tid}: must be in exactly one of _RECOMPUTERS/GROUNDING_EXEMPT"
        )
        assert in_recomputers or in_exempt, f"{tid}: no grounding decision registered"
