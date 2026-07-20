"""Append-only terminal closure for the failed U8B Gate 2 successor run."""

from __future__ import annotations

import copy
import subprocess
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, model_validator

from lab.trace import normalize_tool_result_content

from .canonical import canonical_json_bytes, sha256_bytes, sha256_digest, validate_canonical_bytes
from .models import AuthorityModel
from .replay import ReplayError, trajectory_from_message_stream
from .store import atomic_write
from .u8b_gate2_feasibility import TeacherBudgetFeasibility, assess_teacher_budget_feasibility
from .u8b_gate2_successor_execution import (
    AUTHORITY_PATH,
    PARENT_RETAINED_LIABILITY_USD,
    Gate2ExecutionAuthority,
    load_frozen_candidates,
)
from .u8b_gate2_successor_runtime import (
    JOURNAL_PATH,
    Gate2EpisodeResult,
    Gate2Journal,
    completed_episodes,
    reconstruct_spend,
    regrade_episode,
)

FAILURE_PATH = Path("lab/qualification/specs/u8b_gate2_successor_failure_v1.json")
EXPECTED_EVENTS = (
    "run_started",
    "spend_reserved",
    "provider_dispatched",
    "episode_result",
    "provider_response",
    "incident",
)
EXPECTED_INCIDENT = "ReplayError: tool message stream entry is malformed"
_ZERO_SHA256 = "0" * 64
_CENT = Decimal("0.00000001")


class Gate2SuccessorFailureClosure(AuthorityModel):
    schema_version: Literal["u8b-gate2-successor-failure/v1"] = "u8b-gate2-successor-failure/v1"
    authority_path: Literal[AUTHORITY_PATH] = AUTHORITY_PATH
    authority_commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    authority_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    journal_path: str
    journal_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    journal_records: Literal[6] = 6
    journal_events: tuple[str, ...]
    journal_preserved_byte_for_byte: Literal[True] = True
    candidate_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    raw_episode_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    original_replay_error: Literal[EXPECTED_INCIDENT] = EXPECTED_INCIDENT
    raw_message_stream_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    normalized_message_stream_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    normalized_tool_results: int = Field(ge=1)
    normalized_trajectory_matches_persisted: Literal[True] = True
    recovered_regrade_record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    recovered_outcome_code: Literal["error_max_budget"] = "error_max_budget"
    recovered_verdict_passed: Literal[False] = False
    recovered_corpus_admissible: Literal[False] = False
    provider_calls_claude: Literal[1] = 1
    provider_calls_tinker: Literal[0] = 0
    published_regrades: Literal[0] = 0
    successor_actual_accounted_usd: Literal["0.40000000"] = "0.40000000"
    successor_unknown_usd: Literal["0.00000000"] = "0.00000000"
    retained_parent_liability_usd: Literal[PARENT_RETAINED_LIABILITY_USD] = (
        PARENT_RETAINED_LIABILITY_USD
    )
    cumulative_worst_case_usd: Literal["0.80000000"] = "0.80000000"
    diagnostic_model_usage_cost_usd: str
    historical_teacher_budget: TeacherBudgetFeasibility
    retry_authorized: Literal[False] = False
    replacement_authorized: Literal[False] = False
    certification_possible: Literal[False] = False
    corpus_publication_permitted: Literal[False] = False
    external_calls_during_closure: Literal[0] = 0
    status: Literal["FAILED/TERMINAL/NO_RESUME/NO_CERTIFICATION"] = (
        "FAILED/TERMINAL/NO_RESUME/NO_CERTIFICATION"
    )
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _exact(self) -> Gate2SuccessorFailureClosure:
        if self.journal_events != EXPECTED_EVENTS:
            raise ValueError("successor failure event sequence differs")
        if self.historical_teacher_budget.feasible:
            raise ValueError("successor failure closure requires failed budget feasibility")
        expected = sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
        if self.record_sha256 != expected:
            raise ValueError("successor failure closure digest differs")
        return self


def _authority_at_commit(repo: Path, commit: str) -> Gate2ExecutionAuthority:
    result = subprocess.run(
        ["git", "-C", str(repo), "show", f"{commit}:{AUTHORITY_PATH}"],
        capture_output=True,
    )
    if result.returncode:
        raise ValueError(result.stderr.decode(errors="replace").strip())
    return validate_canonical_bytes(result.stdout, Gate2ExecutionAuthority)


def _normalized_stream(stream: list[Any]) -> tuple[list[Any], int]:
    normalized = copy.deepcopy(stream)
    count = 0
    for message in normalized:
        if isinstance(message, dict) and message.get("role") == "tool":
            message["content"] = normalize_tool_result_content(message.get("content"))
            count += 1
    return normalized, count


def _diagnostic_usage_cost(provider_response: dict[str, Any]) -> str:
    receipt = provider_response.get("receipt")
    usage = receipt.get("result_model_usage") if isinstance(receipt, dict) else None
    if not isinstance(usage, dict) or not usage:
        raise ValueError("successor provider response lacks model-usage costs")
    total = Decimal("0")
    for model in usage.values():
        if not isinstance(model, dict) or isinstance(model.get("costUSD"), bool):
            raise ValueError("successor provider model-usage cost is malformed")
        total += Decimal(str(model.get("costUSD")))
    return format(total.quantize(_CENT, rounding=ROUND_HALF_UP), "f")


def build_failure_closure(repo: Path) -> Gate2SuccessorFailureClosure:
    repo = repo.resolve()
    journal_path = repo / JOURNAL_PATH
    journal_payload = journal_path.read_bytes()
    journal = Gate2Journal(journal_path)
    if tuple(record.event_type for record in journal.records) != EXPECTED_EVENTS:
        raise ValueError("successor failure journal has an unexpected event sequence")

    started = journal.records[0].payload
    authority = _authority_at_commit(repo, str(started["authority_commit_sha"]))
    if authority.record_sha256 != started.get("authority_record_sha256"):
        raise ValueError("successor failure journal names a different authority")
    if journal.records[-1].payload.get("detail") != EXPECTED_INCIDENT:
        raise ValueError("successor failure incident detail differs")

    episodes = completed_episodes(journal.records)
    if set(episodes) != {0}:
        raise ValueError("successor failure closure requires exactly position 0")
    episode = episodes[0]
    stream = episode.extras.get("message_stream")
    trajectory = episode.extras.get("trajectory")
    if not isinstance(stream, list) or not isinstance(trajectory, list):
        raise ValueError("successor failure episode lacks replay inputs")
    try:
        trajectory_from_message_stream(stream)
    except ReplayError as exc:
        if str(exc) != EXPECTED_INCIDENT.removeprefix("ReplayError: "):
            raise ValueError("successor failure replay error differs") from exc
    else:
        raise ValueError("raw successor episode unexpectedly replays")

    normalized_stream, normalized_count = _normalized_stream(stream)
    if trajectory_from_message_stream(normalized_stream) != trajectory:
        raise ValueError("normalized successor stream differs from persisted trajectory")
    normalized_extras = copy.deepcopy(episode.extras)
    normalized_extras["message_stream"] = normalized_stream
    normalized_episode = Gate2EpisodeResult.create(
        schedule_position=episode.schedule_position,
        candidate_id=episode.candidate_id,
        generating_policy=episode.generating_policy,
        answer=episode.answer,
        extras=normalized_extras,
    )
    candidate = next(
        item for item in load_frozen_candidates(repo) if item.candidate_id == episode.candidate_id
    )
    regrade = regrade_episode(candidate, normalized_episode, coverage_rows={})
    if (
        regrade.outcome.get("code") != "error_max_budget"
        or regrade.verdict_passed
        or regrade.corpus_admissible
    ):
        raise ValueError("recovered successor regrade is not the expected failed outcome")

    reconstructed = reconstruct_spend(journal.records)
    if reconstructed.active_local_call_ids:
        raise ValueError("successor failure closure has an unresolved reservation")
    dispatched = [
        record for record in journal.records if record.event_type == "provider_dispatched"
    ]
    if len(dispatched) != 1 or dispatched[0].payload.get("request", {}).get("backend") != (
        "claude-agent-sdk"
    ):
        raise ValueError("successor failure provider dispatch differs")
    response = next(
        record.payload for record in journal.records if record.event_type == "provider_response"
    )
    historical = assess_teacher_budget_feasibility(repo, Decimal(authority.teacher_episode_cap_usd))
    values = {
        "authority_commit_sha": started["authority_commit_sha"],
        "authority_record_sha256": authority.record_sha256,
        "journal_path": JOURNAL_PATH.as_posix(),
        "journal_sha256": sha256_bytes(journal_payload),
        "journal_events": EXPECTED_EVENTS,
        "candidate_id": episode.candidate_id,
        "raw_episode_sha256": episode.raw_record_sha256,
        "raw_message_stream_sha256": sha256_digest(stream),
        "normalized_message_stream_sha256": sha256_digest(normalized_stream),
        "normalized_tool_results": normalized_count,
        "recovered_regrade_record_sha256": regrade.record_sha256,
        "successor_actual_accounted_usd": format(reconstructed.ledger.actual_known_usd, ".8f"),
        "successor_unknown_usd": format(reconstructed.ledger.unknown_reserved_usd, ".8f"),
        "cumulative_worst_case_usd": format(
            reconstructed.ledger.worst_case_usd + Decimal(PARENT_RETAINED_LIABILITY_USD), ".8f"
        ),
        "diagnostic_model_usage_cost_usd": _diagnostic_usage_cost(response),
        "historical_teacher_budget": historical,
    }
    draft = Gate2SuccessorFailureClosure.model_construct(**values, record_sha256=_ZERO_SHA256)
    body = draft.model_dump(mode="python", exclude={"record_sha256"})
    closure = Gate2SuccessorFailureClosure(**body, record_sha256=sha256_digest(body))
    if journal_path.read_bytes() != journal_payload:
        raise RuntimeError("successor incident journal changed during closure")
    return closure


def write_failure_closure(repo: Path) -> Gate2SuccessorFailureClosure:
    repo = repo.resolve()
    closure = build_failure_closure(repo)
    payload = canonical_json_bytes(closure)
    destination = repo / FAILURE_PATH
    if destination.exists() and destination.read_bytes() != payload:
        raise ValueError("refusing to replace divergent successor failure closure")
    atomic_write(destination, payload)
    return closure


__all__ = [
    "FAILURE_PATH",
    "Gate2SuccessorFailureClosure",
    "build_failure_closure",
    "write_failure_closure",
]
