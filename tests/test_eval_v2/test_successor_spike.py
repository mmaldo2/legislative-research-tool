import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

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
    DEFAULT_SPEC,
    MatrixCell,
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
    RuntimeArm,
    RuntimeConfig,
)
from src.research_runtime.runtime import LangGraphResearchRuntime


def _write_spike_spec(tmp_path: Path, *, retry_policy: str = "none") -> Path:
    spec_path = tmp_path / "spike.json"
    spec_path.write_text(
        json.dumps(
            {
                "schema_version": "successor-runtime-spike/v1",
                "status": "preregistered",
                "run_root": "lab/eval_v2/runs/test-spike",
                "samples": [{"candidate_id": "candidate-1"}],
                "arms": ["bare", "deep_default", "deep_legislative"],
                "models": [
                    {"tier": "anthropic", "model": "anthropic:claude-sonnet-4-6"},
                    {"tier": "openai", "model": "openai:gpt-5.4"},
                    {"tier": "open_weight", "model": "openrouter:z-ai/glm-5.2"},
                ],
                "max_model_calls_per_cell": 6,
                "retry_policy": retry_policy,
                "tool_names": ["find_people", "get_member_vote_positions"],
                "substitutions": False,
                "fallbacks": False,
                "trajectory_count": 9,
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


def test_successor_spike_spec_preregisters_nine_unique_no_retry_cells(tmp_path):
    spec_path = _write_spike_spec(tmp_path)

    spec = load_spike_spec(spec_path)
    cells = matrix_cells(spec)

    assert len(cells) == 9
    assert len({cell.cell_id for cell in cells}) == 9
    assert all(cell.max_model_calls == 6 for cell in cells)


def test_successor_spike_spec_rejects_retries(tmp_path):
    spec_path = _write_spike_spec(tmp_path, retry_policy="once")

    with pytest.raises(ValueError, match="retry_policy"):
        load_spike_spec(spec_path)


def test_repository_successor_spec_is_a_three_sample_nine_cell_freeze():
    spec = load_spike_spec(DEFAULT_SPEC)

    assert len(spec["samples"]) == 3
    assert len(matrix_cells(spec)) == 9
    assert spec["trajectory_count"] == 27
    assert spec["tool_names"] == ["find_people", "get_member_vote_positions"]


def test_live_matrix_fails_before_writing_when_provider_credentials_are_missing():
    run_root = Path(__file__).resolve().parents[2] / "lab/eval_v2/runs/successor_runtime_spike_v1"
    assert not run_root.exists()

    with patch.dict(
        os.environ,
        {"ANTHROPIC_API_KEY": "", "OPENAI_API_KEY": "", "OPENROUTER_API_KEY": ""},
    ):
        with pytest.raises(RuntimeError, match="missing credentials"):
            execute_live_matrix(DEFAULT_SPEC, display="none")

    assert not run_root.exists()


@pytest.mark.asyncio
async def test_snapshot_executor_uses_canonical_product_tool_shapes():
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
        patch(
            "langchain.chat_models.init_chat_model", return_value=provider_model
        ) as initialize,
        patch(
            "lab.eval_v2.successor_spike.build_langchain_tools", return_value=["tool"]
        ),
        patch("lab.eval_v2.successor_spike.LangGraphResearchRuntime") as runtime,
    ):
        build_cell_runtime(cell, source)

    initialize.assert_called_once_with(cell.model, max_retries=0)
    assert runtime.call_args.kwargs["model"] is provider_model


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
