"""Thin live-provider edge for the simplified U8B Gate 2 runtime.

The active kernel owns authorization, reservation, persistence, replay, and resume.
This module only converts the already-frozen Claude and Tinker solver episodes into
the kernel's allowlisted evidence schema.  Imports that can construct provider clients
remain inside the first paid dispatch.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol

from .canonical import canonical_json_bytes, sha256_digest
from .store import atomic_write_new
from .u8b_gate2_active import (
    ACTIVE_TRANSMISSION_CATEGORIES,
    MAXIMUM_ELAPSED,
    ActiveGate2Runner,
    ActiveOutcome,
    ActiveOutcomeKind,
    ActiveProviderAdapter,
    ActiveRunStore,
    CapBasis,
    ExecutionIdentity,
    GradeResult,
    ProviderBoundaryCounters,
    ProviderEvidence,
    RunReport,
    SchedulePosition,
    ScientificProtocol,
    ScopedAuthorization,
    _active_schedule,
    _parse_time,
    build_execution_identity,
    verify_execution_identity,
)
from .u8b_gate2_recovery import (
    REPLACEMENT_RUN_ROOT,
    recovery_replacement_protocol,
    validate_recovery_source,
)

LIVE_RUNTIME_PATHS = (
    "lab/qualification/u8b_gate2_live.py",
    "lab/qualification/u8b_gate2_recovery.py",
    "lab/openmodel_driver.py",
    "lab/qualification/u8b_gate2_runtime.py",
    "lab/qualification/outcomes.py",
    "lab/qualification/coverage.py",
    "lab/qualification/u8b_gate2_execution.py",
    "lab/qualification/u8b_gate2_successor_runtime.py",
    "lab/experiments/round5_corpus_run.py",
    "lab/experiments/arm_registry.py",
    "lab/harness_frame.py",
    "lab/harness.py",
    "lab/trace.py",
)
DEFAULT_PROTOCOL_PATH = Path("lab/qualification/specs/u8b_gate2_scientific_protocol.json")
DEFAULT_RUN_ROOT = Path("lab/qualification/runs/u8b_gate2_active_primary")
DEFAULT_SMOKE_RUN_ROOT = Path("lab/qualification/runs/u8b_gate2_active_operational_smoke")
PROVIDER_SESSION_HEADROOM = timedelta(seconds=600)
_CONTROLLED_EXHAUSTION = frozenset(
    {
        "timeout",
        "error_max_turns",
        "error_max_budget",
        "error_context_overflow",
        "error_max_tool_calls",
    }
)


@dataclass(frozen=True)
class LiveEpisode:
    answer: Any
    extras: Mapping[str, Any]
    started_at: str
    completed_at: str


class EpisodeExecutor(Protocol):
    def execute(
        self,
        position: SchedulePosition,
        candidate: Any,
        side_effect_guard: Callable[[], None],
    ) -> LiveEpisode: ...


class _CallbackGuard:
    """Guard the controllable provider-session boundary used by each solver.

    Tinker exposes this callback before each sampled turn. The Claude Agent SDK exposes one
    controllable boundary before its bounded ``query`` session, so authorization must cover the
    whole 600-second episode before that session starts; revocation then applies at the next
    episode boundary.
    """

    def __init__(self, callback: Callable[[], None]) -> None:
        self._callback = callback

    def revalidate_before_provider(self, *, local_only: bool = False) -> None:
        del local_only
        self._callback()


def _now() -> str:
    return datetime.now(UTC).isoformat()


def load_frozen_protocol(repo: Path, path: Path | None = None) -> ScientificProtocol:
    """Load the committed protocol and prove it still matches current scientific inputs."""

    return load_frozen_inputs(repo, path)[0]


def load_frozen_inputs(
    repo: Path, path: Path | None = None
) -> tuple[ScientificProtocol, tuple[Any, ...]]:
    """Load and validate the protocol while retaining its already-built candidates."""

    repo = repo.resolve()
    protocol_path = path or (repo / DEFAULT_PROTOCOL_PATH)
    protocol = ScientificProtocol.model_validate_json(protocol_path.read_bytes())
    current, candidates = _active_schedule(repo)
    if protocol != current:
        raise RuntimeError("committed scientific protocol differs from current scientific inputs")
    return protocol, candidates


def operational_smoke_protocol(primary: ScientificProtocol) -> ScientificProtocol:
    """Select one position per provider under an explicitly non-certifying identity."""

    selected = tuple(
        next(position for position in primary.schedule if position.route == route)
        for route in ("claude", "tinker")
    )
    schedule = tuple(
        position.model_copy(update={"position": index}) for index, position in enumerate(selected)
    )
    candidate_ids = tuple(position.candidate_id for position in schedule)
    return ScientificProtocol.create(
        schedule=schedule,
        candidate_set_sha256=sha256_digest(candidate_ids),
        provider_policy_sha256=primary.provider_policy_sha256,
        tool_surface_sha256=primary.tool_surface_sha256,
        grader_sha256=primary.grader_sha256,
        analysis_sha256=sha256_digest(
            {
                "kind": "operational_transport_smoke",
                "certifying": False,
                "candidate_ids": candidate_ids,
            }
        ),
        exposure_sha256=primary.exposure_sha256,
        required_transmission_categories=primary.required_transmission_categories,
    )


def build_external_authorization(
    protocol: ScientificProtocol,
    *,
    run_id: str,
    spend_cap_usd: str,
    cap_basis: CapBasis,
    historical_liability_usd: str,
    expires_at: str,
) -> ScopedAuthorization:
    """Build one immutable scope record after the user separately approves its values."""

    routes = tuple(dict.fromkeys(position.route for position in protocol.schedule))
    models = tuple(dict.fromkeys(position.model for position in protocol.schedule))
    authorization = ScopedAuthorization.create(
        run_id=run_id,
        protocol_sha256=protocol.record_sha256,
        provider_routes=routes,
        model_routes=models,
        transmission_categories=protocol.required_transmission_categories,
        spend_cap_usd=spend_cap_usd,
        cap_basis=cap_basis,
        historical_liability_usd=historical_liability_usd,
        expires_at=expires_at,
        execution_scope="external",
    )
    frozen_maximum = sum(
        (Decimal(position.maximum_debit_usd) for position in protocol.schedule), Decimal(0)
    )
    if authorization.new_run_cap_usd < frozen_maximum:
        raise ValueError(
            f"authorization new-run cap is below the frozen schedule maximum {frozen_maximum}"
        )
    return authorization


def materialize_authorization(path: Path, authorization: ScopedAuthorization) -> None:
    payload = canonical_json_bytes(authorization)
    try:
        atomic_write_new(path, payload)
    except FileExistsError:
        if path.read_bytes() != payload:
            raise RuntimeError("authorization path already contains different scope")


def _json_content(value: Any) -> str:
    return canonical_json_bytes(value).decode("utf-8")


def provider_payload_from_episode(episode: LiveEpisode) -> dict[str, Any]:
    """Project a solver episode into the only fields permitted to reach durable storage."""

    stream = episode.extras.get("message_stream")
    if not isinstance(stream, list):
        raise RuntimeError("provider episode lacks an ordered message stream")
    messages: list[dict[str, str]] = []
    calls: list[dict[str, Any]] = []
    observations: list[dict[str, Any]] = []
    pending: list[str] = []
    for message in stream:
        if not isinstance(message, Mapping) or message.get("role") not in {
            "assistant",
            "tool",
        }:
            raise RuntimeError("provider message stream contains an unknown entry")
        role = str(message["role"])
        content = message.get("content")
        normalized_message = {"role": role, "content": _json_content(content)}
        if role == "tool" and isinstance(message.get("tool_use_id"), str):
            normalized_message["tool_use_id"] = str(message["tool_use_id"])
        messages.append(normalized_message)
        if role == "assistant":
            if not isinstance(content, list):
                raise RuntimeError("assistant provider message content is not a list")
            for part in content:
                if not isinstance(part, Mapping) or part.get("type") != "tool_call":
                    continue
                call_id = part.get("id")
                name = part.get("name")
                arguments = part.get("arguments")
                if (
                    not isinstance(call_id, str)
                    or not call_id
                    or not isinstance(name, str)
                    or not name
                    or not isinstance(arguments, Mapping)
                ):
                    raise RuntimeError("provider tool call is malformed")
                pending.append(call_id)
                calls.append({"call_id": call_id, "name": name, "arguments": dict(arguments)})
        elif role == "tool":
            call_id = message.get("tool_use_id")
            if call_id is None:
                call_id = pending.pop(0) if pending else f"unbound-tool-{len(observations)}"
            elif not isinstance(call_id, str) or not call_id:
                raise RuntimeError("provider tool result id is malformed")
            elif call_id in pending:
                pending.remove(call_id)
            observations.append({"call_id": call_id, "content": content})
    stop_reason = (
        str(episode.extras["result_subtype"])
        if episode.extras.get("result_subtype") is not None
        else None
    )
    if pending and stop_reason not in _CONTROLLED_EXHAUSTION:
        raise RuntimeError("provider message stream ends with unresolved tool calls")
    if not messages:
        raw = episode.extras.get("raw")
        messages.append(
            {
                "role": "assistant",
                "content": _json_content(
                    [{"type": "text", "text": raw if isinstance(raw, str) else ""}]
                ),
            }
        )
    usage: dict[str, int | str | None] = {}
    for key in ("input_tokens", "output_tokens"):
        value = episode.extras.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            usage[key] = value
    cost = episode.extras.get("cost")
    if isinstance(cost, int | float | str) and not isinstance(cost, bool):
        usage["cost_usd"] = str(cost)
    return {
        "answer": episode.answer,
        "messages": tuple(messages),
        "tool_calls": tuple(calls),
        "tool_observations": tuple(observations),
        "usage": usage,
        "stop_reason": stop_reason,
        "started_at": episode.started_at,
        "completed_at": episode.completed_at,
    }


class ProductionEpisodeExecutor:
    """Lazy bridge to the existing, tested Claude and Tinker agent loops."""

    def __init__(self, repo: Path) -> None:
        self.repo = repo.resolve()
        self._active_guard: Callable[[], None] | None = None
        self._tool_dispatcher: Any | None = None
        self._tinker_renderer: Any | None = None
        self._tinker_sampler: Any | None = None

    def _revalidate(self) -> None:
        if self._active_guard is None:
            raise RuntimeError("provider side effect is outside an active dispatch")
        self._active_guard()

    def _tools(self) -> Any:
        if self._tool_dispatcher is None:
            from lab.qualification.u8b_gate2_v2_production import _build_frozen_tool_dispatcher

            self._tool_dispatcher = _build_frozen_tool_dispatcher(self.repo)
        return self._tool_dispatcher

    def _tinker_ports(self) -> tuple[Any, Any]:
        if self._tinker_renderer is None or self._tinker_sampler is None:
            from lab.experiments.arm_registry import adapter
            from lab.experiments.round5_corpus_run import ADAPTER_ID
            from lab.openmodel_driver import _build_admitted_tinker_sampler, _CookbookRenderer
            from lab.qualification.u8b_gate2_v2_production import _corpus_renderer
            from lab.qualification.u8b_gate2_v3_execution import build_exact_provider_policy

            permission = build_exact_provider_policy().tinker
            registered = adapter(ADAPTER_ID)
            if (
                registered["base_model"] != permission.base_model
                or registered["tinker_path"] != permission.adapter_path
                or sha256_digest(registered) != permission.adapter_registry_sha256
            ):
                raise RuntimeError("active Tinker adapter registry moved")
            renderer = _CookbookRenderer(_corpus_renderer())
            self._tinker_renderer = renderer
            self._tinker_sampler = _build_admitted_tinker_sampler(
                permission.base_model,
                renderer=renderer,
                adapter_path=permission.adapter_path,
                adapter_binding_sha256=permission.adapter_registry_sha256,
                effective_model_identity=(
                    f"{permission.adapter_id}:{permission.adapter_registry_sha256}"
                ),
                max_new_tokens=permission.maximum_sampled_tokens,
                temperature=float(permission.temperature),
                top_p=float(permission.top_p),
                context_limit=permission.context_limit,
                provider_seed=None,
                _side_effect_guard=self._revalidate,
                _allow_seedless_stochastic=True,
            )
        return self._tinker_renderer, self._tinker_sampler

    def execute(
        self,
        position: SchedulePosition,
        candidate: Any,
        side_effect_guard: Callable[[], None],
    ) -> LiveEpisode:
        if self._active_guard is not None:
            raise RuntimeError("live provider executor does not permit concurrent episodes")
        self._active_guard = side_effect_guard
        started_at = _now()
        try:
            if position.route == "claude":
                answer, extras = self._execute_claude(position, candidate)
            else:
                answer, extras = self._execute_tinker(position, candidate)
            return LiveEpisode(
                answer=answer,
                extras=extras,
                started_at=started_at,
                completed_at=_now(),
            )
        finally:
            self._active_guard = None

    def _execute_claude(self, position: SchedulePosition, candidate: Any) -> tuple[Any, dict]:
        from lab.experiments.round5_corpus_run import _TEACHER_STEER, TEACHER_MODEL
        from lab.harness_frame import SCAFFOLD_PSGC_V1
        from lab.solvers import (
            _AGENT_SYSTEM_PROMPT,
            _U8B_GATE2_AGENT_FACTORY_TOKEN,
            AgentSolver,
        )

        if position.model != TEACHER_MODEL or position.adapter_id is not None:
            raise RuntimeError("active Claude position differs from the frozen route")
        family = "covoting" if candidate.template_id == "lift.covoting_118house" else "pairwise"
        expected_budget = {"covoting": Decimal("0.69"), "pairwise": Decimal("0.80")}[family]
        if Decimal(position.maximum_debit_usd) != expected_budget:
            raise RuntimeError("active Claude episode budget differs from the frozen family")
        guard = _CallbackGuard(self._revalidate)
        solver = AgentSolver(
            model=TEACHER_MODEL,
            backend="agent-sdk",
            surface="ours",
            max_turns=20,
            max_budget_usd=float(expected_budget),
            timeout_s=600.0,
            harness_config=SCAFFOLD_PSGC_V1,
            system_prompt=_AGENT_SYSTEM_PROMPT + _TEACHER_STEER,
            _gate2_guard=guard,
            _gate2_factory_token=_U8B_GATE2_AGENT_FACTORY_TOKEN,
            _gate2_dispatch_fn=self._revalidate,
            _gate2_tool_dispatcher=self._tools(),
        )
        try:
            answer = solver.solve(_candidate_to_instance(candidate))
            return answer, dict(solver.trace_extras or {})
        finally:
            solver.close()

    def _execute_tinker(self, position: SchedulePosition, candidate: Any) -> tuple[Any, dict]:
        from lab.experiments.arm_registry import adapter
        from lab.experiments.round5_corpus_run import ADAPTER_ID
        from lab.harness_frame import SCAFFOLD_PSGC_V1
        from lab.openmodel_driver import (
            _U8B_GATE2_OPENMODEL_FACTORY_TOKEN,
            OpenModelSolver,
        )
        from lab.qualification.u8b_gate2_v3_execution import build_exact_provider_policy

        permission = build_exact_provider_policy().tinker
        registered = adapter(ADAPTER_ID)
        if (
            position.model != permission.base_model
            or position.adapter_id != ADAPTER_ID
            or Decimal(position.maximum_debit_usd) != Decimal("0.46018560")
        ):
            raise RuntimeError("active Tinker position differs from the frozen route")
        renderer, sample_fn = self._tinker_ports()
        solver = OpenModelSolver(
            model=registered["base_model"],
            renderer=renderer,
            sample_fn=sample_fn,
            adapter_path=registered["tinker_path"],
            adapter_id=ADAPTER_ID,
            context_limit=permission.context_limit,
            max_new_tokens=permission.maximum_sampled_tokens,
            temperature=float(permission.temperature),
            top_p=float(permission.top_p),
            max_turns=permission.maximum_turns,
            timeout_s=float(permission.timeout_seconds),
            max_spend_usd=float(position.maximum_debit_usd),
            prefill_per_mtok=0.33,
            sample_per_mtok=1.005,
            harness_config=SCAFFOLD_PSGC_V1,
            adapter_binding_sha256=permission.adapter_registry_sha256,
            effective_model_identity=(
                f"{permission.adapter_id}:{permission.adapter_registry_sha256}"
            ),
            _gate2_guard=_CallbackGuard(self._revalidate),
            _gate2_factory_token=_U8B_GATE2_OPENMODEL_FACTORY_TOKEN,
            _gate2_tool_dispatcher=self._tools(),
        )
        try:
            answer = solver.solve(_candidate_to_instance(candidate))
            return answer, dict(solver.trace_extras or {})
        finally:
            solver.close()


def _candidate_to_instance(candidate: Any) -> Any:
    from lab.qualification.u8b_gate2_runtime import candidate_to_instance

    return candidate_to_instance(candidate)


def _authorization_scope_matches(
    protocol: ScientificProtocol, authorization: ScopedAuthorization
) -> None:
    if authorization.protocol_sha256 != protocol.record_sha256:
        raise RuntimeError("authorization covers a different scientific protocol")
    if set(authorization.provider_routes) != {item.route for item in protocol.schedule}:
        raise RuntimeError("authorization provider scope differs from the frozen schedule")
    if set(authorization.model_routes) != {item.model for item in protocol.schedule}:
        raise RuntimeError("authorization model scope differs from the frozen schedule")
    if authorization.transmission_categories != protocol.required_transmission_categories:
        raise RuntimeError("authorization transmission scope differs from the frozen protocol")
    if authorization.execution_scope != "external":
        raise RuntimeError("live execution requires external authorization")


def _authorization_time_preflight(authorization: ScopedAuthorization) -> None:
    remaining = _parse_time(authorization.expires_at, label="authorization expiry") - datetime.now(
        UTC
    )
    if remaining < PROVIDER_SESSION_HEADROOM:
        raise RuntimeError("authorization expires before a bounded provider session can finish")


def _sandbox_preflight() -> None:
    from lab.openmodel_driver import validate_tinker_runtime_contract
    from lab.solvers import ensure_sandbox_image

    validate_tinker_runtime_contract()
    error = asyncio.run(ensure_sandbox_image())
    if error is not None:
        raise RuntimeError(f"sandbox preflight failed: {error}")


def preflight_live_run(
    repo: Path,
    protocol: ScientificProtocol,
    authorization: ScopedAuthorization,
    run_root: Path,
    *,
    verify_runtime: bool = True,
    sandbox_preflight: Callable[[], None] = _sandbox_preflight,
) -> dict[str, Any]:
    """Run every local check without constructing a provider executor or reserving spend."""

    repo = repo.resolve()
    _authorization_scope_matches(protocol, authorization)
    _authorization_time_preflight(authorization)
    store = ActiveRunStore(run_root)
    revocation = store.load_revocation()
    if revocation is not None and revocation.authorization_id == authorization.authorization_id:
        raise RuntimeError("authorization has been revoked")
    if verify_runtime:
        identity = build_execution_identity(repo, extra_runtime_paths=LIVE_RUNTIME_PATHS)
        verify_execution_identity(
            repo,
            identity,
            observed_commit=identity.implementation_commit,
            python_version=identity.python_version,
            package_versions=identity.required_packages,
        )
    sandbox_preflight()
    return {
        "status": "READY/LOCAL_PREFLIGHT",
        "run_id": authorization.run_id,
        "protocol_sha256": protocol.record_sha256,
        "authorization_id": authorization.authorization_id,
        "positions": len(protocol.schedule),
        "provider_calls": 0,
        "reserved_usd": format(store.reserved_usd(), "f"),
    }


def _live_grade(
    candidates: Mapping[str, Any], coverage_rows: dict[str, Any]
) -> Callable[[SchedulePosition, ProviderEvidence], GradeResult]:
    def grade(position: SchedulePosition, evidence: ProviderEvidence) -> GradeResult:
        from lab.qualification.outcomes import classify_episode_outcome, is_apparatus_outcome
        from lab.qualification.replay import trajectory_from_message_stream
        from lab.qualification.u8b_gate2_runtime import Gate2EpisodeResult, regrade_episode

        stream = []
        for message in evidence.messages:
            normalized = {"role": message.role, "content": json.loads(message.content)}
            if message.tool_use_id is not None:
                normalized["tool_use_id"] = message.tool_use_id
            stream.append(normalized)
        trajectory = trajectory_from_message_stream(
            stream,
            allow_unresolved=evidence.stop_reason in _CONTROLLED_EXHAUSTION,
        )
        raw = "\n".join(
            str(part.get("text") or "")
            for message in stream
            if message.get("role") == "assistant"
            for part in message.get("content") or []
            if isinstance(part, Mapping) and part.get("type") == "text"
        )
        extras = {
            "trajectory": trajectory,
            "message_stream": stream,
            "raw": raw,
            "result_subtype": evidence.stop_reason,
            "input_tokens": evidence.usage.get("input_tokens"),
            "output_tokens": evidence.usage.get("output_tokens"),
            "cost": evidence.usage.get("cost_usd"),
        }
        candidate = candidates[position.candidate_id]
        answer = _answer_from_trajectory(candidate, trajectory)
        if answer != evidence.answer:
            return GradeResult(
                outcome=ActiveOutcome(
                    kind=ActiveOutcomeKind.UNKNOWN_DISPATCH,
                    code="provider_answer_stream_mismatch",
                    owner="apparatus",
                ),
                correct=None,
                details={
                    "reason": "cached provider answer differs from deterministic stream replay"
                },
            )
        classified = classify_episode_outcome(answer=answer, extras=extras)
        if is_apparatus_outcome(classified):
            return GradeResult(
                outcome=ActiveOutcome(
                    kind=ActiveOutcomeKind.UNKNOWN_DISPATCH,
                    code=classified.code,
                    owner="apparatus",
                ),
                correct=None,
                details=classified.model_dump(mode="json"),
            )
        episode = Gate2EpisodeResult.create(
            schedule_position=position.position,
            candidate_id=position.candidate_id,
            generating_policy=("claude-sonnet-4-6" if position.route == "claude" else "r4sft0-ep2"),
            answer=answer,
            extras=extras,
        )
        regrade = regrade_episode(candidate, episode, coverage_rows=coverage_rows)
        passed = regrade.corpus_admissible
        return GradeResult(
            outcome=ActiveOutcome(
                kind=ActiveOutcomeKind.SUCCESS if passed else ActiveOutcomeKind.MODEL_FAILURE,
                code="correct_and_grounded" if passed else "regrade_not_admissible",
                owner="model",
            ),
            correct=passed,
            details=regrade.model_dump(mode="json"),
        )

    return grade


def _answer_from_trajectory(
    candidate: Any,
    trajectory: list[dict[str, Any]],
) -> Any:
    """Recompute the persisted answer from model-emitted submit calls only."""

    from lab.solvers import NO_ANSWER, _is_recorded_ack, _map_submit_args

    submissions = [step for step in trajectory if step.get("tool") == "submit_answer"]
    accepted = [step for step in submissions if _is_recorded_ack(step.get("result"))]
    winner = accepted[-1] if accepted else (submissions[-1] if submissions else None)
    if winner is None:
        return NO_ANSWER
    arguments = winner.get("arguments")
    if not isinstance(arguments, dict):
        raise RuntimeError("submit_answer arguments are not an object")
    return _map_submit_args(
        dict(arguments),
        grader=candidate.grader,
        template_id=candidate.template_id,
    )


def _side_effect_guard(
    authorization: ScopedAuthorization,
    store: ActiveRunStore,
    position: SchedulePosition,
    call_id: str,
    *,
    first_dispatch_at: datetime | None,
) -> None:
    state = store.position_state(position.position)
    if (
        state is None
        or state.status != "dispatch_intent"
        or state.call_id != call_id
        or state.candidate_id != position.candidate_id
    ):
        raise RuntimeError("provider side effect lacks its durable dispatch intent")
    revocation = store.load_revocation()
    if revocation is not None and revocation.authorization_id == authorization.authorization_id:
        raise RuntimeError("authorization has been revoked")
    now = datetime.now(UTC)
    if _parse_time(authorization.expires_at, label="authorization expiry") - now < (
        PROVIDER_SESSION_HEADROOM if position.route == "claude" else timedelta(0)
    ):
        raise RuntimeError("authorization cannot cover the next provider session")
    if first_dispatch_at is not None and now - first_dispatch_at > MAXIMUM_ELAPSED:
        raise RuntimeError("confirmatory execution window has elapsed")


def build_live_runner(
    repo: Path,
    protocol: ScientificProtocol,
    authorization: ScopedAuthorization,
    store: ActiveRunStore,
    *,
    counters: ProviderBoundaryCounters | None = None,
    executor_factory: Callable[[], EpisodeExecutor] | None = None,
    execution_identity: ExecutionIdentity | None = None,
    verify_runtime: bool = True,
    frozen_inputs: tuple[ScientificProtocol, tuple[Any, ...]] | None = None,
) -> ActiveGate2Runner:
    """Wire the active kernel to lazy concrete transports and exact raw replay."""

    repo = repo.resolve()
    _authorization_scope_matches(protocol, authorization)
    current, candidates = _active_schedule(repo) if frozen_inputs is None else frozen_inputs
    allowed = (
        current,
        operational_smoke_protocol(current),
        recovery_replacement_protocol(current),
    )
    if protocol not in allowed:
        raise RuntimeError(
            "live protocol is not the frozen primary, diagnostic smoke, or bounded replacement"
        )
    candidates_by_id = {candidate.candidate_id: candidate for candidate in candidates}
    if execution_identity is None and verify_runtime:
        execution_identity = build_execution_identity(repo, extra_runtime_paths=LIVE_RUNTIME_PATHS)
    factory = executor_factory or (lambda: ProductionEpisodeExecutor(repo))
    executor: EpisodeExecutor | None = None

    def transport(position: SchedulePosition, call_id: str) -> Mapping[str, Any]:
        nonlocal executor
        if executor is None:
            executor = factory()
        dispatch_times = tuple(
            _parse_time(item.dispatch_intent_at, label="dispatch intent")
            for item in store.position_states()
            if item.status != "not_sent"
        )
        first_dispatch_at = min(dispatch_times) if dispatch_times else None

        def guard() -> None:
            _side_effect_guard(
                authorization,
                store,
                position,
                call_id,
                first_dispatch_at=first_dispatch_at,
            )

        episode = executor.execute(position, candidates_by_id[position.candidate_id], guard)
        return provider_payload_from_episode(episode)

    adapter = ActiveProviderAdapter(
        {"claude": transport, "tinker": transport},
        transmission_categories=ACTIVE_TRANSMISSION_CATEGORIES,
        counters=counters or ProviderBoundaryCounters(),
        external=True,
        runtime_paths=LIVE_RUNTIME_PATHS,
    )
    from lab.qualification.u8b_gate2_runtime import load_pairwise_coverage

    return ActiveGate2Runner(
        protocol,
        authorization,
        store,
        adapter,
        _live_grade(candidates_by_id, load_pairwise_coverage(repo)),
        execution_identity=execution_identity,
        repo=repo,
    )


def _load_authorization(path: Path) -> ScopedAuthorization:
    return ScopedAuthorization.model_validate_json(path.read_bytes())


def execution_summary(
    report: RunReport,
    *,
    operational_smoke: bool,
    recovery_replacement: bool = False,
) -> dict[str, Any]:
    """Label completed output truthfully; apparatus-unknown primary runs never certify."""

    if operational_smoke and recovery_replacement:
        raise ValueError("a run cannot be both smoke and recovery replacement")
    certifying = (
        not operational_smoke
        and not recovery_replacement
        and not report.unknown_positions
    )
    status = (
        "COMPLETED_DIAGNOSTIC"
        if operational_smoke
        else "COMPLETED_RECOVERY_REPLACEMENT"
        if recovery_replacement
        else "COMPLETED_CERTIFYING"
        if certifying
        else "COMPLETED_NONCERTIFYING"
    )
    return {
        "status": status,
        "certifying": certifying,
        "scientific_outputs_published": certifying,
        "report": report.model_dump(mode="json"),
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run the simplified U8B Gate 2 provider edge")
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--protocol", type=Path, default=DEFAULT_PROTOCOL_PATH)
    parser.add_argument("--operational-smoke", action="store_true")
    parser.add_argument("--recovery-replacement", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    authorize = sub.add_parser("authorize")
    authorize.add_argument("--run-id", required=True)
    authorize.add_argument("--spend-cap-usd", required=True)
    authorize.add_argument(
        "--cap-basis",
        choices=("incremental_new_run", "combined_with_historical_liability"),
        required=True,
    )
    authorize.add_argument("--historical-liability-usd", default="0")
    authorize.add_argument("--expires-at", required=True)
    authorize.add_argument("--output", type=Path, required=True)

    for name in ("preflight", "execute"):
        command = sub.add_parser(name)
        command.add_argument("--authorization", type=Path, required=True)
        command.add_argument("--run-root", type=Path)
        if name == "execute":
            command.add_argument("--confirm-paid-run", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    repo = args.repo.resolve()
    protocol_path = args.protocol if args.protocol.is_absolute() else repo / args.protocol
    primary_protocol, frozen_candidates = load_frozen_inputs(repo, protocol_path)
    if args.operational_smoke and args.recovery_replacement:
        raise SystemExit("--operational-smoke and --recovery-replacement are mutually exclusive")
    if args.recovery_replacement:
        validate_recovery_source(repo, primary_protocol)
        protocol = recovery_replacement_protocol(primary_protocol)
    elif args.operational_smoke:
        protocol = operational_smoke_protocol(primary_protocol)
    else:
        protocol = primary_protocol
    if args.command == "authorize":
        authorization = build_external_authorization(
            protocol,
            run_id=args.run_id,
            spend_cap_usd=args.spend_cap_usd,
            cap_basis=args.cap_basis,
            historical_liability_usd=args.historical_liability_usd,
            expires_at=args.expires_at,
        )
        output = args.output if args.output.is_absolute() else repo / args.output
        materialize_authorization(output, authorization)
        print(canonical_json_bytes(authorization).decode("utf-8"))
        return 0

    authorization_path = (
        args.authorization if args.authorization.is_absolute() else repo / args.authorization
    )
    default_root = (
        REPLACEMENT_RUN_ROOT
        if args.recovery_replacement
        else DEFAULT_SMOKE_RUN_ROOT
        if args.operational_smoke
        else DEFAULT_RUN_ROOT
    )
    requested_root = args.run_root or default_root
    run_root = requested_root if requested_root.is_absolute() else repo / requested_root
    authorization = _load_authorization(authorization_path)
    if args.command == "preflight":
        print(
            json.dumps(preflight_live_run(repo, protocol, authorization, run_root), sort_keys=True)
        )
        return 0
    if not args.confirm_paid_run:
        raise SystemExit("execute requires --confirm-paid-run")
    runner = build_live_runner(
        repo,
        protocol,
        authorization,
        ActiveRunStore(run_root),
        frozen_inputs=(primary_protocol, frozen_candidates),
    )

    def paid_preflight() -> None:
        if args.recovery_replacement:
            validate_recovery_source(repo, primary_protocol)
        _authorization_time_preflight(authorization)
        _sandbox_preflight()

    report = runner.run(preflight=paid_preflight)
    print(
        canonical_json_bytes(
            execution_summary(
                report,
                operational_smoke=args.operational_smoke,
                recovery_replacement=args.recovery_replacement,
            )
        ).decode("utf-8")
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
