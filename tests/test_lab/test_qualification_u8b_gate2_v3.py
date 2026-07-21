from collections import Counter
from decimal import Decimal
from pathlib import Path

import pytest

from lab.qualification.canonical import sha256_digest
from lab.qualification.experiment_spec import RuntimeDependencyContract, RuntimeDependencyPin
from lab.qualification.models import AnswerDisposition, EpisodeOutcome, OutcomeKind
from lab.qualification.u8b_candidate_readiness_v2 import RuntimeDistribution
from lab.qualification.u8b_gate2_successor_runtime import (
    Gate2RegradeResult,
    load_pairwise_coverage,
    regrade_episode,
)
from lab.qualification.u8b_gate2_v2_execution import Gate2V2ProviderGuard
from lab.qualification.u8b_gate2_v2_production import (
    CorpusProjection,
    LiveEpisodeAccounting,
    LiveProviderPorts,
    RawEpisodeCapture,
    _default_projector,
    build_live_dispatcher_factory,
    build_primary_episode_plans,
    execute_primary_production,
)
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
    proposal = _proposal()
    grant = create_execution_grant_v3(proposal)
    order: list[str] = []
    guard = Gate2V2ProviderGuard.for_testing(
        proposal, grant, preflight=lambda: order.append("preflight")
    )
    seen = []

    class SavedSolver:
        def __init__(self, route):
            self.route = route
            self.trace_extras = None

        def solve(self, instance):
            self.trace_extras = {
                "result_subtype": "success",
                "trajectory": [],
                "message_stream": [
                    {
                        "role": "assistant",
                        "content": [{"type": "text", "text": f"saved {self.route} episode"}],
                    }
                ],
            }
            return instance.gold

        def close(self):
            return None

    def saved_claude_factory(**_kwargs):
        seen.append("claude")
        return SavedSolver("claude")

    def saved_tinker_factory(**_kwargs):
        seen.append("tinker")
        return SavedSolver("tinker")

    monkeypatch.setattr("lab.solvers._create_u8b_gate2_v2_teacher_solver", saved_claude_factory)
    monkeypatch.setattr(
        "lab.openmodel_driver._create_u8b_gate2_v2_openmodel_solver", saved_tinker_factory
    )

    def ports_factory(_guard):
        order.append("dispatcher_factory")
        return LiveProviderPorts(
            tool_dispatcher=lambda *_args: "{}",
            before_claude_dispatch=lambda *_args: None,
            before_tinker_episode=lambda *_args: None,
            tinker_renderer=object(),
            tinker_sample_fn=lambda *_args: None,
            tinker_spend_reserve_fn=lambda *_args: None,
            tinker_spend_commit_fn=lambda *_args: None,
            accounting=lambda route, _solver: LiveEpisodeAccounting(
                provider_billed_cash_usd="0",
                diagnostic_usage_usd="0",
                conservative_debit_usd="0",
                receipt={"provider": f"saved-{route}-fixture"},
                external_provider_calls=0,
            ),
        )

    coverage = load_pairwise_coverage(REPO)
    production_positions: dict[str, int] = {}

    def replay_regrader(candidate, episode):
        route = "claude" if episode.generating_policy == "claude-sonnet-4-6" else "tinker"
        production_positions.setdefault(route, episode.schedule_position)
        if production_positions[route] == episode.schedule_position:
            return regrade_episode(candidate, episode, coverage_rows=coverage)
        return _regrade(candidate, episode)

    def replay_projector(candidate, capture):
        if production_positions.get(capture.route) == capture.schedule_position:
            return _default_projector(candidate, capture)
        return _project(candidate, capture)

    result = execute_primary_production(
        REPO,
        guard=guard,
        dispatcher_factory=build_live_dispatcher_factory(ports_factory),
        journal_path=tmp_path / "journal.jsonl",
        raw_capture_dir=tmp_path / "raw",
        closure_path=tmp_path / "closure.json",
        corpus_projector=replay_projector,
        episode_regrader=replay_regrader,
    )

    assert order == ["preflight", "dispatcher_factory"]
    assert Counter(seen) == Counter({"claude": 128, "tinker": 34})
    assert result.summary.status == "COMPLETE/PRIMARY"
    assert len(result.episodes) == 162
    assert result.closure_payload == (tmp_path / "closure.json").read_bytes()
    assert len(list((tmp_path / "raw").glob("*.json"))) == 162
    assert result.external_provider_calls == 0
    assert set(production_positions) == {"claude", "tinker"}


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


def _capture(candidate, plan, *, receipt=None):
    route = "claude" if plan.family == "claude" else "tinker"
    return RawEpisodeCapture.create(
        schedule_position=plan.schedule_position,
        candidate_id=candidate.candidate_id,
        route=route,
        generating_policy="claude-sonnet-4-6" if route == "claude" else "r4sft0-ep2",
        answer=candidate.gold,
        extras={"result_subtype": "success", "message_stream": []},
        provider_billed_cash_usd="0",
        diagnostic_usage_usd="0",
        conservative_debit_usd="0",
        receipt=receipt or {"provider": f"saved-{route}"},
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
        dispatcher_factory=credential_failure,
        journal_path=tmp_path / "journal.jsonl",
    )
    assert order == ["guard", "credential"]
    assert result.summary.status == "TERMINAL/APPARATUS_FAILURE"
    journal = (tmp_path / "journal.jsonl").read_text()
    assert "provider_unknown" in journal
    assert '"conservative_debit_usd":"0.69"' in journal
