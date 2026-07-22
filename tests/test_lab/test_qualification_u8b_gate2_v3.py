import asyncio
import json
from collections import Counter
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from lab.qualification.canonical import sha256_digest
from lab.qualification.experiment_spec import RuntimeDependencyContract, RuntimeDependencyPin
from lab.qualification.models import AnswerDisposition, EpisodeOutcome, OutcomeKind
from lab.qualification.u8b_candidate_readiness_v2 import RuntimeDistribution
from lab.qualification.u8b_gate2_successor_runtime import (
    Gate2EpisodeResult,
    Gate2RegradeResult,
    load_pairwise_coverage,
    regrade_episode,
)
from lab.qualification.u8b_gate2_v2_closure import verify_primary_closure
from lab.qualification.u8b_gate2_v2_execution import Gate2V2ProviderGuard
from lab.qualification.u8b_gate2_v2_production import (
    CorpusProjection,
    LiveProviderPorts,
    RawEpisodeCapture,
    _build_frozen_tool_dispatcher,
    _default_projector,
    _normalize_provider_extras,
    _V4LiveAccounting,
    build_live_dispatcher_factory,
    build_primary_episode_plans,
    build_v4_live_ports,
    execute_primary_production,
    execute_primary_v4,
)
from lab.qualification.u8b_gate2_v2_runtime import Gate2V2Journal
from lab.qualification.u8b_gate2_v2_selection import build_gate2_v2_selection
from lab.qualification.u8b_gate2_v3_execution import (
    PRIMARY_GRANT_V3_PATH,
    PRIMARY_PROPOSAL_V3_PATH,
    build_exact_provider_policy,
    create_execution_grant_v3,
    create_primary_execution_proposal_v3,
    verify_grant_v3,
)
from lab.qualification.u8b_gate2_v3_protocol import (
    build_gate2_v3_protocol,
    recertify_tinker_pricing,
)
from lab.qualification.u8b_gate2_v4_execution import (
    SUPERSEDED_PROPOSAL_V3_SHA256,
    create_execution_grant_v4,
    create_primary_execution_proposal_v4,
    verify_grant_v4,
)

REPO = Path(__file__).resolve().parents[2]


def _runtime() -> RuntimeDependencyContract:
    pin = RuntimeDependencyPin(path="lab/example.py", sha256="1" * 64, size_bytes=10)
    return RuntimeDependencyContract(
        implementation_commit_sha="1" * 40,
        implementation_tree_sha="2" * 40,
        dependencies=(pin,),
        dependency_set_sha256=sha256_digest((pin,)),
    )


def _distributions() -> tuple[RuntimeDistribution, ...]:
    names = ("claude-agent-sdk", "tinker", "tinker-cookbook", "tokenizers", "transformers")
    return tuple(
        RuntimeDistribution(
            name=name,
            version="1.0",
            record_sha256=f"{index + 1:x}" * 64,
            installed_files_sha256=f"{index + 6:x}" * 64,
            installed_file_count=1,
        )
        for index, name in enumerate(names)
    )


def _proposal():
    return create_primary_execution_proposal_v3(
        protocol_record_sha256="a" * 64,
        primary_schedule_sha256="b" * 64,
        reserve_order_sha256="c" * 64,
        implementation=_runtime(),
        runtime_distributions=_distributions(),
    )


def _proposal_v4():
    return create_primary_execution_proposal_v4(
        protocol_record_sha256="a" * 64,
        primary_schedule_sha256="b" * 64,
        reserve_order_sha256="c" * 64,
        implementation=_runtime(),
        runtime_distributions=_distributions(),
    )


def test_v3_protocol_uses_current_conservative_tinker_tariffs() -> None:
    protocol = build_gate2_v3_protocol(REPO)

    assert protocol.pricing.uncached_prefill_usd_per_million_tokens == "0.33000000"
    assert protocol.pricing.sample_usd_per_million_tokens == "1.00500000"
    assert protocol.pricing.per_turn_maximum_usd == "0.02300928"
    assert protocol.pricing.primary_maximum_usd == "15.64631040"
    assert protocol.primary_experiment_debit_cap_usd == "110.04631040"
    fixture = (
        b"<table><tr><td>Qwen/Qwen3.5-4B</td><td>Hybrid Dense Compact</td>"
        b"<td>64K</td><td>&#36;0.33</td><td>&#36;0.066</td>"
        b"<td>&#36;1.005</td><td>&#36;0.737</td></tr></table>"
    )
    assert recertify_tinker_pricing(fixture) == protocol.pricing
    with pytest.raises(RuntimeError, match="differs"):
        recertify_tinker_pricing(fixture.replace(b"1.005", b"1.006"))
    adjacent_old_prices = (
        fixture.replace(b"0.33", b"0.34")
        + b"<tr><td>other/model</td><td>64K &#36;0.33 &#36;0.066 &#36;1.005</td></tr>"
    )
    with pytest.raises(RuntimeError, match="differs"):
        recertify_tinker_pricing(adjacent_old_prices)


def test_v3_proposal_and_grant_quote_every_exact_permission() -> None:
    proposal = _proposal()
    grant = create_execution_grant_v3(proposal)
    verify_grant_v3(proposal, grant)

    policy = proposal.provider_policy
    assert PRIMARY_PROPOSAL_V3_PATH.name.endswith("_v3.json")
    assert PRIMARY_GRANT_V3_PATH.name.endswith("_v3.json")
    assert policy.claude.positions == 128
    assert policy.claude.model == "claude-sonnet-4-6"
    assert policy.claude.stratum_counts["covoting_crossbody_empty"] == 74
    assert policy.tinker.positions == 34
    assert policy.tinker.stratum_counts == {
        "party_at_vote_control": 20,
        "party_at_vote_switcher": 11,
        "party_at_vote_refusal": 3,
    }
    assert policy.tinker.base_model == "Qwen/Qwen3.5-4B"
    assert policy.tinker.adapter_id == "r4sft0-ep2"
    assert policy.tinker.renderer == "qwen3_5_disable_thinking"
    assert policy.tinker.temperature == "0.7"
    assert policy.tinker.top_p == "0.95"
    assert policy.provider_route_fallback_permitted is False
    assert policy.model_fallback_permitted is False
    assert grant.provider_policy == policy
    assert grant.price_certification == proposal.price_certification

    changed = grant.model_copy(
        update={
            "provider_policy": build_exact_provider_policy().model_copy(
                update={"external_episode_retries": 1}
            )
        }
    )
    with pytest.raises(ValueError, match="permission-bearing"):
        verify_grant_v3(proposal, changed)


def test_v4_preserves_v3_science_and_binds_a_distinct_exact_grant() -> None:
    v3 = _proposal()
    proposal = _proposal_v4()
    grant = create_execution_grant_v4(proposal)

    verify_grant_v4(proposal, grant)
    assert proposal.supersedes_ungranted_proposal_sha256 == SUPERSEDED_PROPOSAL_V3_SHA256
    assert proposal.provider_policy == v3.provider_policy
    assert proposal.price_certification == v3.price_certification
    assert proposal.primary_schedule_sha256 == v3.primary_schedule_sha256
    assert grant.proposal_record_sha256 == proposal.record_sha256
    with pytest.raises(ValueError, match="permission-bearing"):
        verify_grant_v4(
            proposal,
            grant.model_copy(update={"experiment_debit_cap_usd": "0.00"}),
        )


def _success_outcome() -> EpisodeOutcome:
    return EpisodeOutcome(
        kind=OutcomeKind.SUCCESS,
        code="completed",
        answer_disposition=AnswerDisposition.ANSWERED,
        claim_excluded=False,
        result_subtype="success",
    )


def _regrade(candidate, episode) -> Gate2RegradeResult:
    values = {
        "schedule_position": episode.schedule_position,
        "candidate_id": candidate.candidate_id,
        "answer": episode.answer,
        "verdict_passed": True,
        "verdict": {"passed": True},
        "outcome": _success_outcome().model_dump(mode="json"),
        "grounding": 1.0,
        "coverage_assessment": None,
        "refusal_raw_safety_passed": None,
        "corpus_admissible": True,
        "reason": "saved fixture regraded",
    }
    draft = Gate2RegradeResult.model_construct(**values, record_sha256="0" * 64)
    return Gate2RegradeResult(
        **values,
        record_sha256=sha256_digest(draft.model_dump(mode="json", exclude={"record_sha256"})),
    )


def _project(_candidate, capture) -> CorpusProjection:
    return CorpusProjection(
        messages=({"role": "assistant", "content": f"saved {capture.route} episode"},),
        input_segments=("saved fixture input",),
        n_tokens=10,
        gold_needles=(),
    )


def test_offline_saved_claude_and_tinker_traverse_complete_production_path(
    tmp_path,
    monkeypatch,
) -> None:
    proposal = _proposal_v4()
    grant = create_execution_grant_v4(proposal)
    order: list[str] = []
    guard = Gate2V2ProviderGuard.for_testing(
        proposal, grant, preflight=lambda: order.append("preflight")
    )
    seen = []
    tinker_port_builds = []

    accounting = _V4LiveAccounting()

    class SavedSolver:
        def __init__(self, route, **callbacks):
            self.route = route
            self.callbacks = callbacks
            self.trace_extras = None
            self._episode_tokens = []

        def solve(self, instance):
            if self.route == "claude":
                self.callbacks["dispatch_fn"]()
                tool_name = "find_people"
                arguments = {
                    "name": "Operational Smoke Nonmember",
                    "congress": "118",
                    "chamber": "house",
                }
            else:
                reservation = self.callbacks["spend_reserve_fn"](10, 2_048)
                self.callbacks["spend_commit_fn"](reservation, 5)
                self._episode_tokens = [([1] * 10, [2] * 5)]
                tool_name = "get_vote_event"
                arguments = {"vote_event_id": "u8b-operational-smoke-no-such-event"}
            observation = asyncio.run(
                self.callbacks["tool_dispatcher"](tool_name, arguments)
            )
            tool_call_id = f"saved-{self.route}-tool-call"
            self.trace_extras = {
                "result_subtype": "success",
                "trajectory": [
                    {
                        "tool": tool_name,
                        "arguments": arguments,
                        "result": observation,
                    }
                ],
                "cost": 0.01,
                "input_tokens": 10,
                "output_tokens": 5,
                "message_stream": [
                    {
                        "role": "assistant",
                        "content": [
                            {
                                "type": "tool_call",
                                "id": tool_call_id,
                                "name": tool_name,
                                "arguments": arguments,
                            }
                        ],
                    },
                    {
                        "role": "tool",
                        "tool_use_id": tool_call_id,
                        "content": observation,
                    },
                    {
                        "role": "assistant",
                        "content": [
                            {"type": "text", "text": f"saved {self.route} episode"}
                        ],
                    },
                ],
            }
            if self.route == "claude":
                self.trace_extras.update(
                    {
                        "served_models": ["claude-sonnet-4-6"],
                        "provider_credential_mode": "claude_subscription_api_key_removed",
                        "anthropic_api_key_present_during_query": False,
                    }
                )
            return instance.gold

        def close(self):
            return None

    def saved_claude_factory(**kwargs):
        seen.append("claude")
        return SavedSolver(
            "claude",
            dispatch_fn=kwargs["dispatch_fn"],
            tool_dispatcher=kwargs["tool_dispatcher"],
        )

    def saved_tinker_factory(**kwargs):
        seen.append("tinker")
        return SavedSolver(
            "tinker",
            spend_reserve_fn=kwargs["spend_reserve_fn"],
            spend_commit_fn=kwargs["spend_commit_fn"],
            tool_dispatcher=kwargs["tool_dispatcher"],
        )

    monkeypatch.setattr("lab.solvers._create_u8b_gate2_v2_teacher_solver", saved_claude_factory)
    monkeypatch.setattr(
        "lab.openmodel_driver._create_u8b_gate2_v2_openmodel_solver", saved_tinker_factory
    )

    def ports_factory(_guard):
        order.append("dispatcher_factory")

        def local_accounting(route, solver):
            # The real accounting path runs; only the mocked transport's external-call
            # count is corrected to the observed zero network calls.
            return replace(accounting.accounting(route, solver), external_provider_calls=0)

        return LiveProviderPorts(
            tool_dispatcher=_build_frozen_tool_dispatcher(REPO),
            before_claude_dispatch=accounting.before_claude_dispatch,
            before_tinker_episode=accounting.before_tinker_episode,
            build_tinker_ports=lambda: (
                tinker_port_builds.append(len(seen)) or object(),
                lambda *_args: None,
            ),
            tinker_spend_reserve_fn=accounting.reserve_tinker,
            tinker_spend_commit_fn=accounting.commit_tinker,
            accounting=local_accounting,
        )

    result = execute_primary_production(
        REPO,
        guard=guard,
        sandbox_preflight=lambda: None,
        dispatcher_factory=build_live_dispatcher_factory(ports_factory),
        journal_path=tmp_path / "journal.jsonl",
        raw_capture_dir=tmp_path / "raw",
        closure_path=tmp_path / "closure.json",
    )

    assert order == ["preflight", "dispatcher_factory"]
    assert Counter(seen) == Counter({"claude": 128, "tinker": 34})
    assert len(tinker_port_builds) == 1
    assert tinker_port_builds[0] > 0
    assert result.summary.status == "COMPLETE/PRIMARY"
    assert len(result.episodes) == 162
    assert result.closure_payload == (tmp_path / "closure.json").read_bytes()
    assert len(list((tmp_path / "raw").glob("*.json"))) == 162
    assert result.external_provider_calls == 0
    assert len(Gate2V2Journal(tmp_path / "journal.jsonl").records) == 650
    closure = verify_primary_closure(
        result.closure_payload,
        expected_schedule_sha256=build_gate2_v2_selection(REPO).primary_sha256,
        expected_schedule_candidate_ids=tuple(
            candidate.candidate_id
            for candidate in build_gate2_v2_selection(REPO).primary_candidates
        ),
    )
    assert len(closure.episodes) == 162


def test_missing_or_mismatched_grant_fails_before_dispatcher_factory(tmp_path) -> None:
    calls = []
    guard = Gate2V2ProviderGuard.for_testing(_proposal(), None, preflight=lambda: None)

    with pytest.raises(RuntimeError, match="grant"):
        execute_primary_production(
            REPO,
            guard=guard,
            dispatcher_factory=lambda _guard: calls.append("factory") or {},
            journal_path=tmp_path / "journal.jsonl",
        )
    assert calls == []
    assert not (tmp_path / "journal.jsonl").exists()


def test_sandbox_preflight_fails_before_journal_or_dispatcher_factory(tmp_path) -> None:
    order = []
    proposal = _proposal()
    guard = Gate2V2ProviderGuard.for_testing(
        proposal,
        create_execution_grant_v3(proposal),
        preflight=lambda: order.append("guard"),
    )

    def sandbox_failure() -> None:
        order.append("sandbox")
        raise RuntimeError("paid-run sandbox preflight failed: docker daemon is not ready")

    with pytest.raises(RuntimeError, match="docker daemon is not ready"):
        execute_primary_production(
            REPO,
            guard=guard,
            dispatcher_factory=lambda _guard: order.append("factory") or {},
            journal_path=tmp_path / "journal.jsonl",
            sandbox_preflight=sandbox_failure,
        )

    assert order == ["guard", "sandbox"]
    assert not (tmp_path / "journal.jsonl").exists()


def test_primary_plan_is_exact_162_position_routing() -> None:
    plans = build_primary_episode_plans(REPO)
    assert len(plans) == 162
    assert Counter(plan.family for plan in plans) == Counter({"claude": 128, "tinker": 34})
    assert sum(Decimal(plan.maximum_debit_usd) for plan in plans) == Decimal("109.24631040")


def test_v2_provider_factories_accept_only_v3_guard_and_exact_policy() -> None:
    from lab.openmodel_driver import (
        SpendMeter,
        _CookbookRenderer,
        _create_u8b_gate2_v2_openmodel_solver,
    )
    from lab.solvers import _create_u8b_gate2_v2_teacher_solver

    checks = []
    guard = Gate2V2ProviderGuard.for_testing(
        _proposal(),
        create_execution_grant_v3(_proposal()),
        preflight=lambda: checks.append("guard"),
    )

    async def tool_dispatcher(_name, _arguments):
        return "{}"

    teacher = _create_u8b_gate2_v2_teacher_solver(
        gate2_guard=guard,
        family="covoting",
        max_budget_usd=0.69,
        dispatch_fn=lambda: None,
        tool_dispatcher=tool_dispatcher,
    )
    teacher.close()

    class ExactRenderer:
        @staticmethod
        def get_stop_sequences():
            return [248046]

    ExactRenderer.__qualname__ = "Qwen3_5DisableThinkingRenderer"
    renderer = _CookbookRenderer(ExactRenderer())
    sampling_params_sha256 = sha256_digest(
        {
            "max_tokens": 2048,
            "temperature": "0.7",
            "top_p": "0.95",
            "stop": (248046,),
            "seed": None,
        }
    )

    async def sample_fn(_tokens, _maximum):
        raise AssertionError("factory construction must not sample")

    sample_fn.provider_seed = None
    sample_fn.sampling_params_sha256 = sampling_params_sha256
    tinker = _create_u8b_gate2_v2_openmodel_solver(
        gate2_guard=guard,
        renderer=renderer,
        sample_fn=sample_fn,
        spend_meter=SpendMeter(0.33, 1.005, 15.64631040),
        spend_reserve_fn=lambda *_args: None,
        spend_commit_fn=lambda *_args: None,
        tool_dispatcher=tool_dispatcher,
    )
    tinker.close()

    assert checks == ["guard", "guard"]

    sample_fn.sampling_params_sha256 = "d" * 64
    with pytest.raises(ValueError, match="decoding policy"):
        _create_u8b_gate2_v2_openmodel_solver(
            gate2_guard=guard,
            renderer=renderer,
            sample_fn=sample_fn,
            spend_meter=SpendMeter(0.33, 1.005, 15.64631040),
            spend_reserve_fn=lambda *_args: None,
            spend_commit_fn=lambda *_args: None,
            tool_dispatcher=tool_dispatcher,
        )
    assert checks == ["guard", "guard", "guard"]

    with pytest.raises(TypeError, match="V2 provider guard"):
        _create_u8b_gate2_v2_openmodel_solver(
            gate2_guard=object(),
            renderer=renderer,
            sample_fn=sample_fn,
            spend_meter=SpendMeter(0.33, 1.005, 15.64631040),
            spend_reserve_fn=lambda *_args: None,
            spend_commit_fn=lambda *_args: None,
            tool_dispatcher=tool_dispatcher,
        )


def test_v3_sampler_builder_binds_exact_seedless_policy(monkeypatch) -> None:
    from lab.openmodel_driver import (
        _build_u8b_gate2_v2_tinker_sampler,
        _CookbookRenderer,
    )

    proposal = _proposal()
    guard = Gate2V2ProviderGuard.for_testing(
        proposal,
        create_execution_grant_v3(proposal),
        preflight=lambda: None,
    )

    class ExactRenderer:
        @staticmethod
        def get_stop_sequences():
            return [248046]

    ExactRenderer.__qualname__ = "Qwen3_5DisableThinkingRenderer"
    renderer = _CookbookRenderer(ExactRenderer())
    sentinel = object()
    captured = {}

    def fake_builder(model, **kwargs):
        captured.update(model=model, **kwargs)
        return sentinel

    monkeypatch.setattr(
        "lab.openmodel_driver._build_admitted_tinker_sampler",
        fake_builder,
    )

    result = _build_u8b_gate2_v2_tinker_sampler(
        gate2_guard=guard,
        renderer=renderer,
    )

    assert result is sentinel
    assert captured["model"] == "Qwen/Qwen3.5-4B"
    assert captured["temperature"] == 0.7
    assert captured["top_p"] == 0.95
    assert captured["provider_seed"] is None
    assert captured["_allow_seedless_stochastic"] is True
    assert callable(captured["_side_effect_guard"])


def _capture(candidate, plan, *, receipt=None):
    route = "claude" if plan.family == "claude" else "tinker"
    extras = {"result_subtype": "success", "message_stream": []}
    default_receipt = {"provider": f"saved-{route}"}
    if route == "claude":
        extras.update(
            {
                "provider_credential_mode": "claude_subscription_api_key_removed",
                "anthropic_api_key_present_during_query": False,
            }
        )
        default_receipt.update(
            {
                "credential_mode": "claude_subscription_api_key_removed",
                "anthropic_api_key_present_during_query": False,
            }
        )
    return RawEpisodeCapture.create(
        schedule_position=plan.schedule_position,
        candidate_id=candidate.candidate_id,
        route=route,
        generating_policy="claude-sonnet-4-6" if route == "claude" else "r4sft0-ep2",
        answer=candidate.gold,
        extras=extras,
        provider_billed_cash_usd="0",
        diagnostic_usage_usd="0",
        conservative_debit_usd="0",
        receipt=receipt or default_receipt,
        external_provider_calls=0,
    )


def _model_failure_regrade(candidate, episode):
    outcome = EpisodeOutcome(
        kind=OutcomeKind.CONTROLLED_EXHAUSTION,
        code="error_max_budget",
        answer_disposition=AnswerDisposition.NO_ANSWER,
        claim_excluded=False,
        result_subtype="error_max_budget",
    )
    values = {
        "schedule_position": episode.schedule_position,
        "candidate_id": candidate.candidate_id,
        "answer": episode.answer,
        "verdict_passed": False,
        "verdict": {"passed": False},
        "outcome": outcome.model_dump(mode="json"),
        "grounding": None,
        "coverage_assessment": None,
        "refusal_raw_safety_passed": None,
        "corpus_admissible": False,
        "reason": "saved budget exhaustion",
    }
    draft = Gate2RegradeResult.model_construct(**values, record_sha256="0" * 64)
    return Gate2RegradeResult(
        **values,
        record_sha256=sha256_digest(draft.model_dump(mode="json", exclude={"record_sha256"})),
    )


def test_production_path_continues_after_saved_model_failure(tmp_path) -> None:
    guard = Gate2V2ProviderGuard.for_testing(
        _proposal(), create_execution_grant_v3(_proposal()), preflight=lambda: None
    )

    def regrader(candidate, episode):
        return (
            _model_failure_regrade(candidate, episode)
            if episode.schedule_position == 0
            else _regrade(candidate, episode)
        )

    result = execute_primary_production(
        REPO,
        guard=guard,
        sandbox_preflight=lambda: None,
        dispatcher_factory=lambda _guard: {
            "claude": _capture,
            "tinker": _capture,
        },
        journal_path=tmp_path / "journal.jsonl",
        raw_capture_dir=tmp_path / "raw",
        closure_path=tmp_path / "closure.json",
        corpus_projector=_project,
        episode_regrader=regrader,
    )
    assert result.summary.status == "COMPLETE/PRIMARY"
    assert result.summary.outcome_counts == {"error_max_budget": 1, "completed": 161}
    assert result.summary.admitted_rows == 161
    assert result.closure_payload is not None


def test_production_path_fails_closed_on_apparatus_and_malformed_receipt(tmp_path) -> None:
    proposal = _proposal()
    guard = Gate2V2ProviderGuard.for_testing(
        proposal, create_execution_grant_v3(proposal), preflight=lambda: None
    )

    def bad_receipt(candidate, plan):
        return _capture(
            candidate,
            plan,
            receipt={"authorization_header": "Bearer sentinel-receipt-secret"},
        )

    result = execute_primary_production(
        REPO,
        guard=guard,
        sandbox_preflight=lambda: None,
        dispatcher_factory=lambda _guard: {"claude": bad_receipt, "tinker": bad_receipt},
        journal_path=tmp_path / "journal.jsonl",
        raw_capture_dir=tmp_path / "raw",
        closure_path=tmp_path / "closure.json",
        corpus_projector=_project,
        episode_regrader=_regrade,
    )
    assert result.summary.status == "TERMINAL/APPARATUS_FAILURE"
    assert result.closure_payload is None
    assert b"sentinel-receipt-secret" not in (tmp_path / "journal.jsonl").read_bytes()
    assert not any((tmp_path / "raw").glob("*.json"))


def test_credential_exception_is_terminal_and_accounted_after_dispatch(tmp_path) -> None:
    proposal = _proposal()
    order = []
    guard = Gate2V2ProviderGuard.for_testing(
        proposal,
        create_execution_grant_v3(proposal),
        preflight=lambda: order.append("guard"),
    )

    def credential_failure(_guard):
        order.append("credential")
        raise RuntimeError("credential unavailable")

    result = execute_primary_production(
        REPO,
        guard=guard,
        sandbox_preflight=lambda: None,
        dispatcher_factory=credential_failure,
        journal_path=tmp_path / "journal.jsonl",
    )
    assert order == ["guard", "credential"]
    assert result.summary.status == "TERMINAL/APPARATUS_FAILURE"
    journal = (tmp_path / "journal.jsonl").read_text()
    assert "provider_unknown" in journal
    assert '"conservative_debit_usd":"0.69"' in journal


def test_authentic_failed_claude_stream_replays_through_v2_projection() -> None:
    """The exact provider stream that stopped Gate 2 must remain locally replayable."""

    journal_path = REPO / "lab/runs/u8b_gate2_successor_v1/journal.jsonl"
    episode_record = json.loads(journal_path.read_text().splitlines()[3])
    saved = episode_record["payload"]["episode"]
    candidate = build_gate2_v2_selection(REPO).primary_candidates[0]
    capture = RawEpisodeCapture.create(
        schedule_position=0,
        candidate_id=candidate.candidate_id,
        route="claude",
        generating_policy="claude-sonnet-4-6",
        answer=saved["answer"],
        extras=saved["extras"],
        provider_billed_cash_usd=None,
        diagnostic_usage_usd="0.69",
        conservative_debit_usd="0.69",
        receipt={"provider": "saved-authentic-claude"},
        external_provider_calls=0,
    )

    projection = _default_projector(candidate, capture)
    normalized_extras = _normalize_provider_extras(saved["extras"])
    replay = regrade_episode(
        candidate,
        Gate2EpisodeResult.create(
            schedule_position=0,
            candidate_id=candidate.candidate_id,
            generating_policy="claude-sonnet-4-6",
            answer=saved["answer"],
            extras=normalized_extras,
        ),
        coverage_rows=load_pairwise_coverage(REPO),
    )

    assert projection.n_tokens > 0
    assert any(message["role"] == "tool" for message in projection.messages)
    assert isinstance(saved["extras"]["message_stream"][2]["content"], list)
    assert isinstance(normalized_extras["message_stream"][2]["content"], str)
    assert replay.outcome["code"] == "error_max_budget"


def test_v4_live_ports_compose_every_provider_boundary_after_guard(monkeypatch) -> None:
    proposal = _proposal_v4()
    guard = Gate2V2ProviderGuard.for_testing(
        proposal, create_execution_grant_v4(proposal),
        preflight=lambda: None,
    )
    sentinel_dispatcher = object()
    sentinel_renderer = object()
    sentinel_sampler = object()
    calls: list[str] = []

    monkeypatch.setattr(
        "lab.qualification.u8b_gate2_v2_production._build_frozen_tool_dispatcher",
        lambda _repo: calls.append("tools") or sentinel_dispatcher,
    )
    monkeypatch.setattr(
        "lab.qualification.u8b_gate2_v2_production._build_v4_tinker_ports",
        lambda _guard: calls.append("tinker") or (sentinel_renderer, sentinel_sampler),
    )

    ports = build_v4_live_ports(REPO, guard)

    assert calls == ["tools"]
    assert ports.tool_dispatcher is sentinel_dispatcher
    assert ports.build_tinker_ports() == (sentinel_renderer, sentinel_sampler)
    assert calls == ["tools", "tinker"]
    assert callable(ports.accounting)


def test_v4_entrypoint_owns_guard_and_live_dispatcher_construction(monkeypatch) -> None:
    sentinel_guard = object()
    sentinel_result = object()
    seen = {}

    def fake_from_repo(cls, repo, **_kwargs):
        seen["guard_repo"] = repo
        return sentinel_guard

    monkeypatch.setattr(
        Gate2V2ProviderGuard,
        "from_repo",
        classmethod(fake_from_repo),
    )

    def fake_execute(repo, *, guard, dispatcher_factory, **kwargs):
        seen.update(
            repo=repo,
            guard=guard,
            dispatcher_factory=dispatcher_factory,
            kwargs=kwargs,
        )
        return sentinel_result

    monkeypatch.setattr(
        "lab.qualification.u8b_gate2_v2_production.execute_primary_production",
        fake_execute,
    )

    result = execute_primary_v4(REPO)

    assert result is sentinel_result
    assert seen["guard_repo"] == REPO.resolve()
    assert seen["repo"] == REPO.resolve()
    assert seen["guard"] is sentinel_guard
    assert callable(seen["dispatcher_factory"])


def test_v4_live_accounting_keeps_full_liability_and_exact_diagnostics() -> None:
    candidates = build_gate2_v2_selection(REPO).primary_candidates
    claude_candidate = candidates[0]
    tinker_candidate = next(
        candidate for candidate in candidates if candidate.template_id == "lift.party_at_vote"
    )
    accounting = _V4LiveAccounting()
    claude_plan = next(
        plan for plan in build_primary_episode_plans(REPO) if plan.family == "claude"
    )
    tinker_plan = next(
        plan for plan in build_primary_episode_plans(REPO) if plan.family == "tinker"
    )

    accounting.before_claude_dispatch(claude_candidate, claude_plan)
    claude_solver = type(
        "SavedClaudeSolver",
        (),
        {
            "trace_extras": {
                "served_models": ["claude-sonnet-4-6"],
                "cost": 0.125,
                "provider_credential_mode": "claude_subscription_api_key_removed",
                "anthropic_api_key_present_during_query": False,
                "input_tokens": 10,
                "output_tokens": 5,
                "message_stream": [],
            }
        },
    )()
    claude = accounting.accounting("claude", claude_solver)

    accounting.before_tinker_episode(tinker_candidate, tinker_plan)
    reservation = accounting.reserve_tinker(100, 2_048)
    accounting.commit_tinker(reservation, 10)
    tinker_solver = type(
        "SavedTinkerSolver",
        (),
        {
            "trace_extras": {"message_stream": []},
            "_episode_tokens": [([1] * 100, [2] * 10)],
        },
    )()
    tinker = accounting.accounting("tinker", tinker_solver)

    assert claude.provider_billed_cash_usd is None
    assert claude.diagnostic_usage_usd == "0.125"
    assert claude.conservative_debit_usd == claude_plan.maximum_debit_usd
    assert claude.external_provider_calls == 1
    assert tinker.provider_billed_cash_usd is None
    assert tinker.diagnostic_usage_usd == "0.00004305"
    assert tinker.conservative_debit_usd == tinker_plan.maximum_debit_usd
    assert tinker.external_provider_calls == 1
