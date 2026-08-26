import json
from pathlib import Path

import pytest

from lab.qualification.replay import trajectory_from_message_stream
from lab.qualification.u8b_gate2_exhaustion_recovery import (
    episode_from_exhausted_claude_transcript,
)
from lab.qualification.u8b_gate2_live import provider_payload_from_episode


def _write_transcript(path: Path, *, include_result: bool = False) -> None:
    events = [
        {
            "type": "queue-operation",
            "operation": "enqueue",
            "content": "frozen prompt",
            "timestamp": "2026-07-23T00:00:00Z",
            "sessionId": "session-1",
        },
        {
            "type": "attachment",
            "attachment": {"type": "budget_usd", "used": 0, "total": 0.8, "remaining": 0.8},
            "timestamp": "2026-07-23T00:00:00Z",
            "sessionId": "session-1",
            "entrypoint": "sdk-py",
            "cwd": str(path.parent.resolve()),
        },
        {
            "type": "assistant",
            "timestamp": "2026-07-23T00:00:01Z",
            "sessionId": "session-1",
            "message": {
                "role": "assistant",
                "id": "message-1",
                "model": "claude-sonnet-4-6",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "call-1",
                        "name": "mcp__lab__find_people",
                        "input": {"name": "Yakym"},
                    }
                ],
            },
        },
        {
            "type": "user",
            "timestamp": "2026-07-23T00:00:02Z",
            "sessionId": "session-1",
            "message": {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "call-1",
                        "content": [{"type": "text", "text": "people"}],
                    }
                ],
            },
        },
        {
            "type": "attachment",
            "attachment": {
                "type": "budget_usd",
                "used": 0.73,
                "total": 0.8,
                "remaining": 0.07,
            },
            "timestamp": "2026-07-23T00:00:03Z",
            "sessionId": "session-1",
            "entrypoint": "sdk-py",
            "cwd": str(path.parent.resolve()),
        },
        {
            "type": "assistant",
            "timestamp": "2026-07-23T00:00:04Z",
            "sessionId": "session-1",
            "message": {
                "role": "assistant",
                "id": "message-2",
                "model": "claude-sonnet-4-6",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "call-2",
                        "name": "mcp__lab__run_python",
                        "input": {"code": "print(1)"},
                    }
                ],
            },
        },
    ]
    if include_result:
        events.append(
            {
                "type": "user",
                "timestamp": "2026-07-23T00:00:05Z",
                "sessionId": "session-1",
                "message": {
                    "role": "user",
                    "content": [
                        {"type": "tool_result", "tool_use_id": "call-2", "content": "1"}
                    ],
                },
            }
        )
    path.write_text(
        "".join(json.dumps(event, separators=(",", ":")) + "\n" for event in events),
        encoding="utf-8",
    )


def test_exhausted_transcript_preserves_pending_call_but_replays_only_executed_tools(
    tmp_path: Path,
) -> None:
    transcript = tmp_path / "transcript.jsonl"
    _write_transcript(transcript)

    episode, diagnostic = episode_from_exhausted_claude_transcript(
        transcript,
        expected_prompt="frozen prompt",
        expected_model="claude-sonnet-4-6",
        expected_budget_usd="0.80",
        expected_cwd=tmp_path,
    )
    payload = provider_payload_from_episode(episode)
    stream = [
        {
            "role": message["role"],
            "content": json.loads(message["content"]),
            **({"tool_use_id": message["tool_use_id"]} if "tool_use_id" in message else {}),
        }
        for message in payload["messages"]
    ]

    assert payload["answer"] == "__no_answer__"
    assert payload["stop_reason"] == "error_max_budget"
    assert len(payload["tool_calls"]) == 2
    assert len(payload["tool_observations"]) == 1
    assert trajectory_from_message_stream(stream, allow_unresolved=True) == [
        {"tool": "find_people", "arguments": {"name": "Yakym"}, "result": "people"}
    ]
    assert diagnostic["unresolved_tool_call_id"] == "call-2"


def test_exhausted_transcript_rejects_a_fully_resolved_stream(tmp_path: Path) -> None:
    transcript = tmp_path / "transcript.jsonl"
    _write_transcript(transcript, include_result=True)

    with pytest.raises(RuntimeError, match="exactly one unresolved"):
        episode_from_exhausted_claude_transcript(
            transcript,
            expected_prompt="frozen prompt",
            expected_model="claude-sonnet-4-6",
            expected_budget_usd="0.80",
            expected_cwd=tmp_path,
        )
