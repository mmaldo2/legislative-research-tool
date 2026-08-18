import json
from copy import deepcopy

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
