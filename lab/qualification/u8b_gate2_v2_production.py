"""Guarded 162-position production orchestration for Gate 2 V2.

Provider-specific code is injected behind a factory that is unreachable until the exact
proposal/grant guard succeeds. Raw captures are durably written before normalization.
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import json
import subprocess
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, model_validator

from lab.qualification.canonical import (
    canonical_json_bytes,
    sha256_bytes,
    sha256_digest,
    validate_canonical_bytes,
)
from lab.qualification.models import (
    AnswerDisposition,
    AuthorityModel,
    EpisodeOutcome,
    OutcomeKind,
)
from lab.qualification.store import atomic_write
from lab.qualification.u8b_gate2_execution import build_execution_schedule
from lab.qualification.u8b_gate2_successor_runtime import (
    Gate2EpisodeResult,
    Gate2RegradeResult,
    candidate_to_instance,
    load_pairwise_coverage,
    regrade_episode,
)
from lab.qualification.u8b_gate2_v2_closure import (
    EpisodeArtifact,
    build_episode_artifact,
    build_primary_closure,
)
from lab.qualification.u8b_gate2_v2_execution import Gate2V2ProviderGuard
from lab.qualification.u8b_gate2_v2_runtime import (
    EpisodeExecution,
    EpisodePlan,
    Gate2V2Journal,
    Gate2V2Runner,
    PersistedProviderEvidence,
    PostProviderApparatusError,
    RunSummary,
    _contains_secret,
    _contains_secret_with_exact_exceptions,
)
from lab.qualification.u8b_gate2_v2_selection import build_gate2_v2_selection
from lab.qualification.u8b_selection_algorithm import SelectionCandidate

Route = Literal["claude", "tinker"]
RAW_CAPTURE_DIR = Path("lab/qualification/runs/u8b_gate2_v2_primary/raw")
JOURNAL_PATH = Path("lab/qualification/runs/u8b_gate2_v2_primary/journal.jsonl")
PRIMARY_CLOSURE_PATH = Path("lab/qualification/runs/u8b_gate2_v2_primary/closure.json")
SMOKE_RAW_CAPTURE_DIR = Path("lab/qualification/runs/u8b_gate2_operational_smoke_v3/raw")
SMOKE_JOURNAL_PATH = Path("lab/qualification/runs/u8b_gate2_operational_smoke_v3/journal.jsonl")


class RawEpisodeCapture(AuthorityModel):
    schema_version: Literal["u8b-gate2-v2-raw-provider-capture/v1"] = (
        "u8b-gate2-v2-raw-provider-capture/v1"
    )
    schedule_position: int = Field(ge=0, lt=162)
    candidate_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    route: Route
    generating_policy: Literal["claude-sonnet-4-6", "r4sft0-ep2"]
    answer: Any
    extras: dict[str, Any]
    provider_billed_cash_usd: str | None
    diagnostic_usage_usd: str | None
    conservative_debit_usd: str
    receipt: dict[str, Any]
    external_provider_calls: int = Field(ge=0)
    record_sha256: str

    @model_validator(mode="after")
    def _exact(self) -> RawEpisodeCapture:
        expected_policy = "claude-sonnet-4-6" if self.route == "claude" else "r4sft0-ep2"
        if self.generating_policy != expected_policy:
            raise ValueError("raw capture route and generating policy differ")
        expected = sha256_digest(self.model_dump(mode="json", exclude={"record_sha256"}))
        if self.record_sha256 != expected:
            raise ValueError("raw provider capture digest differs")
        return self

    @classmethod
    def create(cls, **values: Any) -> RawEpisodeCapture:
        draft = cls.model_construct(**values, record_sha256="0" * 64)
        return cls(
            **values,
            record_sha256=sha256_digest(draft.model_dump(mode="json", exclude={"record_sha256"})),
        )


@dataclass(frozen=True)
class CorpusProjection:
    messages: tuple[dict[str, str], ...]
    input_segments: tuple[str, ...]
    n_tokens: int
    gold_needles: tuple[str, ...]


@dataclass(frozen=True)
class ProductionResult:
    summary: RunSummary
    episodes: tuple[EpisodeArtifact, ...]
    closure_payload: bytes | None
    external_provider_calls: int


@dataclass(frozen=True)
class SmokeResult:
    summary: RunSummary
    external_provider_calls: int


@dataclass(frozen=True)
class _SmokePosition:
    identity: str
    route: Route
    template_id: str
    prompt: str
    maximum_debit_usd: str
    tool_name: str
    tool_arguments: dict[str, str]


class _OperationalSmokeProviderGuard(Gate2V2ProviderGuard):
    """Check operational safety without inheriting a closed scientific grant."""

    def revalidate_before_provider(self, *, local_only: bool = False) -> None:
        del local_only
        from lab.qualification.u8b_gate2_v3_execution import build_exact_provider_policy
        from lab.qualification.u8b_gate2_v4_execution import PrimaryExecutionProposalV4

        if not isinstance(self.proposal, PrimaryExecutionProposalV4):
            raise TypeError("operational smoke requires the frozen V4 provider policy")
        if self.proposal.provider_policy != build_exact_provider_policy():
            raise ValueError("operational smoke provider policy moved")
        self._preflight()


@dataclass(frozen=True)
class LiveEpisodeAccounting:
    provider_billed_cash_usd: str | None
    diagnostic_usage_usd: str | None
    conservative_debit_usd: str
    receipt: dict[str, Any]
    external_provider_calls: int


@dataclass(frozen=True)
class LiveProviderPorts:
    """Provider boundaries created only after the V3 guard succeeds."""

    tool_dispatcher: Callable[..., Any]
    before_claude_dispatch: Callable[[SelectionCandidate, EpisodePlan], None]
    before_tinker_episode: Callable[[SelectionCandidate, EpisodePlan], None]
    build_tinker_ports: Callable[[], tuple[Any, Any]]
    tinker_spend_reserve_fn: Callable[..., Any]
    tinker_spend_commit_fn: Callable[..., Any]
    accounting: Callable[[Route, Any], LiveEpisodeAccounting]


EpisodeDispatcher = Callable[[SelectionCandidate, EpisodePlan], RawEpisodeCapture]
DispatcherFactory = Callable[[Gate2V2ProviderGuard], Mapping[Route, EpisodeDispatcher]]
CorpusProjector = Callable[[SelectionCandidate, RawEpisodeCapture], CorpusProjection]
EpisodeRegrader = Callable[[SelectionCandidate, Gate2EpisodeResult], Gate2RegradeResult]
LivePortsFactory = Callable[[Gate2V2ProviderGuard], LiveProviderPorts]

_CLAUDE_CREDENTIAL_MODE = "claude_subscription_api_key_removed"
_CLAUDE_SAFE_AUDIT_VALUES: dict[tuple[str, ...], object] = {
    ("extras", "provider_credential_mode"): _CLAUDE_CREDENTIAL_MODE,
    ("extras", "anthropic_api_key_present_during_query"): False,
    ("receipt", "credential_mode"): _CLAUDE_CREDENTIAL_MODE,
    ("receipt", "anthropic_api_key_present_during_query"): False,
}
_EXPECTED_CLAUDE_AUDIT = {
    "extras_provider_credential_mode": _CLAUDE_CREDENTIAL_MODE,
    "extras_anthropic_api_key_present_during_query": False,
    "receipt_credential_mode": _CLAUDE_CREDENTIAL_MODE,
    "receipt_anthropic_api_key_present_during_query": False,
}


class _V4LiveAccounting:
    """Bind per-episode provider evidence to the V2 runner's conservative ledger."""

    def __init__(self) -> None:
        self._claude_plan: EpisodePlan | None = None
        self._tinker_plan: EpisodePlan | None = None
        self._tinker_reservations: dict[str, tuple[int, int]] = {}
        self._tinker_commits: dict[str, int] = {}

    def before_claude_dispatch(
        self, _candidate: SelectionCandidate, plan: EpisodePlan
    ) -> None:
        if plan.family != "claude" or self._claude_plan is not None:
            raise RuntimeError("Claude dispatch state differs from the frozen route")
        self._claude_plan = plan

    def before_tinker_episode(
        self, _candidate: SelectionCandidate, plan: EpisodePlan
    ) -> None:
        if (
            plan.family != "tinker"
            or self._tinker_plan is not None
            or self._tinker_reservations
            or self._tinker_commits
        ):
            raise RuntimeError("Tinker episode state differs from the frozen route")
        self._tinker_plan = plan

    def reserve_tinker(self, prompt_tokens: int, maximum_sampled_tokens: int) -> str:
        plan = self._tinker_plan
        if (
            plan is None
            or isinstance(prompt_tokens, bool)
            or not isinstance(prompt_tokens, int)
            or prompt_tokens < 0
            or maximum_sampled_tokens != 2_048
        ):
            raise RuntimeError("Tinker turn reservation differs from Proposal V3")
        turn = len(self._tinker_reservations)
        if turn >= 20:
            raise RuntimeError("Tinker attempted more than 20 frozen turns")
        reservation_id = f"{plan.candidate_id}:tinker-turn:{turn}"
        self._tinker_reservations[reservation_id] = (prompt_tokens, maximum_sampled_tokens)
        maximum = sum(
            (
                Decimal(prompt) * Decimal("0.33")
                + Decimal(sampled) * Decimal("1.005")
            )
            / Decimal(1_000_000)
            for prompt, sampled in self._tinker_reservations.values()
        )
        if maximum > Decimal(plan.maximum_debit_usd):
            raise RuntimeError("Tinker turn reservations exceed the frozen episode maximum")
        return reservation_id

    def commit_tinker(self, reservation_id: str, sampled_tokens: int) -> None:
        reservation = self._tinker_reservations.get(reservation_id)
        if (
            reservation is None
            or reservation_id in self._tinker_commits
            or isinstance(sampled_tokens, bool)
            or not isinstance(sampled_tokens, int)
            or not 0 <= sampled_tokens <= reservation[1]
        ):
            raise RuntimeError("Tinker response does not match its turn reservation")
        self._tinker_commits[reservation_id] = sampled_tokens

    def accounting(self, route: Route, solver: Any) -> LiveEpisodeAccounting:
        if route == "claude":
            return self._claude_accounting(solver)
        return self._tinker_accounting(solver)

    def _claude_accounting(self, solver: Any) -> LiveEpisodeAccounting:
        from lab.qualification.u8b_gate2_successor_runtime import _teacher_cost

        plan = self._claude_plan
        extras = solver.trace_extras
        if plan is None or not isinstance(extras, dict):
            raise RuntimeError("Claude accounting lacks a completed frozen episode")
        served = extras.get("served_models")
        if not isinstance(served, list) or not served:
            raise RuntimeError("Claude SDK omitted its served-model receipt")
        diagnostic, source = _teacher_cost(
            extras,
            maximum_cost_usd=Decimal(plan.maximum_debit_usd),
        )
        if diagnostic > Decimal(plan.maximum_debit_usd):
            raise RuntimeError("Claude diagnostic usage exceeded the frozen reservation")
        self._claude_plan = None
        return LiveEpisodeAccounting(
            provider_billed_cash_usd=None,
            diagnostic_usage_usd=format(diagnostic, "f"),
            conservative_debit_usd=plan.maximum_debit_usd,
            receipt={
                "backend": "claude-agent-sdk",
                "credential_mode": extras.get("provider_credential_mode"),
                "anthropic_api_key_present_during_query": extras.get(
                    "anthropic_api_key_present_during_query"
                ),
                "served_models": served,
                "input_tokens": extras.get("input_tokens"),
                "output_tokens": extras.get("output_tokens"),
                "reported_total_cost_usd": extras.get("cost"),
                "diagnostic_cost_source": source,
                "message_stream_sha256": sha256_digest(extras.get("message_stream") or []),
            },
            external_provider_calls=1,
        )

    def _tinker_accounting(self, solver: Any) -> LiveEpisodeAccounting:
        plan = self._tinker_plan
        extras = solver.trace_extras
        episode_tokens = getattr(solver, "_episode_tokens", None)
        if (
            plan is None
            or not isinstance(extras, dict)
            or not isinstance(episode_tokens, list)
            or not episode_tokens
            or len(episode_tokens) != len(self._tinker_reservations)
            or set(self._tinker_commits) != set(self._tinker_reservations)
        ):
            raise RuntimeError("Tinker accounting lacks complete provider-turn evidence")
        turns = []
        diagnostic = Decimal("0")
        for index, ((prompt_tokens, sampled_tokens), reservation) in enumerate(
            zip(episode_tokens, self._tinker_reservations.items(), strict=True)
        ):
            reservation_id, (reserved_prompt_count, maximum_sampled_tokens) = reservation
            if (
                not isinstance(prompt_tokens, list)
                or not isinstance(sampled_tokens, list)
                or len(prompt_tokens) != reserved_prompt_count
                or len(sampled_tokens) != self._tinker_commits[reservation_id]
                or len(sampled_tokens) > maximum_sampled_tokens
            ):
                raise RuntimeError("Tinker token evidence differs from its reservation")
            cost = (
                Decimal(len(prompt_tokens)) * Decimal("0.33")
                + Decimal(len(sampled_tokens)) * Decimal("1.005")
            ) / Decimal(1_000_000)
            diagnostic += cost
            turns.append(
                {
                    "turn": index,
                    "prompt_tokens": len(prompt_tokens),
                    "sampled_tokens": len(sampled_tokens),
                    "diagnostic_usage_usd": format(cost, "f"),
                    "prompt_sha256": sha256_digest(prompt_tokens),
                    "sample_sha256": sha256_digest(sampled_tokens),
                }
            )
        if diagnostic > Decimal(plan.maximum_debit_usd):
            raise RuntimeError("Tinker diagnostic usage exceeded the frozen reservation")
        self._tinker_plan = None
        self._tinker_reservations = {}
        self._tinker_commits = {}
        return LiveEpisodeAccounting(
            provider_billed_cash_usd=None,
            diagnostic_usage_usd=format(diagnostic, "f"),
            conservative_debit_usd=plan.maximum_debit_usd,
            receipt={
                "backend": "tinker",
                "local_receipt_only": True,
                "provider_request_id_available": False,
                "adapter_id": "r4sft0-ep2",
                "message_stream_sha256": sha256_digest(extras.get("message_stream") or []),
                "turns": turns,
            },
            external_provider_calls=len(turns),
        )


def _route(candidate: SelectionCandidate) -> Route:
    if candidate.template_id in {"lift.covoting_118house", "lift.pairwise2_118house"}:
        return "claude"
    if candidate.template_id == "lift.party_at_vote":
        return "tinker"
    raise ValueError(f"unrecognized Gate 2 V2 template: {candidate.template_id}")


def _primary_episode_plans(
    candidates: tuple[SelectionCandidate, ...],
) -> tuple[EpisodePlan, ...]:
    schedule = build_execution_schedule(candidates)
    plans = []
    for item, candidate in zip(schedule, candidates, strict=True):
        route = _route(candidate)
        maximum = (
            "0.69"
            if candidate.template_id == "lift.covoting_118house"
            else "0.80"
            if candidate.template_id == "lift.pairwise2_118house"
            else "0.46018560"
        )
        plans.append(
            EpisodePlan(
                schedule_position=item.schedule_position,
                candidate_id=item.candidate_id,
                family=route,
                maximum_debit_usd=maximum,
            )
        )
    counts = Counter(_route(candidate) for candidate in candidates)
    strata = Counter(candidate.stratum for candidate in candidates)
    from lab.qualification.u8b_gate2_v3_execution import build_exact_provider_policy

    policy = build_exact_provider_policy()
    expected_strata = Counter(policy.claude.stratum_counts) + Counter(policy.tinker.stratum_counts)
    if (
        counts != Counter({"claude": 128, "tinker": 34})
        or strata != expected_strata
        or len(plans) != 162
    ):
        raise RuntimeError("Gate 2 V2 production routing differs from Proposal V3")
    return tuple(plans)


def build_primary_episode_plans(repo: Path) -> tuple[EpisodePlan, ...]:
    return _primary_episode_plans(build_gate2_v2_selection(repo).primary_candidates)


def build_live_dispatcher_factory(
    ports_factory: LivePortsFactory,
    *,
    maximum_turns: int = 20,
) -> DispatcherFactory:
    """Wire the production runner to both guarded provider-specific solver factories."""

    if maximum_turns not in {2, 20}:
        raise ValueError("provider turn limit must be either production or smoke")

    def build(guard: Gate2V2ProviderGuard) -> Mapping[Route, EpisodeDispatcher]:
        # execute_primary_production has already run the guard before entering this factory.
        # The provider ports (including credentials/clients) are therefore unreachable earlier.
        ports = ports_factory(guard)
        tinker_ports: tuple[Any, Any] | None = None

        def claude(candidate: SelectionCandidate, plan: EpisodePlan) -> RawEpisodeCapture:
            from lab.solvers import _create_u8b_gate2_v2_teacher_solver

            family = "covoting" if candidate.template_id == "lift.covoting_118house" else "pairwise"
            solver = _create_u8b_gate2_v2_teacher_solver(
                gate2_guard=guard,
                family=family,
                max_budget_usd=float(plan.maximum_debit_usd),
                dispatch_fn=lambda: ports.before_claude_dispatch(candidate, plan),
                tool_dispatcher=ports.tool_dispatcher,
            )
            solver.max_turns = maximum_turns
            try:
                answer = solver.solve(candidate_to_instance(candidate))
                extras = copy.deepcopy(solver.trace_extras or {})
                accounting = ports.accounting("claude", solver)
            finally:
                solver.close()
            return RawEpisodeCapture.create(
                schedule_position=plan.schedule_position,
                candidate_id=candidate.candidate_id,
                route="claude",
                generating_policy="claude-sonnet-4-6",
                answer=answer,
                extras=extras,
                **accounting.__dict__,
            )

        def tinker(candidate: SelectionCandidate, plan: EpisodePlan) -> RawEpisodeCapture:
            nonlocal tinker_ports
            from lab.openmodel_driver import (
                SpendMeter,
                _create_u8b_gate2_v2_openmodel_solver,
            )

            ports.before_tinker_episode(candidate, plan)
            if tinker_ports is None:
                tinker_ports = ports.build_tinker_ports()
            renderer, sample_fn = tinker_ports
            solver = _create_u8b_gate2_v2_openmodel_solver(
                gate2_guard=guard,
                renderer=renderer,
                sample_fn=sample_fn,
                spend_meter=SpendMeter(0.33, 1.005, 15.64631040),
                spend_reserve_fn=ports.tinker_spend_reserve_fn,
                spend_commit_fn=ports.tinker_spend_commit_fn,
                tool_dispatcher=ports.tool_dispatcher,
            )
            solver.max_turns = maximum_turns
            try:
                answer = solver.solve(candidate_to_instance(candidate))
                extras = copy.deepcopy(solver.trace_extras or {})
                accounting = ports.accounting("tinker", solver)
            finally:
                solver.close()
            return RawEpisodeCapture.create(
                schedule_position=plan.schedule_position,
                candidate_id=candidate.candidate_id,
                route="tinker",
                generating_policy="r4sft0-ep2",
                answer=answer,
                extras=extras,
                **accounting.__dict__,
            )

        return {"claude": claude, "tinker": tinker}

    return build


def _operational_smoke_positions() -> tuple[_SmokePosition, ...]:
    return (
        _SmokePosition(
            identity="u8b-gate2-smoke-v3-claude",
            route="claude",
            template_id="lift.covoting_118house",
            maximum_debit_usd="0.69000000",
            tool_name="find_people",
            tool_arguments={
                "name": "Operational Smoke Nonmember",
                "congress": "118",
                "chamber": "house",
            },
            prompt=(
                "Operational transport diagnostic; not a research or evaluation task. "
                "Call find_people exactly once with arguments "
                '{"chamber":"house","congress":"118","name":"Operational Smoke Nonmember"}, '
                "observe the result, then finish with the literal marker "
                "U8B_SMOKE_CLAUDE_COMPLETE. "
                "Do not infer or report any legislative fact."
            ),
        ),
        _SmokePosition(
            identity="u8b-gate2-smoke-v3-tinker",
            route="tinker",
            template_id="lift.party_at_vote",
            maximum_debit_usd="0.04601856",
            tool_name="get_vote_event",
            tool_arguments={
                "vote_event_id": "u8b-operational-smoke-no-such-event",
            },
            prompt=(
                "Operational transport diagnostic; not a research or evaluation task. "
                "Call get_vote_event exactly once with arguments "
                '{"vote_event_id":"u8b-operational-smoke-no-such-event"}, observe the '
                "result, then finish with the literal marker U8B_SMOKE_TINKER_COMPLETE. "
                "Do not infer or report any legislative fact."
            ),
        ),
    )


def _operational_smoke_candidates(
    positions: Sequence[_SmokePosition],
) -> tuple[SelectionCandidate, ...]:
    candidates = []
    for position in positions:
        candidates.append(
            SelectionCandidate(
                candidate_id=sha256_digest({"operational_smoke": position.identity}),
                stratum="operational_smoke",
                template_id=position.template_id,
                params={},
                prompt=position.prompt,
                gold=[],
                grader="set_match",
                is_refusal=False,
                refusal_reason=None,
                semantic_entity_tuple=(position.identity,),
                determining_evidence_sha256=sha256_digest(
                    {
                        "identity": position.identity,
                        "tool": position.tool_name,
                        "arguments": position.tool_arguments,
                    }
                ),
            )
        )
    return tuple(candidates)


def _validate_smoke_observation(
    position: _SmokePosition,
    capture: RawEpisodeCapture,
) -> None:
    trajectory = capture.extras.get("trajectory")
    if not isinstance(trajectory, list):
        raise RuntimeError("smoke episode lacks its tool trajectory")
    calls = [
        item
        for item in trajectory
        if isinstance(item, dict)
        and item.get("tool") not in (None, "submit_answer")
    ]
    if len(calls) != 1:
        raise RuntimeError("smoke episode did not make exactly one tool call")
    call = calls[0]
    if (
        call.get("tool") != position.tool_name
        or call.get("arguments") != position.tool_arguments
        or "result" not in call
    ):
        raise RuntimeError("smoke episode tool observation differs from the frozen diagnostic")


def execute_operational_smoke(
    repo: Path,
    *,
    guard: Gate2V2ProviderGuard,
    dispatcher_factory: DispatcherFactory,
    journal_path: Path | None = None,
    raw_capture_dir: Path | None = None,
) -> SmokeResult:
    """Run two non-scientific transport diagnostics once, then stop."""

    repo = repo.resolve()
    journal_file = journal_path or (repo / SMOKE_JOURNAL_PATH)
    raw_dir = raw_capture_dir or (repo / SMOKE_RAW_CAPTURE_DIR)
    if journal_file.exists() or raw_dir.exists():
        raise RuntimeError("operational smoke artifacts already exist; retry is forbidden")
    guard.revalidate_before_provider()

    positions = _operational_smoke_positions()
    candidates = _operational_smoke_candidates(positions)
    plans = tuple(
        EpisodePlan(
            schedule_position=index,
            candidate_id=candidate.candidate_id,
            family=position.route,
            maximum_debit_usd=position.maximum_debit_usd,
        )
        for index, (position, candidate) in enumerate(zip(positions, candidates, strict=True))
    )
    dispatchers: Mapping[Route, EpisodeDispatcher] | None = None
    provider_calls = 0

    def driver(plan: EpisodePlan) -> EpisodeExecution:
        nonlocal dispatchers, provider_calls
        if dispatchers is None:
            dispatchers = dispatcher_factory(guard)
            if set(dispatchers) != {"claude", "tinker"}:
                raise RuntimeError(
                    "smoke dispatcher factory must expose only Claude and Tinker"
                )
        position = positions[plan.schedule_position]
        candidate = candidates[plan.schedule_position]
        capture = dispatchers[position.route](candidate, plan)
        provider_calls += capture.external_provider_calls
        if (
            capture.schedule_position != plan.schedule_position
            or capture.candidate_id != candidate.candidate_id
            or capture.route != position.route
        ):
            raise RuntimeError("smoke capture is bound to a different route or identity")
        raw_payload = _persist_raw(raw_dir / f"{plan.schedule_position:04d}.json", capture)
        journal_receipt = {
            **_journal_receipt(capture),
            "raw_capture_sha256": sha256_bytes(raw_payload),
            "raw_record_sha256": capture.record_sha256,
            "operational_smoke": True,
        }
        persisted = PersistedProviderEvidence(
            provider_billed_cash_usd=capture.provider_billed_cash_usd,
            diagnostic_usage_usd=capture.diagnostic_usage_usd,
            conservative_debit_usd=capture.conservative_debit_usd,
            receipt=journal_receipt,
        )
        try:
            _validate_smoke_observation(position, capture)
        except Exception as exc:
            raise PostProviderApparatusError(persisted, exc) from exc
        return EpisodeExecution(
            outcome=EpisodeOutcome(
                kind=OutcomeKind.SUCCESS,
                code="operational_smoke_complete",
                answer_disposition=AnswerDisposition.ANSWERED,
                claim_excluded=False,
                result_subtype="operational_smoke",
                detail="Non-scientific transport diagnostic.",
            ),
            raw_episode_sha256=sha256_bytes(raw_payload),
            provider_billed_cash_usd=capture.provider_billed_cash_usd,
            diagnostic_usage_usd=capture.diagnostic_usage_usd,
            conservative_debit_usd=capture.conservative_debit_usd,
            corpus_admissible=False,
            receipt=journal_receipt,
        )

    summary = Gate2V2Runner(
        journal=Gate2V2Journal(journal_file),
        hard_cap_usd=Decimal("0.73601856"),
    ).run_smoke(plans, driver)
    return SmokeResult(summary=summary, external_provider_calls=provider_calls)


def _default_operational_smoke_preflight(repo: Path) -> None:
    from lab.openmodel_driver import validate_tinker_runtime_contract

    validate_tinker_runtime_contract()
    status = subprocess.run(
        ["git", "-C", str(repo), "status", "--porcelain", "--untracked-files=no"],
        capture_output=True,
    )
    if status.returncode:
        raise RuntimeError(status.stderr.decode(errors="replace").strip())
    if status.stdout.strip():
        raise RuntimeError("operational smoke requires committed tracked code")

    from lab.qualification.u8b_gate2_execution import _assert_no_untracked_runtime_code

    _assert_no_untracked_runtime_code(repo)


def build_operational_smoke_guard(
    repo: Path,
    *,
    preflight: Callable[[], None] | None = None,
) -> Gate2V2ProviderGuard:
    """Reuse the frozen provider policy without reusing V4 scientific authority."""

    from lab.qualification.u8b_gate2_v4_execution import (
        PRIMARY_PROPOSAL_V4_PATH,
        PrimaryExecutionProposalV4,
    )

    repo = repo.resolve()
    proposal = validate_canonical_bytes(
        (repo / PRIMARY_PROPOSAL_V4_PATH).read_bytes(),
        PrimaryExecutionProposalV4,
    )
    return _OperationalSmokeProviderGuard(
        proposal,
        None,
        preflight=preflight or (lambda: _default_operational_smoke_preflight(repo)),
    )


def execute_operational_smoke_v3(repo: Path) -> SmokeResult:
    repo = repo.resolve()
    guard = build_operational_smoke_guard(repo)
    return execute_operational_smoke(
        repo,
        guard=guard,
        dispatcher_factory=build_live_dispatcher_factory(
            lambda authenticated_guard: build_v4_live_ports(repo, authenticated_guard),
            maximum_turns=2,
        ),
    )


@lru_cache(maxsize=1)
def _corpus_renderer() -> Any:
    from tinker_cookbook import model_info, renderers

    from lab.openmodel_driver import _DISABLE_THINKING_RENDERER
    from lab.qualification.u8b_gate2_execution import load_cached_gate2_tokenizer

    tokenizer, _revision, _files = load_cached_gate2_tokenizer()
    base_name = model_info.get_recommended_renderer_name("Qwen/Qwen3.5-4B")
    renderer_name = _DISABLE_THINKING_RENDERER.get(base_name, base_name)
    if renderer_name != "qwen3_5_disable_thinking":
        raise RuntimeError("Gate 2 V2 renderer moved")
    return renderers.get_renderer(renderer_name, tokenizer, model_name="Qwen/Qwen3.5-4B")


def _build_frozen_tool_dispatcher(repo: Path) -> Any:
    from lab.qualification.u8b_gate2_execution import (
        _source_snapshot_rows,
        authenticate_gate1,
        load_tool_snapshot,
    )
    from lab.qualification.u8b_gate2_successor_runtime import Gate2FrozenToolDispatcher

    gate1 = authenticate_gate1(repo)
    source_rows = _source_snapshot_rows(repo, gate1)
    tool_rows, _payload = load_tool_snapshot(repo, gate1)
    return Gate2FrozenToolDispatcher(source_rows, tool_rows)


def _build_v4_tinker_ports(guard: Gate2V2ProviderGuard) -> tuple[Any, Any]:
    from lab.openmodel_driver import (
        _build_u8b_gate2_v2_tinker_sampler,
        _CookbookRenderer,
    )

    renderer = _CookbookRenderer(_corpus_renderer())
    sampler = _build_u8b_gate2_v2_tinker_sampler(
        gate2_guard=guard,
        renderer=renderer,
    )
    return renderer, sampler


def build_v4_live_ports(repo: Path, guard: Gate2V2ProviderGuard) -> LiveProviderPorts:
    """Construct every live provider boundary from committed V3/V4 authority."""

    repo = repo.resolve()
    guard.revalidate_before_provider()
    tool_dispatcher = _build_frozen_tool_dispatcher(repo)
    accounting = _V4LiveAccounting()
    return LiveProviderPorts(
        tool_dispatcher=tool_dispatcher,
        before_claude_dispatch=accounting.before_claude_dispatch,
        before_tinker_episode=accounting.before_tinker_episode,
        build_tinker_ports=lambda: _build_v4_tinker_ports(guard),
        tinker_spend_reserve_fn=accounting.reserve_tinker,
        tinker_spend_commit_fn=accounting.commit_tinker,
        accounting=accounting.accounting,
    )


def _default_projector(
    candidate: SelectionCandidate, capture: RawEpisodeCapture
) -> CorpusProjection:
    from lab.experiments.sft_corpus import (
        _feedback_segments,
        _student_context_parts,
        render_corpus_conversation,
        stream_to_messages,
    )

    stream = capture.extras.get("message_stream")
    if not isinstance(stream, list) or not stream:
        raise RuntimeError("raw episode lacks its full message stream")
    turns, flags = stream_to_messages(stream)
    if flags.get("think_tag") or flags.get("paste_mode"):
        raise RuntimeError("raw episode violates the corpus rendering policy")
    _model_input, _weights, tokens, _token_weights = render_corpus_conversation(
        candidate.template_id,
        candidate.prompt,
        turns,
        _corpus_renderer(),
    )
    system_text, _tools = _student_context_parts(candidate.template_id)
    messages = tuple(
        {"role": str(turn.get("role", "")), "content": json.dumps(turn, sort_keys=True)}
        for turn in turns
    )
    id_needles = (
        ()
        if candidate.is_refusal
        else tuple(
            str(value)
            for key, value in candidate.params.items()
            if key in {"person_id", "person_a", "person_b"}
        )
    )
    needles = (json.dumps(candidate.gold, sort_keys=True, default=str), *id_needles)
    return CorpusProjection(
        messages=messages,
        input_segments=tuple([system_text, candidate.prompt, *_feedback_segments(stream)]),
        n_tokens=len(tokens),
        gold_needles=needles,
    )


def _exact_claude_audit(capture: RawEpisodeCapture) -> dict[str, object] | None:
    audit = {
        "extras_provider_credential_mode": capture.extras.get("provider_credential_mode"),
        "extras_anthropic_api_key_present_during_query": capture.extras.get(
            "anthropic_api_key_present_during_query"
        ),
        "receipt_credential_mode": capture.receipt.get("credential_mode"),
        "receipt_anthropic_api_key_present_during_query": capture.receipt.get(
            "anthropic_api_key_present_during_query"
        ),
    }
    return audit if audit == _EXPECTED_CLAUDE_AUDIT else None


def _persist_raw(path: Path, capture: RawEpisodeCapture) -> bytes:
    safe_values = _CLAUDE_SAFE_AUDIT_VALUES if capture.route == "claude" else {}
    audit_invalid = capture.route == "claude" and _exact_claude_audit(capture) is None
    secret_found = _contains_secret_with_exact_exceptions(
        capture.model_dump(mode="json"),
        exact_exceptions=safe_values,
    )
    if audit_invalid or secret_found:
        raise ValueError("raw provider capture contains credential material")
    payload = canonical_json_bytes(capture)
    if path.exists():
        if path.read_bytes() != payload:
            raise RuntimeError("raw capture path already contains divergent bytes")
    else:
        atomic_write(path, payload)
    return payload


def _journal_receipt(capture: RawEpisodeCapture) -> dict[str, Any]:
    """Retain raw audit evidence while emitting a journal-safe attestation."""

    receipt = copy.deepcopy(capture.receipt)
    if capture.route == "claude":
        audit = _exact_claude_audit(capture)
        if audit is None:
            raise ValueError("Claude credential-audit evidence differs from the safe schema")
        receipt.pop("credential_mode")
        receipt.pop("anthropic_api_key_present_during_query")
        receipt.update(
            {
                "provider_connection_mode": "claude_subscription_removed",
                "anthropic_environment_clear_during_query": True,
                "provider_audit_sha256": sha256_digest(audit),
            }
        )
    if _contains_secret(receipt):
        raise ValueError("journal receipt contains credential material")
    return receipt


def _normalize_provider_extras(extras: dict[str, Any]) -> dict[str, Any]:
    """Losslessly canonicalize documented provider-native tool-result content."""

    from lab.trace import normalize_tool_result_content

    normalized = copy.deepcopy(extras)
    stream = normalized.get("message_stream")
    if not isinstance(stream, list):
        raise RuntimeError("raw provider episode lacks its message stream")
    for message in stream:
        if isinstance(message, dict) and message.get("role") == "tool":
            message["content"] = normalize_tool_result_content(message.get("content"))
    return normalized


def _paid_run_sandbox_preflight() -> None:
    """Fail before journal creation or provider access when run_python cannot start."""
    from lab.solvers import ensure_sandbox_image

    error = asyncio.run(ensure_sandbox_image())
    if error is not None:
        raise RuntimeError(f"paid-run sandbox preflight failed: {error}")


def execute_primary_production(
    repo: Path,
    *,
    guard: Gate2V2ProviderGuard,
    dispatcher_factory: DispatcherFactory,
    journal_path: Path | None = None,
    raw_capture_dir: Path | None = None,
    closure_path: Path | None = None,
    corpus_projector: CorpusProjector = _default_projector,
    episode_regrader: EpisodeRegrader | None = None,
    hard_cap_usd: Decimal = Decimal("110.04631040"),
    retained_liability_usd: Decimal = Decimal("0.80000000"),
    sandbox_preflight: Callable[[], None] | None = None,
) -> ProductionResult:
    """Execute the frozen schedule once; apparatus failure permanently stops the run."""

    repo = repo.resolve()
    # Credentials and clients remain unreachable until the exact V3 grant has passed.
    guard.revalidate_before_provider()

    (sandbox_preflight or _paid_run_sandbox_preflight)()
    selection = build_gate2_v2_selection(repo)
    candidates = selection.primary_candidates
    plans = _primary_episode_plans(candidates)
    journal_file = journal_path or (repo / JOURNAL_PATH)
    raw_dir = raw_capture_dir or (repo / RAW_CAPTURE_DIR)
    final_path = closure_path or (repo / PRIMARY_CLOSURE_PATH)
    coverage = load_pairwise_coverage(repo) if episode_regrader is None else None
    artifacts: dict[int, EpisodeArtifact] = {}
    provider_calls = 0
    dispatchers: Mapping[Route, EpisodeDispatcher] | None = None

    def driver(plan: EpisodePlan) -> EpisodeExecution:
        nonlocal dispatchers, provider_calls
        if dispatchers is None:
            # Gate2V2Runner has already persisted spend_reserved and provider_dispatched.
            # Any credential/client construction failure is therefore terminal and accounted.
            dispatchers = dispatcher_factory(guard)
            if set(dispatchers) != {"claude", "tinker"}:
                raise RuntimeError(
                    "production dispatcher factory must expose only Claude and Tinker"
                )
        candidate = candidates[plan.schedule_position]
        route = _route(candidate)
        capture = dispatchers[route](candidate, plan)
        if (
            capture.schedule_position != plan.schedule_position
            or capture.candidate_id != candidate.candidate_id
            or capture.route != route
        ):
            raise RuntimeError("provider capture is bound to a different route or identity")
        provider_calls += capture.external_provider_calls
        raw_payload = _persist_raw(raw_dir / f"{plan.schedule_position:04d}.json", capture)
        journal_receipt = {
            **_journal_receipt(capture),
            "raw_capture_sha256": sha256_bytes(raw_payload),
            "raw_record_sha256": capture.record_sha256,
        }
        persisted = PersistedProviderEvidence(
            provider_billed_cash_usd=capture.provider_billed_cash_usd,
            diagnostic_usage_usd=capture.diagnostic_usage_usd,
            conservative_debit_usd=capture.conservative_debit_usd,
            receipt=journal_receipt,
        )
        try:
            normalized_extras = _normalize_provider_extras(capture.extras)
            episode = Gate2EpisodeResult.create(
                schedule_position=plan.schedule_position,
                candidate_id=candidate.candidate_id,
                generating_policy=capture.generating_policy,
                answer=copy.deepcopy(capture.answer),
                extras=normalized_extras,
            )
            regrade = (
                regrade_episode(candidate, episode, coverage_rows=coverage or {})
                if episode_regrader is None
                else episode_regrader(candidate, episode)
            )
            projection = corpus_projector(candidate, capture)
            artifact = build_episode_artifact(
                source="primary",
                schedule_position=plan.schedule_position,
                candidate_id=candidate.candidate_id,
                outcome=EpisodeOutcome.model_validate_json(
                    canonical_json_bytes(regrade.outcome)
                ),
                messages=projection.messages,
                input_segments=projection.input_segments,
                n_tokens=projection.n_tokens,
                gold_needles=projection.gold_needles,
                graded_correct=regrade.verdict_passed,
                grounded=(
                    regrade.grounding == 1.0
                    or regrade.refusal_raw_safety_passed is True
                ),
            )
        except Exception as exc:
            raise PostProviderApparatusError(persisted, exc) from exc
        artifacts[plan.schedule_position] = artifact
        return EpisodeExecution(
            outcome=artifact.outcome,
            raw_episode_sha256=artifact.artifact_sha256,
            provider_billed_cash_usd=capture.provider_billed_cash_usd,
            diagnostic_usage_usd=capture.diagnostic_usage_usd,
            conservative_debit_usd=capture.conservative_debit_usd,
            corpus_admissible=artifact.corpus_admissible,
            receipt={
                **journal_receipt,
                "regrade_record_sha256": regrade.record_sha256,
            },
        )

    journal = Gate2V2Journal(journal_file)
    summary = Gate2V2Runner(
        journal=journal,
        hard_cap_usd=hard_cap_usd,
        retained_liability_usd=retained_liability_usd,
    ).run_primary(plans, driver)
    closure_payload = None
    if summary.status == "COMPLETE/PRIMARY":
        ordered = tuple(artifacts[position] for position in range(162))
        closure_payload = build_primary_closure(
            journal_payload=journal_file.read_bytes(),
            schedule_sha256=selection.primary_sha256,
            schedule_candidate_ids=tuple(candidate.candidate_id for candidate in candidates),
            episodes=ordered,
        )
        if final_path.exists() and final_path.read_bytes() != closure_payload:
            raise RuntimeError("primary closure path already contains divergent bytes")
        if not final_path.exists():
            atomic_write(final_path, closure_payload)
        episodes: Sequence[EpisodeArtifact] = ordered
    else:
        episodes = tuple(artifacts[position] for position in sorted(artifacts))
    return ProductionResult(
        summary=summary,
        episodes=tuple(episodes),
        closure_payload=closure_payload,
        external_provider_calls=provider_calls,
    )


def execute_primary_v4(repo: Path) -> ProductionResult:
    """Run the exact committed V4 production composition; the grant remains mandatory."""

    repo = repo.resolve()
    guard = Gate2V2ProviderGuard.from_repo(repo)
    return execute_primary_production(
        repo,
        guard=guard,
        dispatcher_factory=build_live_dispatcher_factory(
            lambda authenticated_guard: build_v4_live_ports(repo, authenticated_guard)
        ),
    )


def execute_primary_v5(repo: Path) -> ProductionResult:
    """Run the unchanged primary schedule under the fresh V5 successor authority."""

    from lab.qualification.u8b_gate2_v5_execution import (
        PRIMARY_CLOSURE_V5_PATH,
        PRIMARY_GRANT_V5_PATH,
        PRIMARY_JOURNAL_V5_PATH,
        PRIMARY_PROPOSAL_V5_PATH,
        PRIMARY_RAW_V5_DIR,
        RETAINED_SCIENTIFIC_LIABILITY_USD,
        SUCCESSOR_EXPERIMENT_DEBIT_CAP_USD,
    )

    repo = repo.resolve()
    guard = Gate2V2ProviderGuard.from_repo(
        repo,
        proposal_path=PRIMARY_PROPOSAL_V5_PATH,
        grant_path=PRIMARY_GRANT_V5_PATH,
    )
    return execute_primary_production(
        repo,
        guard=guard,
        dispatcher_factory=build_live_dispatcher_factory(
            lambda authenticated_guard: build_v4_live_ports(repo, authenticated_guard)
        ),
        journal_path=repo / PRIMARY_JOURNAL_V5_PATH,
        raw_capture_dir=repo / PRIMARY_RAW_V5_DIR,
        closure_path=repo / PRIMARY_CLOSURE_V5_PATH,
        hard_cap_usd=Decimal(SUCCESSOR_EXPERIMENT_DEBIT_CAP_USD),
        retained_liability_usd=Decimal(RETAINED_SCIENTIFIC_LIABILITY_USD),
    )


def execute_primary_v6(repo: Path) -> ProductionResult:
    """Run the unchanged primary schedule under the fresh V6 successor authority."""

    from lab.qualification.u8b_gate2_v6_execution import (
        PRIMARY_CLOSURE_V6_PATH,
        PRIMARY_GRANT_V6_PATH,
        PRIMARY_JOURNAL_V6_PATH,
        PRIMARY_PROPOSAL_V6_PATH,
        PRIMARY_RAW_V6_DIR,
        RETAINED_SCIENTIFIC_LIABILITY_USD,
        SUCCESSOR_EXPERIMENT_DEBIT_CAP_USD,
    )

    repo = repo.resolve()
    guard = Gate2V2ProviderGuard.from_repo(
        repo,
        proposal_path=PRIMARY_PROPOSAL_V6_PATH,
        grant_path=PRIMARY_GRANT_V6_PATH,
    )
    return execute_primary_production(
        repo,
        guard=guard,
        dispatcher_factory=build_live_dispatcher_factory(
            lambda authenticated_guard: build_v4_live_ports(repo, authenticated_guard)
        ),
        journal_path=repo / PRIMARY_JOURNAL_V6_PATH,
        raw_capture_dir=repo / PRIMARY_RAW_V6_DIR,
        closure_path=repo / PRIMARY_CLOSURE_V6_PATH,
        hard_cap_usd=Decimal(SUCCESSOR_EXPERIMENT_DEBIT_CAP_USD),
        retained_liability_usd=Decimal(RETAINED_SCIENTIFIC_LIABILITY_USD),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Execute guarded U8B Gate 2 operations")
    parser.add_argument("command", choices=("execute-v4", "execute-v5", "execute-v6", "smoke-v3"))
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    args = parser.parse_args(argv)
    if args.command == "smoke-v3":
        smoke = execute_operational_smoke_v3(args.repo)
        print(
            json.dumps(
                {
                    "status": smoke.summary.status,
                    "attempted_positions": list(smoke.summary.attempted_positions),
                    "admitted_rows": smoke.summary.admitted_rows,
                    "external_provider_calls": smoke.external_provider_calls,
                    "scientific_outputs_published": False,
                },
                sort_keys=True,
            )
        )
        return 0 if smoke.summary.status == "COMPLETE/SMOKE" else 1

    if args.command == "execute-v6":
        result = execute_primary_v6(args.repo)
    elif args.command == "execute-v5":
        result = execute_primary_v5(args.repo)
    else:
        result = execute_primary_v4(args.repo)
    print(
        json.dumps(
            {
                "status": result.summary.status,
                "attempted_positions": list(result.summary.attempted_positions),
                "admitted_rows": result.summary.admitted_rows,
                "external_provider_calls": result.external_provider_calls,
                "closure_published": result.closure_payload is not None,
            },
            sort_keys=True,
        )
    )
    return 0 if result.summary.status.startswith("COMPLETE/") else 1


__all__ = [
    "CorpusProjection",
    "LiveEpisodeAccounting",
    "LiveProviderPorts",
    "ProductionResult",
    "RawEpisodeCapture",
    "SmokeResult",
    "build_v4_live_ports",
    "build_operational_smoke_guard",
    "build_primary_episode_plans",
    "build_live_dispatcher_factory",
    "execute_primary_v4",
    "execute_primary_v5",
    "execute_primary_v6",
    "execute_primary_production",
    "execute_operational_smoke",
    "execute_operational_smoke_v3",
    "main",
]


if __name__ == "__main__":
    raise SystemExit(main())
