import json
from copy import deepcopy

import pytest

from lab.eval_v2.successor_spike import _trial_decision
from lab.eval_v2.successor_stability import response_signature


def _cells() -> list[dict[str, object]]:
    return [
        {
            "cell_id": f"bare__local__r{repetition:02d}",
            "arm": "bare",
            "tier": "local",
            "repetition": repetition,
            "operational_status": "COMPLETED",
            "score_totals": {
                "answer_pass": 1,
                "evidence_pass": 1,
                "corpus_admit": 1,
            },
            "metrics": {"input_tokens": 100, "latency_ms": 1000},
            "samples": [
                {
                    "candidate_id": "candidate-1",
                    "operational_status": "MODEL_OUTCOME",
                    "runtime_status": "completed",
                    "response": '{"agreements":3,"refused":false,"shared_events":5}',
                    "scores": {
                        "answer_pass": 1,
                        "evidence_pass": 1,
                        "corpus_admit": 1,
                    },
                }
            ],
        }
        for repetition in range(1, 4)
    ]


def _decision(cells: list[dict[str, object]]) -> dict[str, object]:
    return _trial_decision(
        cells,
        expected_tiers=("local",),
        expected_arms=("bare",),
        expected_repetitions=3,
        expected_candidate_ids=("candidate-1",),
        rule={
            "mode": "stability_contract",
            "required_answer_passes_per_run": 1,
            "max_input_tokens_per_run": 1000,
            "max_latency_ms_per_run": 10000,
        },
    )


def test_response_signature_is_independent_of_inspect_output_representation() -> None:
    response = {"agreements": 3, "refused": False, "shared_events": 5}

    assert response_signature(response) == response_signature(json.dumps(response, indent=2))


def test_completed_over_ceiling_runs_are_stable_but_fail_resource_contract() -> None:
    cells = _cells()
    cells[1]["metrics"]["input_tokens"] = 1001

    decision = _decision(cells)

    assert decision["verdict"] == "STOP_OR_REVISE"
    assert decision["apparatus"] == "STABLE"
    assert decision["model_consistency"] == "CONSISTENT"
    assert decision["quality"] == "MEETS_EXACT_ANSWER_CONTRACT"
    assert decision["resources"] == "EXCEEDS_CEILINGS"
    assert "bare/local/r02: input token ceiling exceeded" in decision["reasons"]


def test_stable_consistent_run_can_miss_quality_contract() -> None:
    cells = deepcopy(_cells())
    for cell in cells:
        cell["score_totals"]["answer_pass"] = 0
        cell["samples"][0]["scores"]["answer_pass"] = 0

    decision = _decision(cells)

    assert decision["apparatus"] == "STABLE"
    assert decision["model_consistency"] == "CONSISTENT"
    assert decision["quality"] == "MISSES_EXACT_ANSWER_CONTRACT"
    assert decision["resources"] == "WITHIN_CEILINGS"
    assert decision["verdict"] == "STOP_OR_REVISE"


def _v2_cells() -> list[dict[str, object]]:
    cells = deepcopy(_cells())
    for cell in cells:
        cell["samples"][0]["score_metadata"] = {
            "answer_verdict": "pass",
            "evidence_qualification": "pass",
            "corpus_admission": "admit",
            "evidence_state": "complete",
            "owner": "model",
        }
    return cells


def _v2_rule() -> dict[str, object]:
    return {
        "mode": "stability_contract_v2",
        "required_answer_passes_per_run": 1,
        "required_evidence_passes_per_run": 1,
        "required_corpus_admits_per_run": 1,
        "max_input_tokens_per_run": 1000,
        "max_latency_ms_per_run": 10000,
    }


def _v2_decision(cells: list[dict[str, object]]) -> dict[str, object]:
    return _trial_decision(
        cells,
        expected_tiers=("local",),
        expected_arms=("bare",),
        expected_repetitions=3,
        expected_candidate_ids=("candidate-1",),
        rule=_v2_rule(),
    )


def test_stability_v2_happy_path_reports_independent_scopes() -> None:
    decision = _v2_decision(_v2_cells())

    assert decision == {
        "schema_version": "stability-gate/v2",
        "verdict": "CONTINUE_WITH_QWEN",
        "qwen_serving_verdict": "SERVING_STABLE",
        "scientific_harness_verdict": "SCIENTIFICALLY_VALID",
        "apparatus": "STABLE",
        "outcome_consistency": "CONSISTENT",
        "answer_score_consistency": "CONSISTENT",
        "evidence_score_consistency": "CONSISTENT",
        "admission_consistency": "CONSISTENT",
        "evidence_path_consistency": "CONSISTENT",
        "answer_quality": "MEETS_EXACT_ANSWER_CONTRACT",
        "evidence_quality": "MEETS_EXACT_EVIDENCE_CONTRACT",
        "admission_quality": "MEETS_EXACT_ADMISSION_CONTRACT",
        "resources": "WITHIN_CEILINGS",
        "reasons": [],
    }


@pytest.mark.parametrize(
    ("component", "consistency_field"),
    [
        ("answer_pass", "answer_score_consistency"),
        ("evidence_pass", "evidence_score_consistency"),
        ("corpus_admit", "admission_consistency"),
    ],
)
def test_stability_v2_score_only_variation_does_not_change_serving_outcome(
    component: str,
    consistency_field: str,
) -> None:
    cells = _v2_cells()
    cells[1]["samples"][0]["scores"][component] = 0

    decision = _v2_decision(cells)

    assert decision["outcome_consistency"] == "CONSISTENT"
    assert decision["qwen_serving_verdict"] == "SERVING_STABLE"
    assert decision[consistency_field] == "INCONSISTENT"
    assert decision["scientific_harness_verdict"] == "SCIENTIFICALLY_INVALID"
    assert decision["verdict"] == "STOP_OR_REVISE"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("response", '{"agreements":4,"refused":false,"shared_events":5}'),
        ("runtime_status", "max_model_calls"),
    ],
)
def test_stability_v2_response_or_status_variation_is_a_serving_failure(
    field: str,
    value: str,
) -> None:
    cells = _v2_cells()
    cells[1]["samples"][0][field] = value

    decision = _v2_decision(cells)

    assert decision["outcome_consistency"] == "INCONSISTENT"
    assert decision["qwen_serving_verdict"] == "SERVING_UNSTABLE"
    assert decision["scientific_harness_verdict"] == "SCIENTIFICALLY_VALID"
    assert decision["verdict"] == "STOP_OR_REVISE"


def test_stability_v2_all_zero_but_consistent_evidence_fails_scientific_quality() -> None:
    cells = _v2_cells()
    for cell in cells:
        cell["score_totals"]["evidence_pass"] = 0
        cell["samples"][0]["scores"]["evidence_pass"] = 0
        cell["samples"][0]["score_metadata"]["evidence_qualification"] = "fail"

    decision = _v2_decision(cells)

    assert decision["outcome_consistency"] == "CONSISTENT"
    assert decision["evidence_score_consistency"] == "CONSISTENT"
    assert decision["evidence_path_consistency"] == "CONSISTENT"
    assert decision["evidence_quality"] == "MISSES_EXACT_EVIDENCE_CONTRACT"
    assert decision["scientific_harness_verdict"] == "SCIENTIFICALLY_INVALID"
    assert decision["verdict"] == "STOP_OR_REVISE"


def test_stability_v2_evidence_path_variation_invalidates_identical_scores() -> None:
    cells = _v2_cells()
    cells[1]["samples"][0]["score_metadata"]["evidence_state"] = "complete_empty"

    decision = _v2_decision(cells)

    assert decision["evidence_score_consistency"] == "CONSISTENT"
    assert decision["evidence_path_consistency"] == "INCONSISTENT"
    assert decision["scientific_harness_verdict"] == "SCIENTIFICALLY_INVALID"


def test_stability_v2_missing_scientific_metadata_is_not_consistent_by_default() -> None:
    cells = _v2_cells()
    del cells[1]["samples"][0]["score_metadata"]["owner"]

    decision = _v2_decision(cells)

    assert decision["apparatus"] == "STABLE"
    assert decision["outcome_consistency"] == "CONSISTENT"
    assert decision["evidence_path_consistency"] == "UNDETERMINED"
    assert decision["scientific_harness_verdict"] == "SCIENTIFICALLY_INVALID"
    assert any(
        "canonical scientific metadata unavailable" in reason for reason in decision["reasons"]
    )


def test_stability_v2_candidate_set_drift_is_an_apparatus_failure() -> None:
    cells = _v2_cells()
    cells[1]["samples"][0]["candidate_id"] = "candidate-drift"

    decision = _v2_decision(cells)

    assert decision["apparatus"] == "UNSTABLE"
    assert decision["qwen_serving_verdict"] == "SERVING_UNSTABLE"
    assert decision["scientific_harness_verdict"] == "SCIENTIFICALLY_INVALID"
    assert all(
        decision[field] == "UNDETERMINED"
        for field in (
            "outcome_consistency",
            "answer_score_consistency",
            "evidence_score_consistency",
            "admission_consistency",
            "evidence_path_consistency",
        )
    )


def test_stability_v2_duplicate_cell_is_an_apparatus_failure() -> None:
    cells = _v2_cells()
    cells.append(dict(cells[0]))

    decision = _v2_decision(cells)

    assert decision["apparatus"] == "UNSTABLE"
    assert decision["verdict"] == "STOP_OR_REVISE"
    assert all(
        decision[field] == "UNDETERMINED"
        for field in (
            "outcome_consistency",
            "answer_score_consistency",
            "evidence_score_consistency",
            "admission_consistency",
            "evidence_path_consistency",
        )
    )
    assert any("duplicate cell" in reason for reason in decision["reasons"])


def test_stability_v2_apparatus_failure_makes_all_consistency_undetermined() -> None:
    cells = _v2_cells()
    cells[2]["operational_status"] = "APPARATUS_FAILURE"

    decision = _v2_decision(cells)

    assert decision["apparatus"] == "UNSTABLE"
    assert decision["scientific_harness_verdict"] == "SCIENTIFICALLY_INVALID"
    assert all(
        decision[field] == "UNDETERMINED"
        for field in (
            "outcome_consistency",
            "answer_score_consistency",
            "evidence_score_consistency",
            "admission_consistency",
            "evidence_path_consistency",
        )
    )


def test_stability_v2_resource_overrun_is_separate_from_both_scoped_verdicts() -> None:
    cells = _v2_cells()
    cells[1]["metrics"]["input_tokens"] = 1001

    decision = _v2_decision(cells)

    assert decision["apparatus"] == "STABLE"
    assert decision["qwen_serving_verdict"] == "SERVING_STABLE"
    assert decision["scientific_harness_verdict"] == "SCIENTIFICALLY_VALID"
    assert decision["resources"] == "EXCEEDS_CEILINGS"
    assert decision["verdict"] == "STOP_OR_REVISE"
