from __future__ import annotations

from typing import Any

import pytest
from inspect_ai.model import (
    ChatMessageAssistant,
    ChatMessageSystem,
    ChatMessageTool,
    ChatMessageUser,
    ContentImage,
    GenerateConfig,
)
from inspect_ai.tool import ToolCall, ToolInfo, ToolParams

from lab.eval_v2.tinker_model import (
    TinkerAdapterError,
    TinkerModelAPI,
    TinkerSample,
    TinkerTurn,
    probe_tinker_sdk,
)


class FakeRuntime:
    def __init__(self) -> None:
        self.rendered_messages: list[dict[str, Any]] = []
        self.rendered_tools: list[dict[str, Any]] = []
        self.sample_calls = 0
        self.raise_secret = False

    def render(self, messages, tools) -> list[int]:
        self.rendered_messages = list(messages)
        self.rendered_tools = list(tools)
        return [10, 20, 30]

    async def sample(self, prompt_tokens, config) -> TinkerSample:
        del config
        self.sample_calls += 1
        assert prompt_tokens == [10, 20, 30]
        if self.raise_secret:
            raise RuntimeError("credential=secret-token-value")
        return TinkerSample(
            tokens=(40, 41),
            stop_reason="stop",
            input_tokens=3,
            output_tokens=2,
            total_cost=0.001,
        )

    def parse(self, tokens) -> TinkerTurn:
        assert tuple(tokens) == (40, 41)
        return TinkerTurn(
            text="",
            tool_calls=(
                ToolCall(
                    id="call-1",
                    function="find_people",
                    arguments={"name": "Y000067"},
                ),
            ),
        )


def _tool_info() -> ToolInfo:
    return ToolInfo(
        name="find_people",
        description="Resolve a member.",
        parameters=ToolParams(
            properties={"name": {"type": "string"}},
            required=["name"],
        ),
    )


@pytest.mark.asyncio
async def test_tinker_model_api_preserves_order_tools_usage_and_stop_reason() -> None:
    runtime = FakeRuntime()
    factory_calls = 0

    def runtime_factory() -> FakeRuntime:
        nonlocal factory_calls
        factory_calls += 1
        return runtime

    model = TinkerModelAPI(
        "Qwen/Qwen3.5-4B",
        runtime_factory=runtime_factory,
        adapter_id="r4sft0-ep2",
    )
    assert factory_calls == 0
    messages = [
        ChatMessageSystem(content="system"),
        ChatMessageUser(content="prompt"),
        ChatMessageAssistant(
            content="lookup",
            tool_calls=[
                ToolCall(
                    id="prior-call",
                    function="find_people",
                    arguments={"name": "prior"},
                )
            ],
        ),
        ChatMessageTool(
            content='{"people":[]}',
            tool_call_id="prior-call",
            function="find_people",
        ),
    ]
    output = await model.generate(
        messages,
        [_tool_info()],
        "auto",
        GenerateConfig(max_tokens=128, temperature=0),
    )

    assert factory_calls == 1
    assert runtime.sample_calls == 1
    assert [row["role"] for row in runtime.rendered_messages] == [
        "system",
        "user",
        "assistant",
        "tool",
    ]
    assert runtime.rendered_messages[2]["tool_calls"][0]["id"] == "prior-call"
    assert runtime.rendered_messages[3]["tool_call_id"] == "prior-call"
    assert runtime.rendered_messages[3]["function"] == "find_people"
    assert runtime.rendered_tools[0]["name"] == "find_people"
    assert output.choices[0].stop_reason == "tool_calls"
    assert output.message.tool_calls[0].function == "find_people"
    assert output.usage.input_tokens == 3
    assert output.usage.output_tokens == 2
    assert output.usage.total_cost == 0.001
    assert output.metadata == {
        "route": "tinker_native_sampling",
        "adapter_id": "r4sft0-ep2",
    }


@pytest.mark.asyncio
async def test_tinker_adapter_sanitizes_exception_and_never_retries() -> None:
    runtime = FakeRuntime()
    runtime.raise_secret = True
    model = TinkerModelAPI(
        "Qwen/Qwen3.5-4B",
        runtime_factory=lambda: runtime,
        adapter_id="r4sft0-ep2",
    )

    with pytest.raises(TinkerAdapterError) as raised:
        await model.generate(
            [ChatMessageUser(content="prompt")],
            [_tool_info()],
            "auto",
            GenerateConfig(),
        )

    assert runtime.sample_calls == 1
    assert "secret-token-value" not in str(raised.value)
    assert "RuntimeError" in str(raised.value)


@pytest.mark.asyncio
async def test_tinker_rejects_unsupported_tool_choice_before_runtime_construction() -> None:
    constructed = False

    def factory() -> FakeRuntime:
        nonlocal constructed
        constructed = True
        return FakeRuntime()

    model = TinkerModelAPI(
        "Qwen/Qwen3.5-4B",
        runtime_factory=factory,
        adapter_id="r4sft0-ep2",
    )
    with pytest.raises(TinkerAdapterError, match="automatic tool choice"):
        await model.generate(
            [ChatMessageUser(content="prompt")],
            [_tool_info()],
            "none",
            GenerateConfig(),
        )

    assert constructed is False
    assert model.should_retry(RuntimeError()) is False


@pytest.mark.asyncio
async def test_tinker_rejects_unsupported_content_before_runtime_construction() -> None:
    constructed = False

    def factory() -> FakeRuntime:
        nonlocal constructed
        constructed = True
        return FakeRuntime()

    model = TinkerModelAPI(
        "Qwen/Qwen3.5-4B",
        runtime_factory=factory,
        adapter_id="r4sft0-ep2",
    )
    with pytest.raises(TinkerAdapterError, match="text-only"):
        await model.generate(
            [ChatMessageUser(content=[ContentImage(image="data:image/png;base64,AA==")])],
            [_tool_info()],
            "auto",
            GenerateConfig(),
        )

    assert constructed is False


@pytest.mark.asyncio
async def test_tinker_rejects_uncorrelated_tool_result_before_runtime_construction() -> None:
    constructed = False

    def factory() -> FakeRuntime:
        nonlocal constructed
        constructed = True
        return FakeRuntime()

    model = TinkerModelAPI(
        "Qwen/Qwen3.5-4B",
        runtime_factory=factory,
        adapter_id="r4sft0-ep2",
    )
    with pytest.raises(TinkerAdapterError, match="correlated tool-result"):
        await model.generate(
            [ChatMessageTool(content="{}", tool_call_id=None, function=None)],
            [_tool_info()],
            "auto",
            GenerateConfig(),
        )

    assert constructed is False


def test_native_tinker_sdk_and_offline_tokenizer_probe_when_installed() -> None:
    pytest.importorskip("tinker")
    pytest.importorskip("tinker_cookbook")

    probe = probe_tinker_sdk("Qwen/Qwen3.5-4B")

    assert probe.ready, probe.reason
    assert probe.tinker_version == "0.22.7"
    assert probe.cookbook_version == "0.4.3"
    assert probe.tokenizer_cached is True
