import asyncio
import json
from dataclasses import replace
from pathlib import Path

from lab.qualification.canonical import sha256_bytes, validate_canonical_bytes
from lab.qualification.u8b_gate2_v2_execution import Gate2V2ProviderGuard
from lab.qualification.u8b_gate2_v2_production import (
    LiveProviderPorts,
    RawEpisodeCapture,
    SmokeResult,
    _build_frozen_tool_dispatcher,
    _operational_smoke_positions,
    _V4LiveAccounting,
    build_live_dispatcher_factory,
    build_operational_smoke_guard,
    execute_operational_smoke,
    main,
)
from lab.qualification.u8b_gate2_v2_runtime import Gate2V2Journal, RunSummary
from lab.qualification.u8b_gate2_v4_execution import (
    PRIMARY_GRANT_V4_PATH,
    PRIMARY_PROPOSAL_V4_PATH,
    ExecutionGrantV4,
    PrimaryExecutionProposalV4,
)

REPO = Path(__file__).resolve().parents[2]


def _guard() -> Gate2V2ProviderGuard:
    proposal = validate_canonical_bytes(
        (REPO / PRIMARY_PROPOSAL_V4_PATH).read_bytes(),
        PrimaryExecutionProposalV4,
    )
    grant = validate_canonical_bytes(
        (REPO / PRIMARY_GRANT_V4_PATH).read_bytes(),
        ExecutionGrantV4,
    )
    return Gate2V2ProviderGuard.for_testing(proposal, grant, preflight=lambda: None)


def test_operational_smoke_guard_does_not_reuse_the_closed_v4_grant() -> None:
    preflight_checks: list[str] = []

    guard = build_operational_smoke_guard(
        REPO,
        preflight=lambda: preflight_checks.append("checked"),
    )
    production_pin = next(
        pin
        for pin in guard.proposal.implementation.dependencies
        if pin.path == "lab/qualification/u8b_gate2_v2_production.py"
    )
    current_production_sha = sha256_bytes(
        (REPO / "lab/qualification/u8b_gate2_v2_production.py").read_bytes()
    )
    guard.revalidate_before_provider()

    assert production_pin.sha256 != current_production_sha
    assert guard.grant is None
    assert preflight_checks == ["checked"]


def test_operational_smoke_prompts_include_the_exact_tool_arguments() -> None:
    positions = _operational_smoke_positions()

    for position in positions:
        literal_arguments = json.dumps(
            position.tool_arguments,
            sort_keys=True,
            separators=(",", ":"),
        )
        assert position.identity.startswith("u8b-gate2-smoke-v3-")
        assert literal_arguments in position.prompt


def test_two_provider_smoke_reuses_live_boundaries_without_scientific_outputs(
    tmp_path,
    monkeypatch,
) -> None:
    accounting = _V4LiveAccounting()
    routes: list[str] = []
    observed_turn_limits: list[int] = []

    class SavedSolver:
        def __init__(self, route, **callbacks):
            self.route = route
            self.callbacks = callbacks
            self.max_turns = 20
            self.trace_extras = None
            self._episode_tokens = []

        def solve(self, instance):
            routes.append(self.route)
            observed_turn_limits.append(self.max_turns)
            if self.route == "claude":
                self.callbacks["dispatch_fn"]()
                tool_name = "find_people"
                arguments = {
                    "name": "Operational Smoke Nonmember",
                    "congress": "118",
                    "chamber": "house",
                }
                marker = "U8B_SMOKE_CLAUDE_COMPLETE"
            else:
                reservation = self.callbacks["spend_reserve_fn"](10, 2_048)
                self.callbacks["spend_commit_fn"](reservation, 5)
                self._episode_tokens = [([1] * 10, [2] * 5)]
                tool_name = "get_vote_event"
                arguments = {"vote_event_id": "u8b-operational-smoke-no-such-event"}
                marker = "U8B_SMOKE_TINKER_COMPLETE"
            observation = asyncio.run(
                self.callbacks["tool_dispatcher"](tool_name, arguments)
            )
            trajectory = [
                {"tool": tool_name, "arguments": arguments, "result": observation}
            ]
            if self.route == "tinker":
                trajectory.append(
                    {
                        "tool": "submit_answer",
                        "arguments": {"refused": "True"},
                        "result": '{"status":"recorded"}',
                    }
                )
            self.trace_extras = {
                "result_subtype": "success",
                "trajectory": trajectory,
                "raw": marker,
                "cost": 0.01,
                "input_tokens": 10,
                "output_tokens": 5,
                "message_stream": [],
            }
            if self.route == "claude":
                self.trace_extras.update(
                    {
                        "served_models": ["claude-sonnet-4-6"],
                        "provider_credential_mode": (
                            "claude_subscription_api_key_removed"
                        ),
                        "anthropic_api_key_present_during_query": False,
                    }
                )
            return instance.gold

        def close(self):
            return None

    monkeypatch.setattr(
        "lab.solvers._create_u8b_gate2_v2_teacher_solver",
        lambda **kwargs: SavedSolver(
            "claude",
            dispatch_fn=kwargs["dispatch_fn"],
            tool_dispatcher=kwargs["tool_dispatcher"],
        ),
    )
    monkeypatch.setattr(
        "lab.openmodel_driver._create_u8b_gate2_v2_openmodel_solver",
        lambda **kwargs: SavedSolver(
            "tinker",
            spend_reserve_fn=kwargs["spend_reserve_fn"],
            spend_commit_fn=kwargs["spend_commit_fn"],
            tool_dispatcher=kwargs["tool_dispatcher"],
        ),
    )

    def ports_factory(_guard):
        def local_accounting(route, solver):
            return replace(accounting.accounting(route, solver), external_provider_calls=0)

        return LiveProviderPorts(
            tool_dispatcher=_build_frozen_tool_dispatcher(REPO),
            before_claude_dispatch=accounting.before_claude_dispatch,
            before_tinker_episode=accounting.before_tinker_episode,
            build_tinker_ports=lambda: (object(), lambda *_args: None),
            tinker_spend_reserve_fn=accounting.reserve_tinker,
            tinker_spend_commit_fn=accounting.commit_tinker,
            accounting=local_accounting,
        )

    result = execute_operational_smoke(
        REPO,
        guard=_guard(),
        dispatcher_factory=build_live_dispatcher_factory(
            ports_factory,
            maximum_turns=2,
        ),
        journal_path=tmp_path / "journal.jsonl",
        raw_capture_dir=tmp_path / "raw",
    )

    assert result.summary.status == "COMPLETE/SMOKE"
    assert result.summary.admitted_rows == 0
    assert routes == ["claude", "tinker"]
    assert observed_turn_limits == [2, 2]
    assert result.external_provider_calls == 0
    assert sorted(path.name for path in (tmp_path / "raw").glob("*.json")) == [
        "0000.json",
        "0001.json",
    ]
    assert not (tmp_path / "closure.json").exists()
    assert not (tmp_path / "corpus").exists()
    journal = Gate2V2Journal(tmp_path / "journal.jsonl")
    assert journal.records[-1].payload["status"] == "COMPLETE/SMOKE"
    assert all(
        record.payload.get("corpus_admissible") is not True
        for record in journal.records
    )


def test_smoke_stops_before_tinker_on_unexpected_claude_tool(tmp_path) -> None:
    calls: list[str] = []

    def capture(candidate, plan):
        calls.append(plan.family)
        route = plan.family
        extras = {
            "trajectory": [
                {
                    "tool": "get_member_vote_positions",
                    "arguments": {"person_id": "wrong"},
                    "result": "{}",
                }
            ],
            "raw": "provider returned",
        }
        receipt = {"provider": "saved"}
        if route == "claude":
            extras.update(
                {
                    "provider_credential_mode": (
                        "claude_subscription_api_key_removed"
                    ),
                    "anthropic_api_key_present_during_query": False,
                }
            )
            receipt.update(
                {
                    "credential_mode": "claude_subscription_api_key_removed",
                    "anthropic_api_key_present_during_query": False,
                }
            )
        return RawEpisodeCapture.create(
            schedule_position=plan.schedule_position,
            candidate_id=candidate.candidate_id,
            route=route,
            generating_policy=(
                "claude-sonnet-4-6" if route == "claude" else "r4sft0-ep2"
            ),
            answer=None,
            extras=extras,
            provider_billed_cash_usd=None,
            diagnostic_usage_usd="0.01",
            conservative_debit_usd=plan.maximum_debit_usd,
            receipt=receipt,
            external_provider_calls=0,
        )

    result = execute_operational_smoke(
        REPO,
        guard=_guard(),
        dispatcher_factory=lambda _guard: {"claude": capture, "tinker": capture},
        journal_path=tmp_path / "journal.jsonl",
        raw_capture_dir=tmp_path / "raw",
    )

    assert result.summary.status == "TERMINAL/APPARATUS_FAILURE"
    assert calls == ["claude"]
    assert (tmp_path / "raw" / "0000.json").exists()
    assert not (tmp_path / "raw" / "0001.json").exists()
    events = [record.event_type for record in Gate2V2Journal(tmp_path / "journal.jsonl").records]
    assert "provider_receipt" in events
    assert "incident" in events


def test_smoke_cli_reports_only_operational_completion(monkeypatch, capsys) -> None:
    complete = SmokeResult(
        summary=RunSummary(
            status="COMPLETE/SMOKE",
            outcome_counts={"operational_smoke_complete": 2},
            attempted_positions=(0, 1),
            unused_positions=(),
            admitted_rows=0,
        ),
        external_provider_calls=0,
    )
    monkeypatch.setattr(
        "lab.qualification.u8b_gate2_v2_production.execute_operational_smoke_v3",
        lambda _repo: complete,
    )

    assert main(["smoke-v3", "--repo", str(REPO)]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output == {
        "admitted_rows": 0,
        "attempted_positions": [0, 1],
        "external_provider_calls": 0,
        "scientific_outputs_published": False,
        "status": "COMPLETE/SMOKE",
    }
