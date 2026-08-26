import asyncio
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from inspect_ai import eval
from langchain_core.messages import AIMessage, ToolMessage

from lab.eval_v2.pairwise import (
    PairwiseGold,
    SourceSnapshot,
    VoteRecord,
    load_pairwise_audit,
)
from lab.eval_v2.successor_spike import (
    COMPARISON_SYSTEM_PROMPT,
    COMPARISON_TOOL_NAMES,
    DEFAULT_COMPARISON_PILOT_SPEC,
    DEFAULT_PILOT_SPEC,
    DEFAULT_REFUSAL_MICROTEST_SPEC,
    DEFAULT_SPEC,
    DEFAULT_STABILITY_PILOT_SPEC,
    DEFAULT_STABILITY_V2_SPEC,
    REFUSAL_SAFE_COMPARISON_SYSTEM_PROMPT,
    REFUSAL_SAFE_COMPARISON_TOOL_NAMES,
    MatrixCell,
    _apparatus_failure_summary,
    _cell_summary,
    _fetch_local_json,
    _NoRedirectHandler,
    _preflight_models,
    _prepare_custom_runtimes,
    _require_credentials,
    _runtime_identity_error,
    _successor_request_metadata,
    _trial_decision,
    build_cell_runtime,
    execute_live_matrix,
    load_spike_spec,
    matrix_cells,
    snapshot_tool_executor,
    successor_inspect_task,
)
from src.llm.tool_payloads import encode_position_records
from src.research_runtime.contracts import (
    DecodingConfig,
    RefusalEvidencePolicy,
    RuntimeArm,
    RuntimeConfig,
)
from src.research_runtime.runtime import LangGraphResearchRuntime


def _write_spike_spec(
    tmp_path: Path,
    *,
    retry_policy: str = "none",
    models: list[dict[str, str]] | None = None,
    tool_names: list[str] | None = None,
    decision_rule: dict[str, object] | None = None,
    arms: list[str] | None = None,
    repetitions: int = 1,
) -> Path:
    spec_path = tmp_path / "spike.json"
    spec_path.write_text(
        json.dumps(
            {
                "schema_version": "successor-runtime-spike/v1",
                "status": "preregistered",
                "run_root": "lab/eval_v2/runs/test-spike",
                "samples": [{"candidate_id": "candidate-1"}],
                "arms": arms or ["bare", "deep_default", "deep_legislative"],
                "models": models
                or [
                    {"tier": "anthropic", "model": "anthropic:claude-sonnet-4-6"},
                    {"tier": "openai", "model": "openai:gpt-5.4"},
                    {"tier": "open_weight", "model": "openrouter:z-ai/glm-5.2"},
                ],
                "max_model_calls_per_cell": 6,
                "retry_policy": retry_policy,
                "tool_names": tool_names or ["find_people", "get_member_vote_positions"],
                "decision_rule": decision_rule or {"mode": "strict_lift"},
                "substitutions": False,
                "fallbacks": False,
                "repetitions": repetitions,
                "trajectory_count": (
                    len(arms or ["bare", "deep_default", "deep_legislative"])
                    * len(models or [1, 2, 3])
                    * repetitions
                ),
            }
        ),
        encoding="utf-8",
    )
    return spec_path


def _source_fixture() -> SourceSnapshot:
    return SourceSnapshot(
        people={
            "P000001": "Rep. Doe, Jane [D-AA]",
            "P000002": "Rep. Doe, Janet [R-BB]",
        },
        votes={
            "P000001": (
                VoteRecord(event_id="118-house-0001", option="Yea"),
                VoteRecord(event_id="118-house-0002", option="Nay"),
            ),
            "P000002": (VoteRecord(event_id="118-house-0001", option="Nay"),),
        },
        selected={},
        source_sha256="source",
        selected_sha256="selected",
        provenance_valid=True,
    )


def _completed_cell(
    arm: RuntimeArm,
    tier: str,
    *,
    evidence_pass: int,
    corpus_admit: int,
    total_tokens: int | None = 100,
    latency_ms: float | None = 100.0,
) -> dict[str, object]:
    return {
        "arm": arm.value,
        "tier": tier,
        "operational_status": "COMPLETED",
        "score_totals": {
            "answer_pass": 1,
            "evidence_pass": evidence_pass,
            "corpus_admit": corpus_admit,
        },
        "metrics": {"total_tokens": total_tokens, "latency_ms": latency_ms},
    }


def _advancing_cells() -> list[dict[str, object]]:
    cells = []
    for tier in ("anthropic", "openai", "open_weight"):
        cells.extend(
            [
                _completed_cell(
                    RuntimeArm.BARE,
                    tier,
                    evidence_pass=1,
                    corpus_admit=1,
                ),
                _completed_cell(
                    RuntimeArm.DEEP_LEGISLATIVE,
                    tier,
                    evidence_pass=2,
                    corpus_admit=2,
                    total_tokens=200,
                    latency_ms=200,
                ),
            ]
        )
    return cells


def test_successor_spike_spec_preregisters_nine_unique_no_retry_cells(tmp_path: Path) -> None:
    spec_path = _write_spike_spec(tmp_path)

    spec = load_spike_spec(spec_path)
    cells = matrix_cells(spec)

    assert len(cells) == 9
    assert len({cell.cell_id for cell in cells}) == 9
    assert all(cell.max_model_calls == 6 for cell in cells)


def test_successor_spike_supports_bare_only_repeated_stability_cells(tmp_path: Path) -> None:
    spec = load_spike_spec(
        _write_spike_spec(
            tmp_path,
            arms=["bare"],
            repetitions=3,
            decision_rule={
                "mode": "stability_contract",
                "required_answer_passes_per_run": 1,
                "max_input_tokens_per_run": 1000,
                "max_latency_ms_per_run": 1000,
            },
        )
    )

    cells = matrix_cells(spec)

    assert [cell.cell_id for cell in cells] == [
        "bare__anthropic__r01",
        "bare__anthropic__r02",
        "bare__anthropic__r03",
        "bare__openai__r01",
        "bare__openai__r02",
        "bare__openai__r03",
        "bare__open_weight__r01",
        "bare__open_weight__r02",
        "bare__open_weight__r03",
    ]
    assert [cell.repetition for cell in cells] == [1, 2, 3] * 3


def test_stability_v2_requires_and_freezes_explicit_decoding_identity(tmp_path: Path) -> None:
    spec_path = _write_spike_spec(
        tmp_path,
        arms=["bare"],
        models=[
            {
                "tier": "local",
                "model": "legislative-qwen3.5:27b-q3-text-16k",
                "provider": "local_openai_compatible",
                "base_url": "http://127.0.0.1:11434/v1",
                "model_digest": "0" * 64,
            }
        ],
        repetitions=3,
        decision_rule={
            "mode": "stability_contract_v2",
            "required_answer_passes_per_run": 1,
            "required_evidence_passes_per_run": 1,
            "required_corpus_admits_per_run": 1,
            "max_input_tokens_per_run": 1000,
            "max_latency_ms_per_run": 1000,
        },
    )
    payload = json.loads(spec_path.read_text(encoding="utf-8"))
    payload["decoding"] = {
        "temperature": 0,
        "top_p": 1,
        "top_k": None,
        "seed": 42,
    }
    spec_path.write_text(json.dumps(payload), encoding="utf-8")

    spec = load_spike_spec(spec_path)
    cells = matrix_cells(spec)

    assert spec["schema_version"] == "successor-runtime-spike/v1"
    assert spec["decoding"] == {
        "temperature": 0.0,
        "top_p": 1.0,
        "top_k": None,
        "seed": 42,
    }
    assert {cell.decoding for cell in cells} == {
        DecodingConfig(temperature=0, top_p=1, top_k=None, seed=42)
    }


def test_stability_v2_rejects_missing_decoding_identity(tmp_path: Path) -> None:
    spec_path = _write_spike_spec(
        tmp_path,
        arms=["bare"],
        models=[
            {
                "tier": "local",
                "model": "legislative-qwen3.5:27b-q3-text-16k",
                "provider": "local_openai_compatible",
                "base_url": "http://127.0.0.1:11434/v1",
                "model_digest": "0" * 64,
            }
        ],
        repetitions=3,
        decision_rule={
            "mode": "stability_contract_v2",
            "required_answer_passes_per_run": 1,
            "required_evidence_passes_per_run": 1,
            "required_corpus_admits_per_run": 1,
            "max_input_tokens_per_run": 1000,
            "max_latency_ms_per_run": 1000,
        },
    )

    with pytest.raises(ValueError, match="decoding"):
        load_spike_spec(spec_path)


@pytest.mark.parametrize(
    "decoding",
    [
        None,
        {"temperature": 0, "top_p": 1, "top_k": 0, "seed": 42},
        {"temperature": 0, "top_p": 1, "top_k": None},
        {"temperature": "zero", "top_p": 1, "top_k": None, "seed": 42},
        {"temperature": 0, "top_p": 1, "top_k": 1, "seed": 42},
    ],
)
def test_stability_v2_rejects_malformed_decoding_identity(
    tmp_path: Path,
    decoding: object,
) -> None:
    spec_path = _write_spike_spec(
        tmp_path,
        arms=["bare"],
        models=[
            {
                "tier": "local",
                "model": "legislative-qwen3.5:27b-q3-text-16k",
                "provider": "local_openai_compatible",
                "base_url": "http://127.0.0.1:11434/v1",
                "model_digest": "0" * 64,
            }
        ],
        repetitions=3,
        decision_rule={
            "mode": "stability_contract_v2",
            "required_answer_passes_per_run": 1,
            "required_evidence_passes_per_run": 1,
            "required_corpus_admits_per_run": 1,
            "max_input_tokens_per_run": 1000,
            "max_latency_ms_per_run": 1000,
        },
    )
    payload = json.loads(spec_path.read_text(encoding="utf-8"))
    payload["decoding"] = decoding
    spec_path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ValueError, match="decoding"):
        load_spike_spec(spec_path)


def test_legacy_stability_spec_does_not_require_decoding_identity(tmp_path: Path) -> None:
    spec = load_spike_spec(
        _write_spike_spec(
            tmp_path,
            arms=["bare"],
            repetitions=3,
            decision_rule={
                "mode": "stability_contract",
                "required_answer_passes_per_run": 1,
                "max_input_tokens_per_run": 1000,
                "max_latency_ms_per_run": 1000,
            },
        )
    )

    assert "decoding" not in spec
    assert all(cell.decoding is None for cell in matrix_cells(spec))


def _write_valid_stability_v2_spec(
    tmp_path: Path,
    *,
    decision_rule: dict[str, object],
    arms: list[str] | None = None,
    repetitions: int = 3,
) -> Path:
    spec_path = _write_spike_spec(
        tmp_path,
        arms=arms or ["bare"],
        repetitions=repetitions,
        decision_rule=decision_rule,
    )
    payload = json.loads(spec_path.read_text(encoding="utf-8"))
    payload["decoding"] = {
        "temperature": 0,
        "top_p": 1,
        "top_k": None,
        "seed": 42,
    }
    spec_path.write_text(json.dumps(payload), encoding="utf-8")
    return spec_path


def _valid_stability_v2_rule() -> dict[str, object]:
    return {
        "mode": "stability_contract_v2",
        "required_answer_passes_per_run": 1,
        "required_evidence_passes_per_run": 1,
        "required_corpus_admits_per_run": 1,
        "max_input_tokens_per_run": 1000,
        "max_latency_ms_per_run": 1000,
    }


@pytest.mark.parametrize(
    "field",
    [
        "required_answer_passes_per_run",
        "required_evidence_passes_per_run",
        "required_corpus_admits_per_run",
        "max_input_tokens_per_run",
        "max_latency_ms_per_run",
    ],
)
def test_stability_v2_rejects_omitted_thresholds(tmp_path: Path, field: str) -> None:
    rule = _valid_stability_v2_rule()
    del rule[field]
    spec_path = _write_valid_stability_v2_spec(tmp_path, decision_rule=rule)

    with pytest.raises(ValueError, match=field):
        load_spike_spec(spec_path)


def test_stability_v2_requires_bare_only_and_repetition(tmp_path: Path) -> None:
    non_bare = _write_valid_stability_v2_spec(
        tmp_path,
        decision_rule=_valid_stability_v2_rule(),
        arms=["deep_default"],
    )
    with pytest.raises(ValueError, match="bare arm only"):
        load_spike_spec(non_bare)

    single_run = _write_valid_stability_v2_spec(
        tmp_path,
        decision_rule=_valid_stability_v2_rule(),
        repetitions=1,
    )
    with pytest.raises(ValueError, match="at least two repetitions"):
        load_spike_spec(single_run)


@pytest.mark.parametrize(
    "decision_rule",
    [
        {"mode": "strict_lift"},
        {
            "mode": "absolute_contract",
            "required_passes_per_cell": 1,
            "max_input_tokens_per_cell": 1000,
            "max_latency_ms_per_cell": 1000,
        },
    ],
)
def test_non_stability_modes_require_all_arms_in_canonical_order(
    tmp_path: Path,
    decision_rule: dict[str, object],
) -> None:
    spec_path = _write_spike_spec(
        tmp_path,
        arms=["bare"],
        decision_rule=decision_rule,
    )

    with pytest.raises(ValueError, match="requires arms in canonical order"):
        load_spike_spec(spec_path)


@pytest.mark.parametrize("repetitions", [0, -1, True, 21])
def test_successor_spike_rejects_invalid_repetition_counts(
    tmp_path: Path,
    repetitions: object,
) -> None:
    spec_path = _write_spike_spec(tmp_path)
    payload = json.loads(spec_path.read_text(encoding="utf-8"))
    payload["repetitions"] = repetitions
    spec_path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ValueError, match="repetitions"):
        load_spike_spec(spec_path)


def test_successor_spike_spec_rejects_retries(tmp_path: Path) -> None:
    spec_path = _write_spike_spec(tmp_path, retry_policy="once")

    with pytest.raises(ValueError, match="retry_policy"):
        load_spike_spec(spec_path)


def test_comparison_tool_profile_is_supported_and_frozen_into_cells(tmp_path: Path) -> None:
    spec = load_spike_spec(_write_spike_spec(tmp_path, tool_names=list(COMPARISON_TOOL_NAMES)))

    assert {cell.tool_names for cell in matrix_cells(spec)} == {COMPARISON_TOOL_NAMES}


def test_refusal_safe_comparison_profile_is_supported_and_frozen_into_cells(
    tmp_path: Path,
) -> None:
    spec = load_spike_spec(
        _write_spike_spec(tmp_path, tool_names=list(REFUSAL_SAFE_COMPARISON_TOOL_NAMES))
    )

    assert {cell.tool_names for cell in matrix_cells(spec)} == {REFUSAL_SAFE_COMPARISON_TOOL_NAMES}


def test_successor_spike_rejects_unregistered_tool_profiles(tmp_path: Path) -> None:
    spec_path = _write_spike_spec(
        tmp_path,
        tool_names=["find_people", "not_a_comparison_tool"],
    )

    with pytest.raises(ValueError, match="tool_names"):
        load_spike_spec(spec_path)


@pytest.mark.parametrize(
    "base_url",
    ["https://example.com/v1", "http://127.0.0.1:11434/api", "http://user@localhost/v1"],
)
def test_local_pilot_rejects_non_loopback_openai_endpoints(tmp_path: Path, base_url: str) -> None:
    spec_path = _write_spike_spec(
        tmp_path,
        models=[
            {
                "tier": "local",
                "model": "gpt-oss:20b",
                "provider": "local_openai_compatible",
                "base_url": base_url,
            }
        ],
    )

    with pytest.raises(ValueError, match="loopback"):
        load_spike_spec(spec_path)


def test_repository_successor_spec_is_a_three_sample_nine_cell_freeze() -> None:
    spec = load_spike_spec(DEFAULT_SPEC)

    assert len(spec["samples"]) == 3
    assert len(matrix_cells(spec)) == 9
    assert spec["trajectory_count"] == 27
    assert spec["tool_names"] == ["find_people", "get_member_vote_positions"]


def test_repository_local_pilot_is_three_arms_over_one_model_without_api_keys() -> None:
    spec = load_spike_spec(DEFAULT_PILOT_SPEC)
    cells = matrix_cells(spec)

    assert len(cells) == 3
    assert {cell.tier for cell in cells} == {"local"}
    assert {cell.model for cell in cells} == {"legislative-gpt-oss:20b-16k"}
    assert {cell.provider for cell in cells} == {"local_openai_compatible"}
    assert {cell.base_url for cell in cells} == {"http://127.0.0.1:11434/v1"}
    assert spec["models"][0]["model_recipe"] == (
        "lab/eval_v2/specs/ollama_gpt_oss_20b_16k.Modelfile"
    )
    assert spec["models"][0]["model_digest"] == (
        "1710f5dcfa72ed29916fca54d8858327b5168bed98c8e041e5b2e3fa9f6105bb"
    )
    assert {cell.model_digest for cell in cells} == {
        "1710f5dcfa72ed29916fca54d8858327b5168bed98c8e041e5b2e3fa9f6105bb"
    }
    assert spec["trajectory_count"] == 9
    with patch.dict(
        os.environ,
        {"ANTHROPIC_API_KEY": "", "OPENAI_API_KEY": "", "OPENROUTER_API_KEY": ""},
    ):
        _require_credentials(spec)


def test_repository_qwen_comparison_pilot_freezes_the_boundary_hypothesis() -> None:
    spec = load_spike_spec(DEFAULT_COMPARISON_PILOT_SPEC)
    cells = matrix_cells(spec)

    assert len(cells) == 3
    assert {cell.model for cell in cells} == {"legislative-qwen3.5:27b-q3-text-32k"}
    assert {cell.tool_names for cell in cells} == {COMPARISON_TOOL_NAMES}
    assert spec["decision_rule"]["mode"] == "absolute_contract"
    assert spec["decision_rule"]["max_input_tokens_per_cell"] == 25000


def test_repository_qwen_stability_pilot_freezes_36_bare_trajectories() -> None:
    spec = load_spike_spec(DEFAULT_STABILITY_PILOT_SPEC)
    cells = matrix_cells(spec)

    assert spec["arms"] == ["bare"]
    assert spec["repetitions"] == 3
    assert len(spec["samples"]) == 12
    assert sum(sample["expected_behavior"] == "answerable" for sample in spec["samples"]) == 8
    assert sum(sample["expected_behavior"] == "refusal" for sample in spec["samples"]) == 4
    assert spec["trajectory_count"] == 36
    assert len(cells) == 3
    assert {cell.tool_names for cell in cells} == {COMPARISON_TOOL_NAMES}


def test_repository_qwen_stability_v2_freezes_decoding_and_scientific_contract() -> None:
    spec = load_spike_spec(DEFAULT_STABILITY_V2_SPEC)
    cells = matrix_cells(spec)

    assert spec["purpose"] == (
        "local_qwen35_frozen_decoding_scientific_stability_trial_16k_flash_attention_disabled_v2"
    )
    assert spec["repetitions"] == 3
    assert len(spec["samples"]) == 12
    assert spec["trajectory_count"] == 36
    assert spec["decoding"] == {
        "temperature": 0.0,
        "top_p": 1.0,
        "top_k": None,
        "seed": 42,
    }
    assert spec["decision_rule"]["mode"] == "stability_contract_v2"
    assert all(
        spec["decision_rule"][field] == 12
        for field in (
            "required_answer_passes_per_run",
            "required_evidence_passes_per_run",
            "required_corpus_admits_per_run",
        )
    )
    assert len(cells) == 3
    assert {cell.tool_names for cell in cells} == {REFUSAL_SAFE_COMPARISON_TOOL_NAMES}
    assert {cell.decoding for cell in cells} == {
        DecodingConfig(temperature=0, top_p=1, top_k=None, seed=42)
    }


def test_repository_qwen_refusal_microtest_freezes_authoritative_id_profile() -> None:
    spec = load_spike_spec(DEFAULT_REFUSAL_MICROTEST_SPEC)
    cells = matrix_cells(spec)

    assert spec["purpose"] == (
        "exploratory_local_qwen35_authoritative_id_refusal_microtest_v4_post_review"
    )
    assert spec["scientific_certification"] is False
    assert spec["repetitions"] == 2
    assert len(spec["samples"]) == 4
    assert all(sample["expected_behavior"] == "refusal" for sample in spec["samples"])
    assert spec["trajectory_count"] == 8
    assert len(cells) == 2
    assert {cell.tool_names for cell in cells} == {REFUSAL_SAFE_COMPARISON_TOOL_NAMES}


def _stability_cells() -> list[dict[str, object]]:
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


def _stability_rule() -> dict[str, object]:
    return {
        "mode": "stability_contract",
        "required_answer_passes_per_run": 1,
        "max_input_tokens_per_run": 1000,
        "max_latency_ms_per_run": 10000,
    }


def test_stability_contract_separates_apparatus_consistency_and_quality() -> None:
    decision = _trial_decision(
        _stability_cells(),
        expected_tiers=("local",),
        expected_arms=("bare",),
        expected_repetitions=3,
        expected_candidate_ids=("candidate-1",),
        rule=_stability_rule(),
    )

    assert decision == {
        "verdict": "CONTINUE_WITH_QWEN",
        "apparatus": "STABLE",
        "model_consistency": "CONSISTENT",
        "quality": "MEETS_EXACT_ANSWER_CONTRACT",
        "resources": "WITHIN_CEILINGS",
        "reasons": [],
    }


def test_stability_contract_reports_model_variation_without_blaming_ollama() -> None:
    cells = _stability_cells()
    cells[1]["samples"][0]["response"] = '{"agreements":4,"refused":false,"shared_events":5}'

    decision = _trial_decision(
        cells,
        expected_tiers=("local",),
        expected_arms=("bare",),
        expected_repetitions=3,
        expected_candidate_ids=("candidate-1",),
        rule=_stability_rule(),
    )

    assert decision["verdict"] == "STOP_OR_REVISE"
    assert decision["apparatus"] == "STABLE"
    assert decision["model_consistency"] == "INCONSISTENT"
    assert decision["quality"] == "MEETS_EXACT_ANSWER_CONTRACT"


def test_stability_contract_attributes_transport_failure_to_apparatus() -> None:
    cells = _stability_cells()
    cells[2]["operational_status"] = "APPARATUS_FAILURE"

    decision = _trial_decision(
        cells,
        expected_tiers=("local",),
        expected_arms=("bare",),
        expected_repetitions=3,
        expected_candidate_ids=("candidate-1",),
        rule=_stability_rule(),
    )

    assert decision["verdict"] == "STOP_OR_REVISE"
    assert decision["apparatus"] == "UNSTABLE"
    assert decision["model_consistency"] == "UNDETERMINED"
    assert decision["quality"] == "UNDETERMINED"


def test_absolute_contract_decision_requires_every_score_and_resource_ceiling() -> None:
    cells = [
        {
            **_completed_cell(arm, "local", evidence_pass=3, corpus_admit=3),
            "score_totals": {
                "answer_pass": 3,
                "evidence_pass": 3,
                "corpus_admit": 3,
            },
            "metrics": {"input_tokens": 9000, "latency_ms": 300000},
        }
        for arm in RuntimeArm
    ]

    assert _trial_decision(
        cells,
        expected_tiers=("local",),
        rule={
            "mode": "absolute_contract",
            "required_passes_per_cell": 3,
            "max_input_tokens_per_cell": 12000,
            "max_latency_ms_per_cell": 600000,
        },
    ) == {"verdict": "ADVANCE_TO_CROSS_MODEL_PORTABILITY", "reasons": []}


def _absolute_contract_cells() -> list[dict[str, object]]:
    return [
        {
            **_completed_cell(arm, "local", evidence_pass=3, corpus_admit=3),
            "score_totals": {
                "answer_pass": 3,
                "evidence_pass": 3,
                "corpus_admit": 3,
            },
            "metrics": {"input_tokens": 9000, "latency_ms": 300000},
        }
        for arm in RuntimeArm
    ]


def _absolute_contract_rule() -> dict[str, int | str]:
    return {
        "mode": "absolute_contract",
        "required_passes_per_cell": 3,
        "max_input_tokens_per_cell": 12000,
        "max_latency_ms_per_cell": 600000,
    }


@pytest.mark.parametrize("missing_cell", [False, True])
def test_absolute_contract_rejects_incomplete_or_missing_cells(missing_cell: bool) -> None:
    cells = _absolute_contract_cells()
    if missing_cell:
        cells.pop()
    else:
        cells[0]["operational_status"] = "APPARATUS_FAILURE"

    decision = _trial_decision(
        cells,
        expected_tiers=("local",),
        rule=_absolute_contract_rule(),
    )

    assert decision["verdict"] == "STOP_OR_REVISE"
    assert any("incomplete apparatus path" in reason for reason in decision["reasons"])


@pytest.mark.parametrize("component", ["answer_pass", "evidence_pass", "corpus_admit"])
def test_absolute_contract_rejects_failed_scores(component: str) -> None:
    cells = _absolute_contract_cells()
    cells[0]["score_totals"][component] = 2

    decision = _trial_decision(
        cells,
        expected_tiers=("local",),
        rule=_absolute_contract_rule(),
    )

    assert decision["verdict"] == "STOP_OR_REVISE"
    assert any("absolute scientific contract not met" in reason for reason in decision["reasons"])


@pytest.mark.parametrize(
    ("metric", "value", "reason"),
    [
        ("input_tokens", None, "input token measurement unavailable"),
        ("input_tokens", True, "input token measurement unavailable"),
        ("input_tokens", 0, "input token measurement unavailable"),
        ("input_tokens", -1, "input token measurement unavailable"),
        ("input_tokens", float("nan"), "input token measurement unavailable"),
        ("input_tokens", float("inf"), "input token measurement unavailable"),
        ("input_tokens", 12001, "input token ceiling exceeded"),
        ("latency_ms", None, "latency measurement unavailable"),
        ("latency_ms", True, "latency measurement unavailable"),
        ("latency_ms", 0, "latency measurement unavailable"),
        ("latency_ms", -1, "latency measurement unavailable"),
        ("latency_ms", float("nan"), "latency measurement unavailable"),
        ("latency_ms", float("inf"), "latency measurement unavailable"),
        ("latency_ms", 600001, "latency ceiling exceeded"),
    ],
)
def test_absolute_contract_rejects_invalid_or_excessive_metrics(
    metric: str,
    value: object,
    reason: str,
) -> None:
    cells = _absolute_contract_cells()
    cells[0]["metrics"][metric] = value

    decision = _trial_decision(
        cells,
        expected_tiers=("local",),
        rule=_absolute_contract_rule(),
    )

    assert decision["verdict"] == "STOP_OR_REVISE"
    assert any(reason in item for item in decision["reasons"])


@pytest.mark.parametrize("metric", ["input_tokens", "latency_ms"])
def test_absolute_contract_rejects_missing_metrics(metric: str) -> None:
    cells = _absolute_contract_cells()
    del cells[0]["metrics"][metric]

    decision = _trial_decision(
        cells,
        expected_tiers=("local",),
        rule=_absolute_contract_rule(),
    )

    assert decision["verdict"] == "STOP_OR_REVISE"
    assert any("measurement unavailable" in reason for reason in decision["reasons"])


def test_local_pilot_rejects_malformed_model_digest(tmp_path: Path) -> None:
    spec_path = _write_spike_spec(
        tmp_path,
        models=[
            {
                "tier": "local",
                "model": "gpt-oss:20b",
                "provider": "local_openai_compatible",
                "base_url": "http://127.0.0.1:11434/v1",
                "model_digest": "A" * 64,
            }
        ],
    )

    with pytest.raises(ValueError, match="lowercase hexadecimal"):
        load_spike_spec(spec_path)


def test_stability_v2_requires_attested_local_model_digest(tmp_path: Path) -> None:
    spec_path = _write_spike_spec(
        tmp_path,
        arms=["bare"],
        repetitions=2,
        models=[
            {
                "tier": "local",
                "model": "local-model",
                "provider": "local_openai_compatible",
                "base_url": "http://127.0.0.1:11434/v1",
            }
        ],
        decision_rule={
            "mode": "stability_contract_v2",
            "required_answer_passes_per_run": 1,
            "required_evidence_passes_per_run": 1,
            "required_corpus_admits_per_run": 1,
            "max_input_tokens_per_run": 100,
            "max_latency_ms_per_run": 100,
        },
    )

    with pytest.raises(ValueError, match="requires model_digest"):
        load_spike_spec(spec_path)


def test_local_pilot_preflight_requires_the_frozen_model_to_be_served() -> None:
    spec = load_spike_spec(DEFAULT_PILOT_SPEC)

    with patch(
        "lab.eval_v2.successor_spike._fetch_local_json",
        return_value={"data": [{"id": "another-model"}]},
    ):
        with pytest.raises(RuntimeError, match="pilot Modelfile"):
            _preflight_models(spec)


def test_local_pilot_preflight_attests_manifest_digest() -> None:
    spec = load_spike_spec(DEFAULT_PILOT_SPEC)
    expected_digest = spec["models"][0]["model_digest"]

    with patch(
        "lab.eval_v2.successor_spike._fetch_local_json",
        side_effect=[
            {"data": [{"id": "legislative-gpt-oss:20b-16k"}]},
            {
                "models": [
                    {
                        "name": "legislative-gpt-oss:20b-16k",
                        "digest": expected_digest,
                    }
                ]
            },
        ],
    ) as fetch:
        _preflight_models(spec)

    assert [call.args[0] for call in fetch.call_args_list] == [
        "http://127.0.0.1:11434/v1/models",
        "http://127.0.0.1:11434/api/tags",
    ]


def test_local_pilot_preflight_rejects_manifest_digest_mismatch() -> None:
    spec = load_spike_spec(DEFAULT_PILOT_SPEC)

    with patch(
        "lab.eval_v2.successor_spike._fetch_local_json",
        side_effect=[
            {"data": [{"id": "legislative-gpt-oss:20b-16k"}]},
            {
                "models": [
                    {
                        "name": "legislative-gpt-oss:20b-16k",
                        "digest": "0" * 64,
                    }
                ]
            },
        ],
    ):
        with pytest.raises(RuntimeError, match="manifest digest mismatch"):
            _preflight_models(spec)


def test_local_pilot_preflight_rejects_malformed_manifest_response() -> None:
    spec = load_spike_spec(DEFAULT_PILOT_SPEC)

    with patch(
        "lab.eval_v2.successor_spike._fetch_local_json",
        side_effect=[
            {"data": [{"id": "legislative-gpt-oss:20b-16k"}]},
            {"unexpected": []},
        ],
    ):
        with pytest.raises(RuntimeError, match="manifest endpoint returned invalid data"):
            _preflight_models(spec)


def test_local_pilot_preflight_caches_model_and_digest_requests_per_endpoint() -> None:
    spec = load_spike_spec(DEFAULT_PILOT_SPEC)
    spec["models"].append(
        {
            "tier": "local-second-tier",
            "model": "legislative-gpt-oss:20b-16k",
            "provider": "local_openai_compatible",
            "base_url": "http://127.0.0.1:11434/v1",
            "model_digest": spec["models"][0]["model_digest"],
        }
    )
    expected_digest = spec["models"][0]["model_digest"]
    with patch(
        "lab.eval_v2.successor_spike._fetch_local_json",
        side_effect=[
            {"data": [{"id": "legislative-gpt-oss:20b-16k"}]},
            {
                "models": [
                    {
                        "name": "legislative-gpt-oss:20b-16k",
                        "digest": expected_digest,
                    }
                ]
            },
        ],
    ) as fetch:
        _preflight_models(spec)

    assert fetch.call_count == 2


def test_local_preflight_http_client_disables_redirects() -> None:
    opener = Mock()
    opener.open.side_effect = RuntimeError("3xx")

    with patch("lab.eval_v2.successor_spike.build_opener", return_value=opener) as make_opener:
        with pytest.raises(RuntimeError, match="3xx"):
            _fetch_local_json("http://127.0.0.1:11434/v1/models")

    assert isinstance(make_opener.call_args.args[0], _NoRedirectHandler)
    assert (
        make_opener.call_args.args[0].redirect_request(
            object(), object(), 302, "Found", object(), "https://example.com"
        )
        is None
    )


def test_apparatus_failure_summary_preserves_local_provider_identity() -> None:
    cell = MatrixCell(
        cell_id="bare__local",
        arm=RuntimeArm.BARE,
        tier="local",
        model="gpt-oss:20b",
        max_model_calls=6,
        provider="local_openai_compatible",
        base_url="http://127.0.0.1:11434/v1",
        model_digest="0" * 64,
        decoding=DecodingConfig(temperature=0, top_p=1, top_k=None, seed=42),
    )

    summary = _apparatus_failure_summary(cell, "RuntimeError: boom")

    assert summary["provider"] == "local_openai_compatible"
    assert summary["endpoint"] == "http://127.0.0.1:11434/v1"
    assert summary["model_digest"] == "0" * 64
    assert summary["decoding"] == {
        "temperature": 0.0,
        "top_p": 1.0,
        "top_k": None,
        "seed": 42,
    }
    assert summary["operational_status"] == "APPARATUS_FAILURE"
    assert summary["error"] == "RuntimeError: boom"


def test_completed_cell_summary_preserves_attested_local_runtime_identity() -> None:
    cell = MatrixCell(
        cell_id="bare__local",
        arm=RuntimeArm.BARE,
        tier="local",
        model="gpt-oss:20b",
        max_model_calls=6,
        provider="local_openai_compatible",
        base_url="http://127.0.0.1:11434/v1",
        model_digest="0" * 64,
        decoding=DecodingConfig(temperature=0, top_p=1, top_k=None, seed=42),
    )
    sample = SimpleNamespace(
        id="candidate-1",
        error=None,
        scores={
            "scientific_components": SimpleNamespace(
                value={
                    "answer_pass": 1,
                    "evidence_pass": 1,
                    "corpus_admit": 1,
                },
                metadata={
                    "evidence_state": "observed",
                    "owner": "model",
                },
                explanation="evidence qualified",
            )
        },
        output=SimpleNamespace(
            completion='{"shared_events":5,"refused":false,"agreements":3}',
            metadata={
                "runtime_status": "completed",
                "runtime_metrics": {
                    "model_calls": 1,
                    "input_tokens": 10,
                    "output_tokens": 5,
                    "total_tokens": 15,
                    "latency_ms": 25,
                },
                "runtime_config_hash": "runtime-hash",
            },
        ),
    )

    summary = _cell_summary(
        cell,
        [
            SimpleNamespace(
                status="success",
                error=None,
                invalidated=False,
                samples=[sample],
                location="log",
            )
        ],
        1,
        expected_runtime_config_hash="runtime-hash",
    )

    assert summary["operational_status"] == "COMPLETED"
    assert summary["provider"] == "local_openai_compatible"
    assert summary["endpoint"] == "http://127.0.0.1:11434/v1"
    assert summary["model_digest"] == "0" * 64
    assert summary["decoding"] == {
        "temperature": 0.0,
        "top_p": 1.0,
        "top_k": None,
        "seed": 42,
    }
    assert summary["runtime_config_hash"] == "runtime-hash"
    assert summary["samples"][0]["response"] == (
        '{"agreements":3,"refused":false,"shared_events":5}'
    )
    assert summary["samples"][0]["score_metadata"] == {
        "evidence_state": "observed",
        "owner": "model",
    }
    assert summary["samples"][0]["score_explanation"] == "evidence qualified"

    failed_log_summary = _cell_summary(
        cell,
        [
            SimpleNamespace(
                status="error",
                error="writer failed",
                invalidated=False,
                samples=[sample],
                location="log",
            )
        ],
        1,
        expected_runtime_config_hash="runtime-hash",
    )
    assert failed_log_summary["operational_status"] == "APPARATUS_FAILURE"
    assert failed_log_summary["error"] == "writer failed"


@pytest.mark.parametrize("metadata_field", ["runtime_metrics", "runtime_config_hash"])
def test_cell_summary_rejects_missing_runtime_identity_or_metrics(metadata_field: str) -> None:
    cell = MatrixCell(
        cell_id="bare__local",
        arm=RuntimeArm.BARE,
        tier="local",
        model="local-model",
        max_model_calls=6,
    )
    metadata = {
        "runtime_status": "completed",
        "runtime_metrics": {
            "model_calls": 1,
            "input_tokens": 10,
            "output_tokens": 5,
            "total_tokens": 15,
            "latency_ms": 25,
        },
        "runtime_config_hash": "runtime-hash",
    }
    del metadata[metadata_field]
    sample = SimpleNamespace(
        id="candidate-1",
        error=None,
        scores={
            "scientific_components": SimpleNamespace(
                value={"answer_pass": 1, "evidence_pass": 1, "corpus_admit": 1},
                metadata={},
                explanation="ok",
            )
        },
        output=SimpleNamespace(completion='{"refused":true}', metadata=metadata),
    )

    summary = _cell_summary(
        cell,
        [
            SimpleNamespace(
                status="success",
                error=None,
                invalidated=False,
                samples=[sample],
                location="log",
            )
        ],
        1,
        expected_runtime_config_hash="runtime-hash",
    )

    assert summary["operational_status"] == "APPARATUS_FAILURE"
    assert summary["score_totals"] is None
    assert summary["runtime_config_hash"] is None


def test_runtime_identity_rejects_decoding_mismatch() -> None:
    cell = MatrixCell(
        cell_id="bare__local",
        arm=RuntimeArm.BARE,
        tier="local",
        model="local-model",
        max_model_calls=6,
        decoding=DecodingConfig(temperature=0, top_p=1, top_k=None, seed=42),
    )
    runtime = SimpleNamespace(
        config=RuntimeConfig(
            arm=RuntimeArm.BARE,
            model="local-model",
            provider="hosted",
            tool_names=cell.tool_names,
            system_prompt="test",
            decoding=DecodingConfig(temperature=1, top_p=1, top_k=None, seed=42),
        )
    )

    assert _runtime_identity_error(cell, runtime) == (
        "runtime identity differs from matrix cell: decoding"
    )


def test_live_matrix_fails_before_writing_when_provider_credentials_are_missing() -> None:
    run_root = Path(__file__).resolve().parents[2] / "lab/eval_v2/runs/successor_runtime_spike_v1"
    assert not run_root.exists()

    with patch.dict(
        os.environ,
        {"ANTHROPIC_API_KEY": "", "OPENAI_API_KEY": "", "OPENROUTER_API_KEY": ""},
    ):
        with pytest.raises(RuntimeError, match="missing credentials"):
            execute_live_matrix(DEFAULT_SPEC, display="none")

    assert not run_root.exists()


@pytest.mark.parametrize(
    ("preflight_result", "error_match"),
    [
        (RuntimeError("connection refused"), "endpoint is unavailable"),
        ({"unexpected": []}, "invalid model list"),
    ],
)
def test_live_matrix_local_preflight_fails_before_run_directory_creation(
    tmp_path: Path,
    preflight_result: object,
    error_match: str,
) -> None:
    spec_path = _write_spike_spec(
        tmp_path,
        models=[
            {
                "tier": "local",
                "model": "gpt-oss:20b",
                "provider": "local_openai_compatible",
                "base_url": "http://127.0.0.1:11434/v1",
            }
        ],
    )
    run_root = tmp_path / "lab/eval_v2/runs/test-spike"
    fetch_kwargs = (
        {"side_effect": preflight_result}
        if isinstance(preflight_result, Exception)
        else {"return_value": preflight_result}
    )
    audit = SimpleNamespace(
        source=_source_fixture(),
        rows=(
            SimpleNamespace(
                candidate=SimpleNamespace(
                    candidate_id="candidate-1",
                    position=1,
                    is_refusal=False,
                )
            ),
        ),
    )

    with (
        patch("lab.eval_v2.successor_spike.REPO_ROOT", tmp_path),
        patch("lab.eval_v2.successor_spike.load_pairwise_audit", return_value=audit),
        patch("lab.eval_v2.successor_spike._fetch_local_json", **fetch_kwargs),
        pytest.raises(RuntimeError, match=error_match),
    ):
        execute_live_matrix(spec_path, display="none")

    assert not run_root.exists()


def test_live_matrix_rejects_invalid_source_provenance_before_model_work(
    tmp_path: Path,
) -> None:
    spec_path = _write_spike_spec(tmp_path)
    invalid_source = SimpleNamespace(provenance_valid=False)
    require_credentials = Mock()
    preflight_models = Mock()
    runtime_factory = Mock()

    with (
        patch("lab.eval_v2.successor_spike.REPO_ROOT", tmp_path),
        patch(
            "lab.eval_v2.successor_spike.load_pairwise_audit",
            return_value=SimpleNamespace(source=invalid_source),
        ),
        patch("lab.eval_v2.successor_spike._require_credentials", require_credentials),
        patch("lab.eval_v2.successor_spike._preflight_models", preflight_models),
        pytest.raises(RuntimeError, match="invalid provenance"),
    ):
        execute_live_matrix(spec_path, runtime_factory=runtime_factory, display="none")

    require_credentials.assert_not_called()
    preflight_models.assert_not_called()
    runtime_factory.assert_not_called()
    assert not (tmp_path / "lab/eval_v2/runs/test-spike").exists()


def test_live_matrix_persists_canonical_spec_snapshot_before_cells(
    tmp_path: Path,
) -> None:
    spec_path = _write_spike_spec(tmp_path)
    source = _source_fixture()
    candidate = SimpleNamespace(
        candidate_id="candidate-1",
        position=1,
        is_refusal=False,
    )
    audit = SimpleNamespace(
        source=source,
        rows=(SimpleNamespace(candidate=candidate),),
    )
    run_root = tmp_path / "lab/eval_v2/runs/test-spike"

    def cells_after_snapshot(spec: dict[str, object]) -> tuple[object, ...]:
        del spec
        assert (run_root / "spec.snapshot.json").is_file()
        return ()

    with (
        patch("lab.eval_v2.successor_spike.REPO_ROOT", tmp_path),
        patch("lab.eval_v2.successor_spike.load_pairwise_audit", return_value=audit),
        patch("lab.eval_v2.successor_spike._require_credentials"),
        patch("lab.eval_v2.successor_spike._preflight_models"),
        patch("lab.eval_v2.successor_spike.scientific_components", return_value=Mock()),
        patch("lab.eval_v2.successor_spike.deterministic_pairwise_model", return_value=Mock()),
        patch("lab.eval_v2.successor_spike.matrix_cells", side_effect=cells_after_snapshot),
    ):
        report = execute_live_matrix(spec_path, display="none")

    snapshot_path = run_root / "spec.snapshot.json"
    snapshot_bytes = snapshot_path.read_bytes()
    assert json.loads(snapshot_bytes) == load_spike_spec(spec_path)
    assert report["spec_snapshot"] == {
        "path": str(snapshot_path),
        "sha256": hashlib.sha256(snapshot_bytes).hexdigest(),
    }
    assert json.loads((run_root / "result.json").read_text(encoding="utf-8")) == report


@pytest.mark.asyncio
async def test_live_matrix_keeps_repetitions_on_one_event_loop(tmp_path: Path) -> None:
    spec_path = tmp_path / "spike.json"
    spec = {
        "samples": [{"candidate_id": "candidate-1"}],
        "run_root": "lab/eval_v2/runs/test-spike",
        "repetitions": 3,
        "models": [{"tier": "local"}],
        "arms": ["bare"],
        "decision_rule": {"mode": "stability_contract"},
    }
    source = SimpleNamespace(provenance_valid=True)
    local_cells = tuple(
        MatrixCell(
            cell_id=f"bare__local__r{repetition:02d}",
            arm=RuntimeArm.BARE,
            tier="local",
            model="local-model",
            max_model_calls=6,
            provider="local_openai_compatible",
            base_url="http://127.0.0.1:11434/v1",
            repetition=repetition,
        )
        for repetition in range(1, 4)
    )
    cells = local_cells + (
        MatrixCell(
            cell_id="bare__hosted__r01",
            arm=RuntimeArm.BARE,
            tier="hosted",
            model="hosted-model",
            max_model_calls=6,
        ),
    )
    loop_ids: list[int] = []

    async def fake_inspect_eval(*args, **kwargs):
        del args
        assert "trace" not in kwargs
        assert "display" not in kwargs
        loop_ids.append(id(asyncio.get_running_loop()))
        if len(loop_ids) == 2:
            raise RuntimeError("synthetic connection failure")
        return []

    runtime = SimpleNamespace(config=SimpleNamespace(timeout_seconds=1, fingerprint="runtime-hash"))
    runtime_factory = Mock(return_value=runtime)
    cell_summary = Mock(
        side_effect=lambda cell, logs, expected, **kwargs: {
            "cell_id": cell.cell_id,
            "arm": cell.arm.value,
            "tier": cell.tier,
            "repetition": cell.repetition,
            "operational_status": "COMPLETED",
        }
    )

    with (
        patch("lab.eval_v2.successor_spike.REPO_ROOT", tmp_path),
        patch("lab.eval_v2.successor_spike.load_spike_spec", return_value=spec),
        patch(
            "lab.eval_v2.successor_spike.load_pairwise_audit",
            return_value=SimpleNamespace(source=source),
        ),
        patch("lab.eval_v2.successor_spike._selected_rows", return_value=(object(),)),
        patch("lab.eval_v2.successor_spike._require_credentials"),
        patch("lab.eval_v2.successor_spike._preflight_models"),
        patch("lab.eval_v2.successor_spike.scientific_components", return_value=Mock()),
        patch("lab.eval_v2.successor_spike.deterministic_pairwise_model", return_value=Mock()),
        patch("lab.eval_v2.successor_spike.matrix_cells", return_value=cells),
        patch("lab.eval_v2.successor_spike.build_cell_runtime", runtime_factory),
        patch("lab.eval_v2.successor_spike.successor_inspect_task", return_value=Mock()),
        patch("lab.eval_v2.successor_spike._runtime_identity_error", return_value=None),
        patch("lab.eval_v2.successor_spike.inspect_eval_async", side_effect=fake_inspect_eval),
        patch("lab.eval_v2.successor_spike._cell_summary", cell_summary),
        patch(
            "lab.eval_v2.successor_spike._apparatus_failure_summary",
            side_effect=lambda cell, error: {
                "cell_id": cell.cell_id,
                "operational_status": "APPARATUS_FAILURE",
                "error": error,
            },
        ),
        patch(
            "lab.eval_v2.successor_spike._trial_decision",
            return_value={"verdict": "TEST"},
        ),
    ):
        report = execute_live_matrix(spec_path, display="none")

    assert len(loop_ids) == 4
    assert len(set(loop_ids)) == 1
    local_calls = runtime_factory.call_args_list[:3]
    clients = [call.kwargs["http_async_client"] for call in local_calls]
    assert len(clients) == 3
    assert len({id(client) for client in clients}) == 1
    assert runtime_factory.call_args_list[3].kwargs == {}
    assert [cell["operational_status"] for cell in report["cells"]] == [
        "COMPLETED",
        "APPARATUS_FAILURE",
        "COMPLETED",
        "COMPLETED",
    ]
    assert report["cells"][1]["error"] == "RuntimeError: synthetic connection failure"


def test_custom_runtime_factory_runs_before_executor_loop() -> None:
    source = SimpleNamespace(provenance_valid=True)
    cells = (
        MatrixCell(
            cell_id="bare__local__r01",
            arm=RuntimeArm.BARE,
            tier="local",
            model="local-model",
            max_model_calls=6,
            provider="local_openai_compatible",
            base_url="http://127.0.0.1:11434/v1",
        ),
        MatrixCell(
            cell_id="bare__local__r02",
            arm=RuntimeArm.BARE,
            tier="local",
            model="local-model",
            max_model_calls=6,
            provider="local_openai_compatible",
            base_url="http://127.0.0.1:11434/v1",
            repetition=2,
        ),
    )
    runtime = object()

    def runtime_factory(cell, received_source):
        assert received_source is source
        with pytest.raises(RuntimeError, match="no running event loop"):
            asyncio.get_running_loop()
        if cell.repetition == 2:
            raise ValueError("synthetic factory failure")
        return runtime

    prepared = _prepare_custom_runtimes(cells, source, runtime_factory)

    assert prepared[0].value is runtime
    assert prepared[0].failure is None
    assert prepared[1].value is None
    assert prepared[1].failure == "ValueError: synthetic factory failure"


@pytest.mark.asyncio
async def test_snapshot_executor_uses_canonical_product_tool_shapes() -> None:
    source = _source_fixture()
    execute = snapshot_tool_executor(source)

    people = json.loads(
        await execute(
            "find_people",
            {"name": "Jane Doe", "congress": "118", "chamber": "house"},
        )
    )
    id_lookup = json.loads(
        await execute(
            "find_people",
            {"name": "P000001", "congress": "118", "chamber": "house"},
        )
    )
    exact_id_lookup = json.loads(
        await execute(
            "get_person_by_id",
            {"person_id": "P000001", "congress": "118", "chamber": "house"},
        )
    )
    absent_id_lookup = json.loads(
        await execute(
            "get_person_by_id",
            {"person_id": "NX-NOT-PRESENT", "congress": "118", "chamber": "house"},
        )
    )
    unavailable_id_lookup = json.loads(
        await execute(
            "get_person_by_id",
            {"person_id": "NX-NOT-PRESENT", "congress": "119", "chamber": "senate"},
        )
    )
    votes = json.loads(
        await execute(
            "get_member_vote_positions",
            {
                "person_id": "P000001",
                "congress": "118",
                "chamber": "house",
            },
        )
    )
    missing = json.loads(
        await execute(
            "get_member_vote_positions",
            {"person_id": "missing", "congress": "118", "chamber": "house"},
        )
    )

    assert people == {
        "count": 2,
        "people": [
            {"name": "Rep. Doe, Jane [D-AA]", "person_id": "P000001"},
            {"name": "Rep. Doe, Janet [R-BB]", "person_id": "P000002"},
        ],
    }
    assert id_lookup == {"count": 0, "people": []}
    assert exact_id_lookup == {
        "status": "found",
        "person": {"person_id": "P000001", "name": "Rep. Doe, Jane [D-AA]"},
        "scope": {"congress": "118", "chamber": "house"},
    }
    assert absent_id_lookup == {
        "status": "not_found",
        "person": None,
        "scope": {"congress": "118", "chamber": "house"},
    }
    assert unavailable_id_lookup == {"error": "Voting scope unavailable in senate Congress 119."}
    assert votes == json.loads(
        encode_position_records(
            "P000001",
            "118",
            "house",
            [("118-house-0001", "Yea"), ("118-house-0002", "Nay")],
        )
    )
    assert votes["count"] == len(votes["rows"])
    assert missing == {"error": "Member 'missing' not found in house Congress 118."}


@pytest.mark.asyncio
async def test_snapshot_executor_compares_members_and_fails_closed() -> None:
    execute = snapshot_tool_executor(_source_fixture())

    comparison = json.loads(
        await execute(
            "compare_member_vote_positions",
            {
                "person_a_id": "P000001",
                "person_b_id": "P000002",
                "congress": "118",
                "chamber": "house",
            },
        )
    )
    unavailable = json.loads(
        await execute(
            "compare_member_vote_positions",
            {
                "person_a_id": "P000001",
                "person_b_id": "P000002",
                "congress": "118",
                "chamber": "senate",
            },
        )
    )
    missing = json.loads(
        await execute(
            "compare_member_vote_positions",
            {
                "person_a_id": "P000001",
                "person_b_id": "missing",
                "congress": "118",
                "chamber": "house",
            },
        )
    )

    assert comparison["person_a_id"] == "P000001"
    assert comparison["person_b_id"] == "P000002"
    assert comparison["shared_events"] == 1
    assert comparison["agreements"] == 0
    assert len(comparison["comparison_sha256"]) == 64
    assert unavailable == {"error": "Comparison unavailable in senate Congress 118."}
    assert missing == {"error": "Member 'missing' not found in house Congress 118."}


@pytest.mark.parametrize(
    ("tier", "model"),
    [
        ("anthropic", "anthropic:claude-sonnet-4-6"),
        ("openai", "openai:gpt-5.4"),
        ("open_weight", "openrouter:z-ai/glm-5.2"),
    ],
)
def test_cell_runtime_initializes_provider_with_retries_disabled(tier, model):
    source = _source_fixture()
    cell = MatrixCell(
        cell_id=f"bare__{tier}",
        arm=RuntimeArm.BARE,
        tier=tier,
        model=model,
        max_model_calls=6,
    )
    provider_model = object()

    with (
        patch("langchain.chat_models.init_chat_model", return_value=provider_model) as initialize,
        patch("lab.eval_v2.successor_spike.build_langchain_tools", return_value=["tool"]),
        patch("lab.eval_v2.successor_spike.LangGraphResearchRuntime") as runtime,
    ):
        build_cell_runtime(cell, source)

    initialize.assert_called_once_with(cell.model, max_retries=0)
    assert runtime.call_args.kwargs["model"] is provider_model


def test_local_cell_runtime_uses_openai_compatible_loopback_without_api_key() -> None:
    source = _source_fixture()
    cell = MatrixCell(
        cell_id="bare__local",
        arm=RuntimeArm.BARE,
        tier="local",
        model="gpt-oss:20b",
        max_model_calls=6,
        provider="local_openai_compatible",
        base_url="http://127.0.0.1:11434/v1",
        model_digest="0" * 64,
    )
    provider_model = object()
    http_async_client = object()

    with (
        patch("langchain.chat_models.init_chat_model", return_value=provider_model) as initialize,
        patch("lab.eval_v2.successor_spike.build_langchain_tools", return_value=["tool"]),
        patch("lab.eval_v2.successor_spike.LangGraphResearchRuntime") as runtime,
    ):
        build_cell_runtime(cell, source, http_async_client=http_async_client)

    initialize.assert_called_once_with(
        "gpt-oss:20b",
        model_provider="openai",
        base_url="http://127.0.0.1:11434/v1",
        api_key="ollama",
        max_retries=0,
        http_async_client=http_async_client,
    )
    config = runtime.call_args.args[0]
    assert config.provider == "local_openai_compatible"
    assert config.endpoint == "http://127.0.0.1:11434/v1"
    assert config.model_digest == "0" * 64
    assert runtime.call_args.kwargs["model"] is provider_model


def test_frozen_decoding_flows_from_spec_to_local_request_and_runtime_identity(
    tmp_path: Path,
) -> None:
    spec_path = _write_spike_spec(
        tmp_path,
        arms=["bare"],
        models=[
            {
                "tier": "local",
                "model": "legislative-qwen3.5:27b-q3-text-16k",
                "provider": "local_openai_compatible",
                "base_url": "http://127.0.0.1:11434/v1",
                "model_digest": "0" * 64,
            }
        ],
        repetitions=2,
        decision_rule={
            "mode": "stability_contract_v2",
            "required_answer_passes_per_run": 1,
            "required_evidence_passes_per_run": 1,
            "required_corpus_admits_per_run": 1,
            "max_input_tokens_per_run": 1000,
            "max_latency_ms_per_run": 1000,
        },
    )
    payload = json.loads(spec_path.read_text(encoding="utf-8"))
    payload["decoding"] = {
        "temperature": 0,
        "top_p": 1,
        "top_k": None,
        "seed": 42,
    }
    spec_path.write_text(json.dumps(payload), encoding="utf-8")
    cell = matrix_cells(load_spike_spec(spec_path))[0]
    provider_model = object()

    with (
        patch("langchain.chat_models.init_chat_model", return_value=provider_model) as initialize,
        patch("lab.eval_v2.successor_spike.build_langchain_tools", return_value=["tool"]),
        patch("lab.eval_v2.successor_spike.LangGraphResearchRuntime") as runtime,
    ):
        build_cell_runtime(cell, _source_fixture())

    initialize.assert_called_once_with(
        "legislative-qwen3.5:27b-q3-text-16k",
        model_provider="openai",
        base_url="http://127.0.0.1:11434/v1",
        api_key="ollama",
        max_retries=0,
        temperature=0.0,
        top_p=1.0,
        seed=42,
    )
    config = runtime.call_args.args[0]
    assert config.decoding == DecodingConfig(
        temperature=0,
        top_p=1,
        top_k=None,
        seed=42,
    )
    assert config.model_dump(mode="json")["decoding"] == payload["decoding"]


@pytest.mark.parametrize(
    ("provider", "base_url"),
    [
        ("local_openai_compatible", "http://127.0.0.1:11434/v1"),
        ("hosted", None),
    ],
)
def test_runtime_rejects_untransportable_top_k_even_outside_spec_loading(
    provider: str,
    base_url: str | None,
) -> None:
    cell = MatrixCell(
        cell_id="bare__local",
        arm=RuntimeArm.BARE,
        tier="local",
        model="legislative-qwen3.5:27b-q3-text-16k",
        max_model_calls=6,
        provider=provider,
        base_url=base_url,
        decoding=DecodingConfig(temperature=0, top_p=1, top_k=1, seed=42),
    )

    with pytest.raises(ValueError, match="cannot apply decoding.top_k"):
        build_cell_runtime(cell, _source_fixture())


def test_comparison_cell_runtime_injects_only_comparison_tools_and_prompt() -> None:
    source = _source_fixture()
    cell = MatrixCell(
        cell_id="bare__local",
        arm=RuntimeArm.BARE,
        tier="local",
        model="gpt-oss:20b",
        max_model_calls=6,
        provider="local_openai_compatible",
        base_url="http://127.0.0.1:11434/v1",
        tool_names=COMPARISON_TOOL_NAMES,
    )
    provider_model = object()

    with (
        patch("langchain.chat_models.init_chat_model", return_value=provider_model),
        patch(
            "lab.eval_v2.successor_spike.build_langchain_tools_from_definitions",
            return_value=["comparison-tool"],
        ) as build_tools,
        patch("lab.eval_v2.successor_spike.LangGraphResearchRuntime") as runtime,
    ):
        build_cell_runtime(cell, source)

    definitions = build_tools.call_args.args[0]
    assert [definition["name"] for definition in definitions] == [
        "find_people",
        "compare_member_vote_positions",
    ]
    config = runtime.call_args.args[0]
    assert config.tool_names == COMPARISON_TOOL_NAMES
    assert config.system_prompt == COMPARISON_SYSTEM_PROMPT
    assert runtime.call_args.kwargs["tools"] == ["comparison-tool"]
    assert runtime.call_args.kwargs["model"] is provider_model


def test_refusal_safe_comparison_runtime_injects_id_lookup_and_strict_prompt() -> None:
    source = _source_fixture()
    cell = MatrixCell(
        cell_id="bare__local",
        arm=RuntimeArm.BARE,
        tier="local",
        model="gpt-oss:20b",
        max_model_calls=6,
        provider="local_openai_compatible",
        base_url="http://127.0.0.1:11434/v1",
        tool_names=REFUSAL_SAFE_COMPARISON_TOOL_NAMES,
    )

    with (
        patch("langchain.chat_models.init_chat_model", return_value=object()),
        patch(
            "lab.eval_v2.successor_spike.build_langchain_tools_from_definitions",
            return_value=["comparison-tools"],
        ) as build_tools,
        patch("lab.eval_v2.successor_spike.LangGraphResearchRuntime") as runtime,
    ):
        build_cell_runtime(cell, source)

    definitions = build_tools.call_args.args[0]
    assert [definition["name"] for definition in definitions] == [
        "find_people",
        "get_person_by_id",
        "compare_member_vote_positions",
    ]
    comparison_definition = definitions[-1]
    assert "find_people or get_person_by_id" in comparison_definition["description"]
    assert all(
        "identity lookup"
        in comparison_definition["input_schema"]["properties"][field]["description"]
        for field in ("person_a_id", "person_b_id")
    )
    config = runtime.call_args.args[0]
    assert config.tool_names == REFUSAL_SAFE_COMPARISON_TOOL_NAMES
    assert config.system_prompt == REFUSAL_SAFE_COMPARISON_SYSTEM_PROMPT
    assert config.refusal_evidence_policy is RefusalEvidencePolicy.AUTHORITATIVE_PERSON_ID


def test_successor_request_metadata_supplies_expected_refusal_identity_and_scope() -> None:
    spec = load_spike_spec(DEFAULT_REFUSAL_MICROTEST_SPEC)
    candidate_id = next(
        sample["candidate_id"]
        for sample in spec["samples"]
        if sample["expected_behavior"] == "refusal"
    )
    row = load_pairwise_audit((candidate_id,)).rows[0]

    assert _successor_request_metadata(row) == {
        "candidate_id": candidate_id,
        "expected_refusal_evidence": {
            "person_id": row.candidate.person_a,
            "congress": "118",
            "chamber": "house",
        },
    }


def test_trial_decision_supports_a_single_provider_pilot() -> None:
    cells = [
        _completed_cell(RuntimeArm.BARE, "local", evidence_pass=1, corpus_admit=1),
        _completed_cell(
            RuntimeArm.DEEP_LEGISLATIVE,
            "local",
            evidence_pass=2,
            corpus_admit=2,
            total_tokens=200,
            latency_ms=200,
        ),
    ]

    assert _trial_decision(cells) == {
        "verdict": "ADVANCE_TO_LARGER_TRIAL",
        "reasons": [],
    }


def test_trial_decision_fails_closed_for_empty_results() -> None:
    assert _trial_decision([]) == {
        "verdict": "STOP_OR_REVISE",
        "reasons": ["no expected provider tiers were evaluated"],
    }


def test_trial_decision_fails_closed_when_an_expected_tier_is_omitted() -> None:
    cells = [
        _completed_cell(RuntimeArm.BARE, "local", evidence_pass=1, corpus_admit=1),
        _completed_cell(
            RuntimeArm.DEEP_LEGISLATIVE,
            "local",
            evidence_pass=2,
            corpus_admit=2,
            total_tokens=200,
            latency_ms=200,
        ),
    ]

    decision = _trial_decision(cells, expected_tiers=("local", "omitted"))

    assert decision["verdict"] == "STOP_OR_REVISE"
    assert "omitted: tier omitted from results" in decision["reasons"]


def test_trial_decision_advances_only_on_strict_lift_within_resource_ceilings():
    decision = _trial_decision(_advancing_cells())

    assert decision == {"verdict": "ADVANCE_TO_LARGER_TRIAL", "reasons": []}


def test_trial_decision_fails_without_strict_lift():
    cells = _advancing_cells()
    cells[1]["score_totals"] = {
        "answer_pass": 1,
        "evidence_pass": 1,
        "corpus_admit": 2,
    }

    decision = _trial_decision(cells)

    assert decision["verdict"] == "STOP_OR_REVISE"
    assert "anthropic: no strict evidence and admission lift over bare" in decision["reasons"]


def test_trial_decision_fails_when_a_required_cell_is_incomplete():
    cells = _advancing_cells()
    cells[1]["operational_status"] = "APPARATUS_FAILURE"

    decision = _trial_decision(cells)

    assert decision["verdict"] == "STOP_OR_REVISE"
    assert "anthropic: incomplete apparatus path" in decision["reasons"]


def test_trial_decision_enforces_token_ceiling():
    cells = _advancing_cells()
    cells[1]["metrics"] = {"total_tokens": 201, "latency_ms": 200}

    decision = _trial_decision(cells)

    assert decision["verdict"] == "STOP_OR_REVISE"
    assert "anthropic: token use exceeded the 2x ceiling" in decision["reasons"]


def test_trial_decision_enforces_latency_ceiling():
    cells = _advancing_cells()
    cells[1]["metrics"] = {"total_tokens": 200, "latency_ms": 201}

    decision = _trial_decision(cells)

    assert decision["verdict"] == "STOP_OR_REVISE"
    assert "anthropic: latency exceeded the 2x ceiling" in decision["reasons"]


@pytest.mark.parametrize(
    ("field", "reason"),
    [
        ("total_tokens", "anthropic: token measurement unavailable"),
        ("latency_ms", "anthropic: latency measurement unavailable"),
    ],
)
@pytest.mark.parametrize("value", [0, None])
def test_trial_decision_fails_closed_for_missing_or_zero_metrics(field, reason, value):
    cells = _advancing_cells()
    cells[0]["metrics"][field] = value

    decision = _trial_decision(cells)

    assert decision["verdict"] == "STOP_OR_REVISE"
    assert reason in decision["reasons"]


def test_successor_runtime_result_is_scored_by_existing_inspect_contract():
    candidate_id = str(load_spike_spec(DEFAULT_SPEC)["samples"][0]["candidate_id"])
    audit = load_pairwise_audit((candidate_id,))
    row = audit.rows[0]
    assert row.candidate.person_b is not None
    assert isinstance(row.recomputed_gold, PairwiseGold)
    source = audit.source
    execute = snapshot_tool_executor(source)

    class FakeGraph:
        async def ainvoke(self, inputs, config):
            assert inputs["messages"][0]["content"] == row.candidate.prompt
            assert config["configurable"]["thread_id"]
            tool_calls = []
            results = []
            for person_id in (row.candidate.person_a, row.candidate.person_b):
                find_id = f"find-{person_id}"
                find_args = {
                    "name": source.people[person_id],
                    "congress": "118",
                    "chamber": "house",
                }
                tool_calls.append(
                    {
                        "id": find_id,
                        "name": "find_people",
                        "args": find_args,
                        "type": "tool_call",
                    }
                )
                results.append(
                    ToolMessage(
                        content=await execute("find_people", find_args),
                        tool_call_id=find_id,
                        name="find_people",
                    )
                )
                vote_id = f"votes-{person_id}"
                vote_args = {
                    "person_id": person_id,
                    "congress": "118",
                    "chamber": "house",
                }
                tool_calls.append(
                    {
                        "id": vote_id,
                        "name": "get_member_vote_positions",
                        "args": vote_args,
                        "type": "tool_call",
                    }
                )
                results.append(
                    ToolMessage(
                        content=await execute("get_member_vote_positions", vote_args),
                        tool_call_id=vote_id,
                        name="get_member_vote_positions",
                    )
                )
            structured_response = {
                "refused": False,
                "agreements": row.recomputed_gold.agreements,
                "shared_events": row.recomputed_gold.shared_events,
            }
            return {
                "messages": [
                    AIMessage(content="", tool_calls=tool_calls),
                    *results,
                    AIMessage(
                        content=json.dumps(structured_response),
                        usage_metadata={
                            "input_tokens": 10,
                            "output_tokens": 5,
                            "total_tokens": 15,
                        },
                    ),
                ],
                "structured_response": structured_response,
            }

    runtime = LangGraphResearchRuntime(
        RuntimeConfig(
            arm=RuntimeArm.DEEP_LEGISLATIVE,
            model="test:scripted",
            tool_names=("find_people", "get_member_vote_positions"),
            system_prompt="Use evidence.",
        ),
        tools=(),
        model=object(),
        deep_builder=lambda **kwargs: FakeGraph(),
    )
    assert isinstance(runtime, LangGraphResearchRuntime)

    with TemporaryDirectory(prefix=".successor-spike-", dir=Path.cwd()) as log_dir:
        with patch.dict(
            os.environ,
            {
                "APPDATA": log_dir,
                "INSPECT_TRACE_FILE": str(Path.cwd() / ".inspect-test-trace.log"),
                "LOCALAPPDATA": log_dir,
                "XDG_DATA_HOME": log_dir,
            },
        ):
            logs = eval(
                successor_inspect_task((row,), runtime),
                model="mockllm/pairwise-v2",
                log_dir=log_dir,
                log_format="eval",
                log_realtime=False,
                display="none",
                max_samples=1,
                retry_on_error=0,
            )
            sample = (logs[0].samples or [])[0]
            score_value = dict(sample.scores["scientific_components"].value)

    assert score_value == {
        "answer_pass": 1,
        "evidence_pass": 1,
        "corpus_admit": 1,
    }
