"""One-turn Inspect ``ModelAPI`` boundary for Tinker sampling.

The adapter is provider-neutral at import time.  A runtime factory is invoked lazily
on the first generation, after a future caller has performed its explicit authorization
and spend-reservation checks.
"""

from __future__ import annotations

import inspect
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from typing import Any, Literal, Protocol

from inspect_ai.model import (
    ChatCompletionChoice,
    ChatMessage,
    ChatMessageAssistant,
    ChatMessageSystem,
    ChatMessageTool,
    ChatMessageUser,
    ContentText,
    GenerateConfig,
    ModelAPI,
    ModelOutput,
    ModelUsage,
    modelapi,
)
from inspect_ai.tool import ToolCall, ToolChoice, ToolInfo


class TinkerAdapterError(RuntimeError):
    """Sanitized failure at the Tinker boundary."""


@dataclass(frozen=True, slots=True)
class TinkerTurn:
    text: str
    tool_calls: tuple[ToolCall, ...] = ()
    malformed: bool = False


@dataclass(frozen=True, slots=True)
class TinkerSample:
    tokens: tuple[int, ...]
    stop_reason: Literal["stop", "length"]
    input_tokens: int
    output_tokens: int
    total_cost: float | None = None


@dataclass(frozen=True, slots=True)
class TinkerSDKProbe:
    ready: bool
    tinker_version: str | None
    cookbook_version: str | None
    tokenizer_cached: bool
    reason: str


class TinkerRuntime(Protocol):
    def render(
        self,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]],
    ) -> list[int]: ...

    async def sample(
        self,
        prompt_tokens: list[int],
        config: GenerateConfig,
    ) -> TinkerSample: ...

    def parse(self, tokens: Sequence[int]) -> TinkerTurn: ...


def probe_tinker_sdk(model_name: str) -> TinkerSDKProbe:
    """Validate the native pinned SDK and local tokenizer without a service client."""

    try:
        tinker_version = version("tinker")
        cookbook_version = version("tinker-cookbook")
    except PackageNotFoundError:
        return TinkerSDKProbe(
            ready=False,
            tinker_version=None,
            cookbook_version=None,
            tokenizer_cached=False,
            reason="pinned Tinker dependencies are not installed",
        )
    if (tinker_version, cookbook_version) != ("0.22.7", "0.4.3"):
        return TinkerSDKProbe(
            ready=False,
            tinker_version=tinker_version,
            cookbook_version=cookbook_version,
            tokenizer_cached=False,
            reason="installed Tinker dependencies differ from the repository pins",
        )
    try:
        import tinker  # noqa: PLC0415
        from huggingface_hub import snapshot_download  # noqa: PLC0415
        from tinker import types as tinker_types  # noqa: PLC0415
        from tinker.lib.public_interfaces.sampling_client import (  # noqa: PLC0415
            SamplingClient,
        )
        from tinker.lib.retry_handler import RetryConfig  # noqa: PLC0415
        from tinker_cookbook import model_info, renderers  # noqa: PLC0415
        from tinker_cookbook.renderers import ToolCall, ToolSpec  # noqa: PLC0415
        from transformers import AutoTokenizer  # noqa: PLC0415

        if "retry_config" not in inspect.signature(
            tinker.ServiceClient.create_sampling_client
        ).parameters:
            raise RuntimeError("sampling client cannot receive a retry policy")
        if not {"prompt", "num_samples", "sampling_params"}.issubset(
            inspect.signature(SamplingClient.sample_async).parameters
        ):
            raise RuntimeError("sample_async signature changed")
        if RetryConfig(enable_retry_logic=False).enable_retry_logic is not False:
            raise RuntimeError("Tinker retry logic cannot be disabled")
        if tinker_types.ModelInput.from_ints(tokens=[1]).to_ints() != [1]:
            raise RuntimeError("Tinker model-input token round trip changed")
        snapshot = snapshot_download(model_name, local_files_only=True)
        tokenizer = AutoTokenizer.from_pretrained(
            snapshot,
            local_files_only=True,
            trust_remote_code=False,
        )
        renderer_name = model_info.get_recommended_renderer_name(model_name)
        renderer = renderers.get_renderer(
            renderer_name,
            tokenizer,
            model_name=model_name,
        )
        stop_sequences = renderer.get_stop_sequences()
        if not stop_sequences or any(
            type(token) is not int or token < 0 for token in stop_sequences
        ):
            raise RuntimeError("renderer stop-token contract changed")
        tool_spec = ToolSpec(
            name="find_people",
            description="Local probe tool.",
            parameters={
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            },
        )
        tool_call = ToolCall(
            id="local-probe",
            function=ToolCall.FunctionBody(
                name="find_people",
                arguments='{"name":"Y000067"}',
            ),
        )
        messages = renderer.create_conversation_prefix_with_tools(
            [tool_spec],
            system_prompt="Local provider-free compatibility probe.",
        )
        messages.extend(
            [
                {"role": "user", "content": "Resolve the member."},
                {"role": "assistant", "content": "", "tool_calls": [tool_call]},
            ]
        )
        model_input, weights = renderer.build_supervised_example(messages)
        completion = [
            token
            for token, weight in zip(
                model_input.to_ints(),
                weights.tolist(),
                strict=True,
            )
            if weight > 0
        ]
        parsed, _termination = renderer.parse_response(completion)
        parsed_calls = parsed.get("tool_calls") or ()
        if len(parsed_calls) != 1:
            raise RuntimeError("renderer did not round-trip one tool call")
        parsed_function = parsed_calls[0].function
        if (
            parsed_function.name != "find_people"
            or json.loads(parsed_function.arguments) != {"name": "Y000067"}
        ):
            raise RuntimeError("renderer tool-call round trip changed")
    except Exception as exc:
        return TinkerSDKProbe(
            ready=False,
            tinker_version=tinker_version,
            cookbook_version=cookbook_version,
            tokenizer_cached=False,
            reason=f"local native Tinker probe failed: {type(exc).__name__}",
        )
    return TinkerSDKProbe(
        ready=True,
        tinker_version=tinker_version,
        cookbook_version=cookbook_version,
        tokenizer_cached=True,
        reason="native SDK surface and offline tokenizer are available",
    )


class NativeTinkerRuntime:
    """Lazy native Tinker/cookbook runtime used only by an authorized caller."""

    def __init__(self, *, model_name: str, adapter_path: str) -> None:
        import tinker  # noqa: PLC0415
        from huggingface_hub import snapshot_download  # noqa: PLC0415
        from tinker import types as tinker_types  # noqa: PLC0415
        from tinker.lib.retry_handler import RetryConfig  # noqa: PLC0415
        from tinker_cookbook import model_info, renderers  # noqa: PLC0415
        from transformers import AutoTokenizer  # noqa: PLC0415

        probe = probe_tinker_sdk(model_name)
        if not probe.ready:
            raise TinkerAdapterError(probe.reason)
        snapshot = snapshot_download(model_name, local_files_only=True)
        tokenizer = AutoTokenizer.from_pretrained(
            snapshot,
            local_files_only=True,
            trust_remote_code=False,
        )
        renderer_name = model_info.get_recommended_renderer_name(model_name)
        self._renderer = renderers.get_renderer(
            renderer_name,
            tokenizer,
            model_name=model_name,
        )
        self._tinker_types = tinker_types
        self._stop_sequences = tuple(self._renderer.get_stop_sequences())

        service = tinker.ServiceClient()

        async def execute_once(func, *args, **kwargs):
            return await func(*args, **kwargs)

        try:
            service.holder.execute_with_retries = execute_once
        except (AttributeError, TypeError) as exc:
            raise TinkerAdapterError(
                "Tinker SDK retry authority cannot be disabled"
            ) from exc
        retry_config = RetryConfig(enable_retry_logic=False)
        self._sampling = service.create_sampling_client(
            model_path=adapter_path,
            retry_config=retry_config,
        )
        try:
            if self._sampling.retry_handler.config.enable_retry_logic is not False:
                raise TinkerAdapterError("Tinker sampling retries remain enabled")
            send_once = self._sampling._send_asample_request
        except AttributeError as exc:
            raise TinkerAdapterError(
                "Tinker sampling send boundary is unavailable"
            ) from exc
        send_state = {"active": False, "count": 0}

        async def guarded_send(*args, **kwargs):
            if not send_state["active"] or send_state["count"]:
                raise TinkerAdapterError(
                    "Tinker attempted more than one provider send"
                )
            send_state["count"] = 1
            response = await send_once(*args, **kwargs)
            if response is None:
                raise TinkerAdapterError(
                    "Tinker returned retry/backpressure instead of a response"
                )
            return response

        self._sampling._send_asample_request = guarded_send
        self._send_state = send_state

    def render(
        self,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]],
    ) -> list[int]:
        from tinker_cookbook.renderers import ToolCall, ToolSpec  # noqa: PLC0415

        system = "\n\n".join(
            str(message["content"])
            for message in messages
            if message["role"] == "system"
        )
        tool_specs = [
            ToolSpec(
                name=str(item["name"]),
                description=str(item["description"]),
                parameters=dict(item["parameters"]),
            )
            for item in tools
        ]
        conversation = self._renderer.create_conversation_prefix_with_tools(
            tool_specs,
            system_prompt=system,
        )
        for message in messages:
            role = str(message["role"])
            if role == "system":
                continue
            row: dict[str, Any] = {
                "role": role,
                "content": str(message.get("content", "")),
            }
            if role == "assistant" and message.get("tool_calls"):
                row["tool_calls"] = [
                    ToolCall(
                        id=str(call["id"]),
                        function=ToolCall.FunctionBody(
                            name=str(call["function"]),
                            arguments=json.dumps(
                                call["arguments"],
                                sort_keys=True,
                                separators=(",", ":"),
                            ),
                        ),
                    )
                    for call in message["tool_calls"]
                ]
            elif role == "tool":
                row["name"] = str(message.get("function") or "")
                row["tool_call_id"] = str(message.get("tool_call_id") or "")
            conversation.append(row)
        return list(self._renderer.build_generation_prompt(conversation).to_ints())

    async def sample(
        self,
        prompt_tokens: list[int],
        config: GenerateConfig,
    ) -> TinkerSample:
        max_tokens = config.max_tokens
        if max_tokens is None or max_tokens < 1:
            raise TinkerAdapterError("Tinker generation requires a positive max_tokens")
        temperature = config.temperature if config.temperature is not None else 0.0
        top_p = config.top_p if config.top_p is not None else 1.0
        params = self._tinker_types.SamplingParams(
            max_tokens=max_tokens,
            temperature=temperature,
            top_p=top_p,
            stop=list(self._stop_sequences),
            seed=config.seed,
        )
        if self._send_state["active"]:
            raise TinkerAdapterError("concurrent Tinker sampling is prohibited")
        self._send_state["active"] = True
        self._send_state["count"] = 0
        try:
            response = await self._sampling.sample_async(
                prompt=self._tinker_types.ModelInput.from_ints(tokens=prompt_tokens),
                num_samples=1,
                sampling_params=params,
            )
            if self._send_state["count"] != 1:
                raise TinkerAdapterError(
                    "Tinker response did not follow exactly one provider send"
                )
        finally:
            self._send_state["active"] = False
        sequences = getattr(response, "sequences", None)
        if not isinstance(sequences, (list, tuple)) or len(sequences) != 1:
            raise TinkerAdapterError("Tinker response must contain one sequence")
        sequence = sequences[0]
        tokens = tuple(getattr(sequence, "tokens", ()))
        if any(type(token) is not int or token < 0 for token in tokens):
            raise TinkerAdapterError("Tinker returned invalid token IDs")
        raw_stop = getattr(sequence, "stop_reason", "unknown")
        stop_reason = (
            raw_stop
            if isinstance(raw_stop, str)
            else getattr(raw_stop, "value", str(raw_stop))
        )
        if stop_reason not in {"stop", "length"}:
            raise TinkerAdapterError("Tinker returned an unsupported stop reason")
        stop_positions = [
            index for index, token in enumerate(tokens) if token in self._stop_sequences
        ]
        if stop_reason == "stop" and stop_positions != [len(tokens) - 1]:
            raise TinkerAdapterError(
                "stopped Tinker sequence must end with one stop token"
            )
        if stop_reason == "length" and stop_positions:
            raise TinkerAdapterError(
                "length-limited Tinker sequence contains a stop token"
            )
        return TinkerSample(
            tokens=tokens,
            stop_reason=stop_reason,
            input_tokens=len(prompt_tokens),
            output_tokens=len(tokens),
        )

    def parse(self, tokens: Sequence[int]) -> TinkerTurn:
        from tinker_cookbook.renderers import get_text_content  # noqa: PLC0415

        message, termination = self._renderer.parse_response(list(tokens))
        malformed = bool(message.get("unparsed_tool_calls")) or str(
            getattr(termination, "name", termination)
        ).upper().endswith("MALFORMED")
        calls: list[ToolCall] = []
        for index, call in enumerate(message.get("tool_calls") or ()):
            function = call["function"] if isinstance(call, dict) else call.function
            name = function["name"] if isinstance(function, dict) else function.name
            arguments = (
                function["arguments"] if isinstance(function, dict) else function.arguments
            )
            try:
                parsed = json.loads(arguments) if isinstance(arguments, str) else dict(arguments)
            except (TypeError, ValueError):
                malformed = True
                continue
            if not isinstance(parsed, dict):
                malformed = True
                continue
            call_id = (
                call.get("id")
                if isinstance(call, dict)
                else getattr(call, "id", None)
            )
            calls.append(
                ToolCall(
                    id=str(call_id or f"tinker-call-{index}"),
                    function=str(name),
                    arguments=parsed,
                )
            )
        return TinkerTurn(
            text=str(get_text_content(message) or ""),
            tool_calls=tuple(calls),
            malformed=malformed,
        )


def native_tinker_runtime_factory(
    *, model_name: str, adapter_path: str
) -> Callable[[], TinkerRuntime]:
    """Return a lazy factory; calling this function performs no provider activity."""

    return lambda: NativeTinkerRuntime(
        model_name=model_name,
        adapter_path=adapter_path,
    )


def _content_text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list) and all(isinstance(item, ContentText) for item in content):
        return "".join(item.text for item in content)
    raise TinkerAdapterError("Tinker route supports text-only messages")


def _messages_payload(messages: Sequence[ChatMessage]) -> list[dict[str, Any]]:
    payload: list[dict[str, Any]] = []
    for message in messages:
        if isinstance(message, ChatMessageSystem):
            payload.append({"role": "system", "content": _content_text(message.content)})
        elif isinstance(message, ChatMessageUser):
            payload.append({"role": "user", "content": _content_text(message.content)})
        elif isinstance(message, ChatMessageAssistant):
            row: dict[str, Any] = {
                "role": "assistant",
                "content": _content_text(message.content),
            }
            if message.tool_calls:
                row["tool_calls"] = [
                    {
                        "id": call.id,
                        "function": call.function,
                        "arguments": dict(call.arguments),
                    }
                    for call in message.tool_calls
                ]
            payload.append(row)
        elif isinstance(message, ChatMessageTool):
            if not message.tool_call_id or not message.function:
                raise TinkerAdapterError(
                    "Tinker route requires correlated tool-result metadata"
                )
            payload.append(
                {
                    "role": "tool",
                    "tool_call_id": message.tool_call_id,
                    "function": message.function,
                    "content": _content_text(message.content),
                    "error_type": message.error.type if message.error else None,
                }
            )
        else:
            raise TinkerAdapterError(
                f"Tinker route does not support {type(message).__name__}"
            )
    return payload


def _tools_payload(tools: Sequence[ToolInfo]) -> list[dict[str, Any]]:
    return [
        {
            "name": tool.name,
            "description": tool.description,
            "parameters": tool.parameters.model_dump(mode="json", exclude_none=True),
        }
        for tool in tools
    ]


class TinkerModelAPI(ModelAPI):
    """Translate Inspect messages/tools to exactly one Tinker sample request."""

    def __init__(
        self,
        model_name: str,
        *,
        runtime_factory: Callable[[], TinkerRuntime],
        adapter_id: str,
        base_url: str | None = None,
        api_key: str | None = None,
        config: GenerateConfig = GenerateConfig(),
    ) -> None:
        if base_url is not None or api_key is not None:
            raise ValueError("native Tinker route does not accept API compatibility settings")
        super().__init__(
            model_name=model_name,
            base_url=None,
            api_key=None,
            config=config,
        )
        self.adapter_id = adapter_id
        self._runtime_factory = runtime_factory
        self._runtime: TinkerRuntime | None = None

    def _get_runtime(self) -> TinkerRuntime:
        if self._runtime is None:
            self._runtime = self._runtime_factory()
        return self._runtime

    async def generate(
        self,
        input: list[ChatMessage],
        tools: list[ToolInfo],
        tool_choice: ToolChoice,
        config: GenerateConfig,
    ) -> ModelOutput:
        if tool_choice not in (None, "auto"):
            raise TinkerAdapterError(
                "Tinker route currently supports only automatic tool choice"
            )
        try:
            messages_payload = _messages_payload(input)
            tools_payload = _tools_payload(tools)
            runtime = self._get_runtime()
            prompt_tokens = runtime.render(
                messages_payload,
                tools_payload,
            )
            sample = await runtime.sample(prompt_tokens, config)
            turn = runtime.parse(sample.tokens)
        except TinkerAdapterError:
            raise
        except Exception as exc:
            raise TinkerAdapterError(
                f"Tinker sampling failed: {type(exc).__name__}"
            ) from None

        if turn.malformed:
            raise TinkerAdapterError("Tinker returned a malformed tool-call payload")
        message = ChatMessageAssistant(
            content=turn.text,
            tool_calls=list(turn.tool_calls) or None,
            model=self.model_name,
            source="generate",
        )
        return ModelOutput(
            model=self.model_name,
            choices=[
                ChatCompletionChoice(
                    message=message,
                    stop_reason=(
                        "tool_calls"
                        if turn.tool_calls
                        else "stop"
                        if sample.stop_reason == "stop"
                        else "max_tokens"
                    ),
                )
            ],
            usage=ModelUsage(
                input_tokens=sample.input_tokens,
                output_tokens=sample.output_tokens,
                total_tokens=sample.input_tokens + sample.output_tokens,
                total_cost=sample.total_cost,
            ),
            metadata={
                "route": "tinker_native_sampling",
                "adapter_id": self.adapter_id,
            },
        )

    def should_retry(self, ex: Exception) -> bool:
        return False


@modelapi(name="eval_v2_tinker")
def eval_v2_tinker_model_api() -> type[ModelAPI]:
    return TinkerModelAPI


__all__ = [
    "TinkerAdapterError",
    "TinkerModelAPI",
    "TinkerSDKProbe",
    "TinkerRuntime",
    "TinkerSample",
    "TinkerTurn",
    "eval_v2_tinker_model_api",
    "native_tinker_runtime_factory",
    "probe_tinker_sdk",
]
