from __future__ import annotations

import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import pytest
from inspect_ai.agent import AgentState
from inspect_ai.model import (
    ChatMessageAssistant,
    ModelOutput,
    ModelUsage,
)

from lab.eval_v2.readiness import REQUIRED_GATES, assess_readiness
from lab.eval_v2.smoke import DEFAULT_SPEC, _load_spec, _row, execute_paid_smoke
from lab.eval_v2.tinker_model import TinkerSample, TinkerTurn


def test_readiness_requires_every_named_gate() -> None:
    gates = dict.fromkeys(REQUIRED_GATES, True)
    gates["offline_replay"] = False

    decision = assess_readiness(gates)

    assert decision.status == "NOT_READY"
    assert decision.failed_gates == ("offline_replay",)
    assert decision.smoke_handoff_allowed is False


def test_all_local_gates_allow_only_authorized_smoke_readiness() -> None:
    decision = assess_readiness(dict.fromkeys(REQUIRED_GATES, True))

    assert decision.status == "READY_FOR_AUTHORIZED_SMOKE"
    assert decision.failed_gates == ()
    assert decision.smoke_handoff_allowed is True


def test_smoke_spec_is_same_answerable_sample_and_has_no_authorization() -> None:
    spec = _load_spec(DEFAULT_SPEC)
    row = _row(spec)

    assert row.candidate.position == 81
    assert row.candidate.is_refusal is False
    assert spec["authorization"] is None
    assert spec["retry_policy"] == "none"
    assert spec["incremental_hard_cap_usd"] == "1.15018560"
    assert [route["trajectory_count"] for route in spec["routes"]] == [1, 1]
    assert [route["time_limit_seconds"] for route in spec["routes"]] == [600, 600]


def test_smoke_cli_refuses_to_run_without_explicit_paid_flag(tmp_path: Path) -> None:
    spec = json.loads(DEFAULT_SPEC.read_text(encoding="utf-8"))
    spec["run_root"] = str(tmp_path / "must-not-exist")
    local_spec = tmp_path / "spec.json"
    local_spec.write_text(json.dumps(spec), encoding="utf-8")

    completed = subprocess.run(
        [
            str(Path(".venv/Scripts/python.exe").resolve()),
            "-m",
            "lab.eval_v2.smoke",
            "--spec",
            str(local_spec),
        ],
        cwd=Path.cwd(),
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert completed.returncode != 0
    assert "NOT_EXECUTED" in completed.stderr
    assert not Path(spec["run_root"]).exists()


def test_readiness_rejects_missing_or_extra_gate() -> None:
    with pytest.raises(ValueError, match="gate population differs"):
        assess_readiness({"clean_boundary": True, "invented": True})


def test_smoke_blocks_ineligible_scientific_contract_before_adapter_construction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    constructed: list[str] = []
    monkeypatch.setattr(
        "lab.eval_v2.smoke.assess_feasibility",
        lambda _audit: SimpleNamespace(eligible=False),
    )

    with pytest.raises(RuntimeError, match="INELIGIBLE"):
        execute_paid_smoke(
            DEFAULT_SPEC,
            claude_adapter_factory=lambda _route: constructed.append("claude"),
            tinker_runtime_factory_override=lambda: constructed.append("tinker"),
            display="none",
        )

    assert constructed == []


class _NoToolClaudeAgent:
    def __init__(self) -> None:
        self.calls = 0

    async def __call__(self, state: AgentState) -> AgentState:
        self.calls += 1
        message = ChatMessageAssistant(
            content='{"refused":false,"agreements":366,"shared_events":1125}',
            model="fake-claude",
            source="generate",
        )
        state.messages.append(message)
        state.output = ModelOutput.from_content(
            "fake-claude",
            message.content,
        )
        state.output.usage = ModelUsage(
            input_tokens=1,
            output_tokens=1,
            total_tokens=2,
        )
        return state


class _NoToolTinkerRuntime:
    def __init__(self) -> None:
        self.calls = 0

    def render(self, messages, tools) -> list[int]:
        del messages, tools
        return [1]

    async def sample(self, prompt_tokens, config) -> TinkerSample:
        del prompt_tokens, config
        self.calls += 1
        return TinkerSample(
            tokens=(2,),
            stop_reason="stop",
            input_tokens=1,
            output_tokens=1,
        )

    def parse(self, tokens) -> TinkerTurn:
        del tokens
        return TinkerTurn(
            text='{"refused":false,"agreements":366,"shared_events":1125}'
        )


def test_full_smoke_composition_accepts_scored_zero_tool_model_outcomes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "INSPECT_TRACE_FILE",
        str(Path.cwd() / ".inspect-test-trace.log"),
    )
    claude = _NoToolClaudeAgent()
    tinker = _NoToolTinkerRuntime()
    with TemporaryDirectory(prefix=".eval-v2-smoke-", dir=Path.cwd()) as directory:
        root = Path(directory)
        spec = json.loads(DEFAULT_SPEC.read_text(encoding="utf-8"))
        run_root = root / "run"
        spec["run_root"] = str(run_root.relative_to(Path.cwd())).replace("\\", "/")
        local_spec = root / "spec.json"
        local_spec.write_text(json.dumps(spec), encoding="utf-8")

        report = execute_paid_smoke(
            local_spec,
            claude_adapter_factory=lambda _route: claude,
            tinker_runtime_factory_override=lambda: tinker,
            display="none",
            raise_on_error=True,
        )

        assert [route["operational_status"] for route in report["routes"]] == [
            "COMPLETED_MODEL_OUTCOME",
            "COMPLETED_MODEL_OUTCOME",
        ], report
        assert claude.calls == 1
        assert tinker.calls == 1
        assert report["scientific_certification"] is False
        assert (run_root / "result.json").exists()
