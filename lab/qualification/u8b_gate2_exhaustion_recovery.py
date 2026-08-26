"""Local recovery for a Claude episode stopped after an unresolved terminal tool call."""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from lab.solvers import NO_ANSWER
from lab.trace import normalize_tool_result_content

from .canonical import canonical_json_bytes, sha256_bytes
from .store import atomic_write_new
from .u8b_gate2_active import (
    ActiveRunStore,
    ProviderEvidence,
    ScientificProtocol,
    ScopedAuthorization,
    _active_schedule,
    extract_provider_evidence,
)
from .u8b_gate2_live import (
    LiveEpisode,
    _authorization_scope_matches,
    _live_grade,
    provider_payload_from_episode,
)
from .u8b_gate2_recovery import PRIMARY_RUN_ROOT, recovery_replacement_protocol
from .u8b_gate2_runtime import load_pairwise_coverage


def _read_events(path: Path) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        try:
            event = json.loads(line)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"Claude transcript line {line_number} is invalid JSON") from exc
        if not isinstance(event, dict):
            raise RuntimeError(f"Claude transcript line {line_number} is not an object")
        events.append(event)
    if not events:
        raise RuntimeError("Claude transcript is empty")
    return events


def episode_from_exhausted_claude_transcript(
    path: Path,
    *,
    expected_prompt: str,
    expected_model: str,
    expected_budget_usd: str,
    expected_cwd: Path,
) -> tuple[LiveEpisode, dict[str, Any]]:
    """Allowlist an SDK transcript whose sole pending call was cut off by its budget."""

    events = _read_events(path)
    sessions = {event.get("sessionId") for event in events if event.get("sessionId")}
    if len(sessions) != 1:
        raise RuntimeError("Claude transcript does not identify exactly one session")
    session_id = str(next(iter(sessions)))

    enqueues = [
        event
        for event in events
        if event.get("type") == "queue-operation" and event.get("operation") == "enqueue"
    ]
    if len(enqueues) != 1 or enqueues[0].get("content") != expected_prompt:
        raise RuntimeError("Claude transcript prompt differs from the frozen candidate")

    budget_events = [
        event
        for event in events
        if event.get("type") == "attachment"
        and isinstance(event.get("attachment"), Mapping)
        and event["attachment"].get("type") == "budget_usd"
    ]
    if not budget_events:
        raise RuntimeError("Claude transcript lacks budget evidence")
    expected_budget = float(expected_budget_usd)
    if any(
        float(event["attachment"].get("total", -1)) != expected_budget
        for event in budget_events
    ):
        raise RuntimeError("Claude transcript budget differs from the frozen position")

    cwd_values = {
        str(event["cwd"])
        for event in events
        if isinstance(event.get("cwd"), str) and event.get("entrypoint") == "sdk-py"
    }
    if cwd_values != {str(expected_cwd.resolve())}:
        raise RuntimeError("Claude transcript working directory differs from the repository")

    stream: list[dict[str, Any]] = []
    call_ids: list[str] = []
    result_ids: list[str] = []
    served_models: set[str] = set()
    assistant_message_ids: set[str] = set()
    last_model_timestamp: str | None = None
    for event in events:
        message = event.get("message")
        if not isinstance(message, Mapping):
            continue
        role = message.get("role")
        content = message.get("content")
        if role == "assistant":
            model = message.get("model")
            if isinstance(model, str):
                served_models.add(model)
            message_id = message.get("id")
            if isinstance(message_id, str):
                assistant_message_ids.add(message_id)
            if not isinstance(content, list):
                raise RuntimeError("Claude assistant transcript content is not a list")
            turn: list[dict[str, Any]] = []
            for part in content:
                if not isinstance(part, Mapping):
                    raise RuntimeError("Claude assistant transcript block is malformed")
                if part.get("type") == "text":
                    if not isinstance(part.get("text"), str):
                        raise RuntimeError("Claude assistant text block is malformed")
                    turn.append({"type": "text", "text": part["text"]})
                elif part.get("type") == "tool_use":
                    call_id = part.get("id")
                    name = part.get("name")
                    arguments = part.get("input")
                    if (
                        not isinstance(call_id, str)
                        or not call_id
                        or not isinstance(name, str)
                        or not name
                        or not isinstance(arguments, Mapping)
                    ):
                        raise RuntimeError("Claude transcript tool call is malformed")
                    call_ids.append(call_id)
                    turn.append(
                        {
                            "type": "tool_call",
                            "id": call_id,
                            "name": name.removeprefix("mcp__lab__"),
                            "arguments": dict(arguments),
                        }
                    )
            if turn:
                stream.append({"role": "assistant", "content": turn})
                if isinstance(event.get("timestamp"), str):
                    last_model_timestamp = event["timestamp"]
        elif role == "user" and isinstance(content, list):
            for part in content:
                if not isinstance(part, Mapping) or part.get("type") != "tool_result":
                    continue
                call_id = part.get("tool_use_id")
                if not isinstance(call_id, str) or not call_id:
                    raise RuntimeError("Claude transcript tool result is malformed")
                result_ids.append(call_id)
                stream.append(
                    {
                        "role": "tool",
                        "tool_use_id": call_id,
                        "content": normalize_tool_result_content(part.get("content")),
                    }
                )

    if served_models != {expected_model}:
        raise RuntimeError("Claude transcript served a different model")
    if len(assistant_message_ids) >= 20:
        raise RuntimeError("Claude transcript could have exhausted the turn limit")
    if len(call_ids) != len(set(call_ids)) or len(result_ids) != len(set(result_ids)):
        raise RuntimeError("Claude transcript repeats a tool interaction id")
    pending = [call_id for call_id in call_ids if call_id not in result_ids]
    if pending != call_ids[-1:] or len(pending) != 1:
        raise RuntimeError("Claude transcript does not end with exactly one unresolved tool call")
    if any(call_id not in call_ids for call_id in result_ids):
        raise RuntimeError("Claude transcript contains an unbound tool result")
    if any(
        part.get("name") == "submit_answer"
        for message in stream
        if message.get("role") == "assistant"
        for part in message.get("content", ())
        if isinstance(part, Mapping) and part.get("type") == "tool_call"
    ):
        raise RuntimeError(
            "Claude transcript contains a submission and cannot be recovered as no-answer"
        )
    if last_model_timestamp is None:
        raise RuntimeError("Claude transcript lacks a terminal model timestamp")

    first_timestamp = enqueues[0].get("timestamp")
    if not isinstance(first_timestamp, str):
        raise RuntimeError("Claude transcript lacks a start timestamp")
    final_budget = budget_events[-1]["attachment"]
    if (
        float(final_budget.get("used", -1)) <= 0
        or float(final_budget.get("remaining", -1)) <= 0
        or float(final_budget["remaining"]) >= expected_budget
    ):
        raise RuntimeError("Claude transcript lacks a partially consumed terminal budget")

    episode = LiveEpisode(
        answer=NO_ANSWER,
        extras={
            "message_stream": stream,
            "result_subtype": "error_max_budget",
            "served_models": sorted(served_models),
        },
        started_at=first_timestamp,
        completed_at=last_model_timestamp,
    )
    diagnostic = {
        "schema_version": "u8b-gate2-claude-exhaustion-recovery/v1",
        "source_transcript_sha256": sha256_bytes(path.read_bytes()),
        "session_id": session_id,
        "served_model": expected_model,
        "budget_usd": expected_budget_usd,
        "last_observed_budget_used_usd": str(final_budget["used"]),
        "last_observed_budget_remaining_usd": str(final_budget["remaining"]),
        "assistant_turns": len(assistant_message_ids),
        "tool_calls": len(call_ids),
        "tool_results": len(result_ids),
        "unresolved_tool_call_id": pending[0],
        "classification": "error_max_budget",
        "answer": NO_ANSWER,
        "classification_basis": (
            "solver returned a controlled-exhaustion episode; durable projection failed only "
            "because the final model-emitted tool call had not executed"
        ),
    }
    return episode, diagnostic


def recover_replacement_run(repo: Path, run_root: Path, transcript: Path) -> dict[str, Any]:
    """Persist, grade, and close the already-completed replacement without another provider call."""

    repo = repo.resolve()
    run_root = run_root.resolve()
    primary_protocol = ScientificProtocol.model_validate_json(
        (repo / PRIMARY_RUN_ROOT / "protocol.json").read_bytes()
    )
    _current_protocol, candidates = _active_schedule(repo)
    expected_protocol = recovery_replacement_protocol(primary_protocol)
    protocol = ScientificProtocol.model_validate_json((run_root / "protocol.json").read_bytes())
    if protocol != expected_protocol:
        raise RuntimeError("replacement run protocol differs from the frozen recovery")
    authorization = ScopedAuthorization.model_validate_json(
        (run_root / "authorization.json").read_bytes()
    )
    _authorization_scope_matches(protocol, authorization)
    store = ActiveRunStore(run_root)
    state = store.position_state(0)
    if state is None or state.status not in {"dispatch_intent", "raw_saved", "completed"}:
        raise RuntimeError("replacement position is not recoverable")
    position = protocol.schedule[0]
    candidate = next(
        item for item in candidates if item.candidate_id == position.candidate_id
    )
    episode, diagnostic = episode_from_exhausted_claude_transcript(
        transcript,
        expected_prompt=candidate.prompt,
        expected_model=position.model,
        expected_budget_usd=position.maximum_debit_usd,
        expected_cwd=repo,
    )
    payload = provider_payload_from_episode(episode)
    evidence, ignored = extract_provider_evidence(
        payload,
        schedule_position=position.position,
        candidate_id=position.candidate_id,
        provider=position.route,
        model=position.model,
        adapter_id=position.adapter_id,
    )
    if ignored:
        raise RuntimeError("recovered provider projection contains unexpected fields")

    diagnostic_path = run_root / "claude_exhaustion_recovery.json"
    diagnostic_payload = canonical_json_bytes(diagnostic)
    try:
        atomic_write_new(diagnostic_path, diagnostic_payload)
    except FileExistsError:
        if diagnostic_path.read_bytes() != diagnostic_payload:
            raise RuntimeError("Claude exhaustion diagnostic already differs")

    if state.status == "dispatch_intent":
        store.persist_raw(0, evidence)
    else:
        existing = store.load_raw(0)
        if existing != ProviderEvidence.model_validate(evidence):
            raise RuntimeError("existing replacement raw evidence differs from transcript recovery")
    state = store.position_state(0)
    if state is not None and state.status == "raw_saved":
        grade = _live_grade(
            {candidate.candidate_id: candidate},
            load_pairwise_coverage(repo),
        )(position, store.load_raw(0))
        store.complete(0, result=grade)
    manifest_sha256 = store.final_manifest(protocol, authorization)
    final_state = store.position_state(0)
    if final_state is None or final_state.status != "completed":
        raise RuntimeError("replacement position did not close")
    return {
        "status": "COMPLETED_LOCAL_RECOVERY",
        "provider_calls": 0,
        "position": 0,
        "candidate_id": position.candidate_id,
        "outcome": final_state.outcome.model_dump(mode="json"),
        "correct": final_state.correct,
        "reserved_usd": final_state.reserved_usd,
        "manifest_sha256": manifest_sha256,
        "diagnostic_sha256": sha256_bytes(diagnostic_payload),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Recover one budget-exhausted Claude replacement from its SDK transcript"
    )
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--run-root", type=Path, required=True)
    parser.add_argument("--transcript", type=Path, required=True)
    args = parser.parse_args(argv)
    print(
        canonical_json_bytes(
            recover_replacement_run(args.repo, args.run_root, args.transcript)
        ).decode("utf-8")
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
