from types import SimpleNamespace

import pytest

from src.services.chat_service import run_agentic_chat


async def _value(value):
    return value


@pytest.mark.asyncio
async def test_callback_stops_second_messages_request(monkeypatch):
    block = SimpleNamespace(type="tool_use", name="tool", input={}, id="call-1")

    class Messages:
        calls = 0

        async def create(self, **_kwargs):
            self.calls += 1
            return SimpleNamespace(stop_reason="tool_use", content=[block])

    messages = Messages()
    monkeypatch.setattr(
        "src.services.chat_service._execute_tool_with_session",
        lambda *_args, **_kwargs: _value('{"total": 1}'),
    )
    guards = 0

    def guard():
        nonlocal guards
        guards += 1
        if guards == 2:
            raise RuntimeError("suspended")

    with pytest.raises(RuntimeError, match="suspended"):
        await run_agentic_chat(
            system_prompt="s",
            messages=[{"role": "user", "content": "q"}],
            client=SimpleNamespace(messages=messages),
            tools=[],
            max_rounds=2,
            before_model_request=guard,
        )
    assert messages.calls == 1
