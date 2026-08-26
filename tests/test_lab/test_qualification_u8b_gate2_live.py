from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from lab.qualification.canonical import canonical_json_bytes, sha256_digest
from lab.qualification.u8b_gate2_active import (
    ACTIVE_TRANSMISSION_CATEGORIES,
    ActiveOutcomeKind,
    ActiveRunStore,
    ProviderBoundaryCounters,
    RunReport,
    ScientificProtocol,
)
from lab.qualification.u8b_gate2_live import (
    LIVE_RUNTIME_PATHS,
    LiveEpisode,
    ProductionEpisodeExecutor,
    _answer_from_trajectory,
    _authorization_time_preflight,
    _candidate_to_instance,
    build_external_authorization,
    build_live_runner,
    execution_summary,
    load_frozen_inputs,
    load_frozen_protocol,
    materialize_authorization,
    operational_smoke_protocol,
    preflight_live_run,
    provider_payload_from_episode,
)
from lab.qualification.u8b_gate2_recovery import (
    PRIMARY_RUN_ROOT,
    RECOVERY_POSITION,
    build_recovery_closure,
    recovery_replacement_protocol,
    validate_recovery_source,
)

REPO = Path(__file__).resolve().parents[2]
PROTOCOL_PATH = REPO / "lab/qualification/specs/u8b_gate2_scientific_protocol.json"


def _expires() -> str:
    return (datetime.now(UTC) + timedelta(days=2)).isoformat()


def test_external_authorization_is_exact_and_creates_no_run_state(tmp_path: Path) -> None:
    protocol = load_frozen_protocol(REPO, PROTOCOL_PATH)
    authorization = build_external_authorization(
        protocol,
        run_id="u8b-gate2-active-primary",
        spend_cap_usd="166.73631040",
        cap_basis="combined_with_historical_liability",
        historical_liability_usd="57.49000000",
        expires_at=_expires(),
    )

    assert authorization.protocol_sha256 == protocol.record_sha256
    assert authorization.provider_routes == ("claude", "tinker")
    assert authorization.model_routes == (
        "claude-sonnet-4-6",
        "Qwen/Qwen3.5-4B",
    )
    assert authorization.transmission_categories == ACTIVE_TRANSMISSION_CATEGORIES
    assert authorization.new_run_cap_usd == Decimal("109.24631040")
    assert tuple(tmp_path.iterdir()) == ()


def test_authorization_materialization_is_idempotent_but_never_replaces_scope(
    tmp_path: Path,
) -> None:
    protocol = load_frozen_protocol(REPO, PROTOCOL_PATH)
    authorization = build_external_authorization(
        protocol,
        run_id="immutable-authorization",
        spend_cap_usd="109.24631040",
        cap_basis="incremental_new_run",
        historical_liability_usd="0",
        expires_at=_expires(),
    )
    path = tmp_path / "authorization.json"

    materialize_authorization(path, authorization)
    materialize_authorization(path, authorization)
    different = authorization.model_copy(update={"run_id": "different-run"})

    with pytest.raises(RuntimeError, match="different scope"):
        materialize_authorization(path, different)


def test_frozen_candidates_use_the_active_runtime_conversion() -> None:
    _protocol, candidates = load_frozen_inputs(REPO, PROTOCOL_PATH)
    instance = _candidate_to_instance(candidates[0])

    assert instance.instance_id == candidates[0].candidate_id
    assert instance.template_id == candidates[0].template_id
    assert "lab/qualification/coverage.py" in LIVE_RUNTIME_PATHS


def test_authorization_must_cover_a_complete_provider_session() -> None:
    protocol = load_frozen_protocol(REPO, PROTOCOL_PATH)
    authorization = build_external_authorization(
        protocol,
        run_id="short-expiry",
        spend_cap_usd="109.24631040",
        cap_basis="incremental_new_run",
        historical_liability_usd="0",
        expires_at=(datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
    )

    with pytest.raises(RuntimeError, match="provider session"):
        _authorization_time_preflight(authorization)


def test_real_claude_route_wires_frozen_solver_without_provider_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    protocol, candidates = load_frozen_inputs(REPO, PROTOCOL_PATH)
    position = next(item for item in protocol.schedule if item.route == "claude")
    candidate = next(item for item in candidates if item.candidate_id == position.candidate_id)
    captured: dict[str, object] = {}

    class FakeSolver:
        trace_extras = {"message_stream": []}

        def __init__(self, **kwargs):
            captured.update(kwargs)

        def solve(self, instance):
            captured["instance_id"] = instance.instance_id
            return candidate.gold

        def close(self):
            captured["closed"] = True

    monkeypatch.setattr("lab.solvers.AgentSolver", FakeSolver)
    executor = ProductionEpisodeExecutor(REPO)
    executor._tool_dispatcher = object()

    answer, _extras = executor._execute_claude(position, candidate)

    assert answer == candidate.gold
    assert captured["model"] == "claude-sonnet-4-6"
    assert captured["backend"] == "agent-sdk"
    assert captured["max_budget_usd"] == float(position.maximum_debit_usd)
    assert captured["instance_id"] == candidate.candidate_id
    assert captured["closed"] is True


def test_real_tinker_route_wires_frozen_adapter_without_provider_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    protocol, candidates = load_frozen_inputs(REPO, PROTOCOL_PATH)
    position = next(item for item in protocol.schedule if item.route == "tinker")
    candidate = next(item for item in candidates if item.candidate_id == position.candidate_id)
    captured: dict[str, object] = {}

    class FakeSolver:
        trace_extras = {"message_stream": []}

        def __init__(self, **kwargs):
            captured.update(kwargs)

        def solve(self, instance):
            captured["instance_id"] = instance.instance_id
            return candidate.gold

        def close(self):
            captured["closed"] = True

    monkeypatch.setattr("lab.openmodel_driver.OpenModelSolver", FakeSolver)
    executor = ProductionEpisodeExecutor(REPO)
    executor._tool_dispatcher = object()
    executor._tinker_renderer = object()
    executor._tinker_sampler = object()

    answer, _extras = executor._execute_tinker(position, candidate)

    assert answer == candidate.gold
    assert captured["model"] == "Qwen/Qwen3.5-4B"
    assert captured["adapter_id"] == "r4sft0-ep2"
    assert captured["max_spend_usd"] == float(position.maximum_debit_usd)
    assert captured["instance_id"] == candidate.candidate_id
    assert captured["closed"] is True


def test_live_adapter_is_lazy_and_allowlists_solver_evidence(tmp_path: Path) -> None:
    protocol = load_frozen_protocol(REPO, PROTOCOL_PATH)
    authorization = build_external_authorization(
        protocol,
        run_id="lazy-live-test",
        spend_cap_usd="109.24631040",
        cap_basis="incremental_new_run",
        historical_liability_usd="0",
        expires_at=_expires(),
    )
    factory_calls = 0
    episode_calls: list[tuple[int, str]] = []

    class FakeExecutor:
        def execute(self, position, candidate, side_effect_guard):
            side_effect_guard()
            episode_calls.append((position.position, candidate.candidate_id))
            return LiveEpisode(
                answer={"seam": "corrupt"},
                extras={
                    "message_stream": [
                        {
                            "role": "assistant",
                            "content": [
                                {
                                    "type": "tool_call",
                                    "id": "submit-1",
                                    "name": "submit_answer",
                                    "arguments": {"refused": True},
                                }
                            ],
                        },
                        {
                            "role": "tool",
                            "tool_use_id": "submit-1",
                            "content": json.dumps({"status": "recorded"}),
                        },
                    ],
                    "input_tokens": 10,
                    "output_tokens": 2,
                    "cost": 0.01,
                    "result_subtype": "success",
                    "headers": {"authorization": "must never persist"},
                },
                started_at="2026-07-22T00:00:00+00:00",
                completed_at="2026-07-22T00:00:01+00:00",
            )

    def executor_factory():
        nonlocal factory_calls
        factory_calls += 1
        return FakeExecutor()

    store = ActiveRunStore(tmp_path)
    counters = ProviderBoundaryCounters()
    runner = build_live_runner(
        REPO,
        protocol,
        authorization,
        store,
        counters=counters,
        executor_factory=executor_factory,
        execution_identity=None,
        verify_runtime=False,
    )
    assert factory_calls == 0

    position = protocol.schedule[0]
    state = store.reserve_intent(position, authorization, now=datetime.now(UTC))
    evidence = runner.dispatch(position, state.call_id)

    assert factory_calls == 1
    assert episode_calls == [(0, position.candidate_id)]
    assert evidence.answer == {"seam": "corrupt"}
    assert evidence.tool_calls[0].name == "submit_answer"
    assert b"must never persist" not in canonical_json_bytes(evidence)
    grade = runner.grade(position, evidence)
    assert grade.outcome.kind == ActiveOutcomeKind.UNKNOWN_DISPATCH
    assert grade.outcome.code == "provider_answer_stream_mismatch"


def test_preflight_is_repeatable_and_never_constructs_provider_executor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    protocol = load_frozen_protocol(REPO, PROTOCOL_PATH)
    authorization = build_external_authorization(
        protocol,
        run_id="repeatable-preflight",
        spend_cap_usd="109.24631040",
        cap_basis="incremental_new_run",
        historical_liability_usd="0",
        expires_at=_expires(),
    )

    def forbidden_factory(*_args, **_kwargs):
        pytest.fail("preflight must not construct a provider executor")

    monkeypatch.setattr(
        "lab.qualification.u8b_gate2_live.ProductionEpisodeExecutor",
        forbidden_factory,
    )

    for _ in range(2):
        result = preflight_live_run(
            REPO,
            protocol,
            authorization,
            tmp_path,
            verify_runtime=False,
            sandbox_preflight=lambda: None,
        )
        assert result["provider_calls"] == 0

    assert ActiveRunStore(tmp_path).position_states() == ()
    assert ActiveRunStore(tmp_path).reserved_usd() == 0


def test_episode_payload_preserves_raw_stream_and_mapped_answer() -> None:
    episode = LiveEpisode(
        answer={"agreements": 3, "shared_events": 4},
        extras={
            "message_stream": [
                {
                    "role": "assistant",
                    "content": [
                        {"type": "text", "text": "computed"},
                        {
                            "type": "tool_call",
                            "id": "c1",
                            "name": "submit_answer",
                            "arguments": {"agreements": 3, "shared_events": 4},
                        },
                    ],
                },
                {"role": "tool", "tool_use_id": "c1", "content": "recorded"},
            ],
            "input_tokens": 11,
            "output_tokens": 7,
            "cost": "0.02",
            "result_subtype": "success",
            "sdk_object": object(),
        },
        started_at="2026-07-22T00:00:00+00:00",
        completed_at="2026-07-22T00:00:01+00:00",
    )
    payload = provider_payload_from_episode(episode)

    assert payload["answer"] == {"agreements": 3, "shared_events": 4}
    assert payload["tool_calls"] == (
        {
            "call_id": "c1",
            "name": "submit_answer",
            "arguments": {"agreements": 3, "shared_events": 4},
        },
    )
    assert "sdk_object" not in payload


def test_tool_result_ids_survive_allowlisting_and_reverse_order_replay() -> None:
    from lab.qualification.replay import trajectory_from_message_stream

    episode = LiveEpisode(
        answer={"agreements": 3, "shared_events": 4},
        extras={
            "message_stream": [
                {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "tool_call",
                            "id": "first",
                            "name": "find_people",
                            "arguments": {},
                        },
                        {
                            "type": "tool_call",
                            "id": "second",
                            "name": "submit_answer",
                            "arguments": {"agreements": 3, "shared_events": 4},
                        },
                    ],
                },
                {
                    "role": "tool",
                    "tool_use_id": "second",
                    "content": json.dumps({"status": "recorded"}),
                },
                {"role": "tool", "tool_use_id": "first", "content": "people"},
            ]
        },
        started_at="2026-07-22T00:00:00+00:00",
        completed_at="2026-07-22T00:00:01+00:00",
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
    trajectory = trajectory_from_message_stream(stream)

    assert trajectory[0]["tool"] == "submit_answer"
    assert trajectory[0]["result"] == json.dumps({"status": "recorded"})
    assert trajectory[1]["tool"] == "find_people"


def test_budget_exhaustion_preserves_unresolved_final_tool_call() -> None:
    from lab.qualification.replay import ReplayError, trajectory_from_message_stream

    episode = LiveEpisode(
        answer="__no_answer__",
        extras={
            "message_stream": [
                {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "tool_call",
                            "id": "resolved",
                            "name": "find_people",
                            "arguments": {"name": "Yakym"},
                        }
                    ],
                },
                {
                    "role": "tool",
                    "tool_use_id": "resolved",
                    "content": "people",
                },
                {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "tool_call",
                            "id": "pending",
                            "name": "run_python",
                            "arguments": {"code": "print(1)"},
                        }
                    ],
                },
            ],
            "result_subtype": "error_max_budget",
        },
        started_at="2026-07-23T00:00:00+00:00",
        completed_at="2026-07-23T00:00:01+00:00",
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

    assert [call["call_id"] for call in payload["tool_calls"]] == ["resolved", "pending"]
    assert [item["call_id"] for item in payload["tool_observations"]] == ["resolved"]
    with pytest.raises(ReplayError, match="unresolved"):
        trajectory_from_message_stream(stream)
    assert trajectory_from_message_stream(stream, allow_unresolved=True) == [
        {"tool": "find_people", "arguments": {"name": "Yakym"}, "result": "people"}
    ]


def test_successful_episode_still_rejects_unresolved_tool_call() -> None:
    episode = LiveEpisode(
        answer="__no_answer__",
        extras={
            "message_stream": [
                {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "tool_call",
                            "id": "pending",
                            "name": "run_python",
                            "arguments": {"code": "print(1)"},
                        }
                    ],
                }
            ],
            "result_subtype": "success",
        },
        started_at="2026-07-23T00:00:00+00:00",
        completed_at="2026-07-23T00:00:01+00:00",
    )

    with pytest.raises(RuntimeError, match="unresolved"):
        provider_payload_from_episode(episode)


def test_clean_stop_salvages_last_rejected_submission() -> None:
    candidate = SimpleNamespace(
        grader="fields",
        template_id="lift.pairwise2_118house",
    )
    trajectory = [
        {
            "tool": "submit_answer",
            "arguments": {"agreements": 3, "shared_events": 4},
            "result": "Submission not recorded: retry",
        }
    ]

    assert _answer_from_trajectory(candidate, trajectory) == {
        "agreements": 3,
        "shared_events": 4,
    }


def test_primary_with_unknowns_is_never_labeled_certifying() -> None:
    report = RunReport(
        total_positions=2,
        completed_positions=2,
        correct_positions=1,
        unknown_positions=(1,),
        reserved_usd="1.15",
        final_manifest_sha256="a" * 64,
    )

    summary = execution_summary(report, operational_smoke=False)

    assert summary["status"] == "COMPLETED_NONCERTIFYING"
    assert summary["certifying"] is False
    assert summary["scientific_outputs_published"] is False


def test_authorization_rejects_a_cap_below_the_frozen_schedule() -> None:
    protocol = load_frozen_protocol(REPO, PROTOCOL_PATH)
    with pytest.raises(ValueError, match="frozen schedule"):
        build_external_authorization(
            protocol,
            run_id="underfunded",
            spend_cap_usd="109.24",
            cap_basis="incremental_new_run",
            historical_liability_usd="0",
            expires_at=_expires(),
        )


def test_operational_smoke_is_two_route_noncertifying_protocol() -> None:
    primary = load_frozen_protocol(REPO, PROTOCOL_PATH)
    smoke = operational_smoke_protocol(primary)

    assert smoke.record_sha256 != primary.record_sha256
    assert smoke.fixed_denominator == 2
    assert tuple(position.position for position in smoke.schedule) == (0, 1)
    assert tuple(position.route for position in smoke.schedule) == ("claude", "tinker")
    assert sum(Decimal(position.maximum_debit_usd) for position in smoke.schedule) == Decimal(
        "1.15018560"
    )
    assert smoke.analysis_sha256 == sha256_digest(
        {
            "kind": "operational_transport_smoke",
            "certifying": False,
            "candidate_ids": tuple(position.candidate_id for position in smoke.schedule),
        }
    )


def test_recovery_protocol_is_exactly_the_preregistered_position_80_candidate() -> None:
    primary = load_frozen_protocol(REPO, PROTOCOL_PATH)
    source = validate_recovery_source(REPO, primary)
    replacement = recovery_replacement_protocol(primary)

    assert source["position"] == RECOVERY_POSITION == 80
    assert replacement.fixed_denominator == 1
    assert replacement.schedule[0] == primary.schedule[80].model_copy(
        update={"position": 0}
    )
    assert replacement.schedule[0].candidate_id == (
        "2ef32b5986eca017a0f7d92cfc5f6782d85384e91055cade8d157ceba4e078b5"
    )
    assert replacement.schedule[0].route == "claude"
    assert replacement.schedule[0].model == "claude-sonnet-4-6"
    assert Decimal(replacement.schedule[0].maximum_debit_usd) == Decimal("0.80")
    assert source["primary_manifest_sha256"] == (
        "583f5796387d35e21be435113eb93e758ca12d830e0fd7a46c630f9a809632b8"
    )
    assert not (REPO / PRIMARY_RUN_ROOT / "raw" / "0080.json").exists()


def test_recovery_authorization_covers_only_one_claude_call() -> None:
    primary = load_frozen_protocol(REPO, PROTOCOL_PATH)
    replacement = recovery_replacement_protocol(primary)
    authorization = build_external_authorization(
        replacement,
        run_id="u8b-gate2-active-replacement-v1",
        spend_cap_usd="0.80",
        cap_basis="incremental_new_run",
        historical_liability_usd="0",
        expires_at=_expires(),
    )

    assert authorization.provider_routes == ("claude",)
    assert authorization.model_routes == ("claude-sonnet-4-6",)
    assert authorization.new_run_cap_usd == Decimal("0.80")
    assert authorization.protocol_sha256 == replacement.record_sha256


def test_recovery_live_runner_can_dispatch_only_the_fixed_candidate(tmp_path: Path) -> None:
    primary, candidates = load_frozen_inputs(REPO, PROTOCOL_PATH)
    replacement = recovery_replacement_protocol(primary)
    authorization = build_external_authorization(
        replacement,
        run_id="replacement-dispatch-test",
        spend_cap_usd="0.80",
        cap_basis="incremental_new_run",
        historical_liability_usd="0",
        expires_at=_expires(),
    )
    calls: list[tuple[int, str]] = []

    class FakeExecutor:
        def execute(self, position, candidate, side_effect_guard):
            side_effect_guard()
            calls.append((position.position, candidate.candidate_id))
            return LiveEpisode(
                answer={"agreements": 336, "shared_events": 1154},
                extras={
                    "message_stream": [
                        {
                            "role": "assistant",
                            "content": [
                                {
                                    "type": "tool_call",
                                    "id": "submit-replacement",
                                    "name": "submit_answer",
                                    "arguments": {
                                        "agreements": 336,
                                        "shared_events": 1154,
                                    },
                                }
                            ],
                        },
                        {
                            "role": "tool",
                            "tool_use_id": "submit-replacement",
                            "content": json.dumps({"status": "recorded"}),
                        },
                    ],
                    "cost": "0.01",
                    "result_subtype": "success",
                },
                started_at="2026-07-22T00:00:00+00:00",
                completed_at="2026-07-22T00:00:01+00:00",
            )

    store = ActiveRunStore(tmp_path)
    runner = build_live_runner(
        REPO,
        replacement,
        authorization,
        store,
        executor_factory=FakeExecutor,
        execution_identity=None,
        verify_runtime=False,
        frozen_inputs=(primary, candidates),
    )
    state = store.reserve_intent(
        replacement.schedule[0],
        authorization,
        now=datetime.now(UTC),
    )
    evidence = runner.dispatch(replacement.schedule[0], state.call_id)

    assert calls == [(0, replacement.schedule[0].candidate_id)]
    assert evidence.provider == "claude"
    assert evidence.model == "claude-sonnet-4-6"
    assert evidence.answer == {"agreements": 336, "shared_events": 1154}


def test_recovery_replacement_is_not_labeled_certifying_by_itself() -> None:
    report = RunReport(
        total_positions=1,
        completed_positions=1,
        correct_positions=1,
        unknown_positions=(),
        reserved_usd="0.80",
        final_manifest_sha256="b" * 64,
    )

    summary = execution_summary(
        report,
        operational_smoke=False,
        recovery_replacement=True,
    )

    assert summary["status"] == "COMPLETED_RECOVERY_REPLACEMENT"
    assert summary["certifying"] is False
    assert summary["scientific_outputs_published"] is False


def test_recovery_closure_replaces_only_position_80(tmp_path: Path) -> None:
    primary = load_frozen_protocol(REPO, PROTOCOL_PATH)
    replacement = recovery_replacement_protocol(primary)
    replacement_root = tmp_path / "replacement"
    replacement_root.mkdir()
    (replacement_root / "protocol.json").write_bytes(canonical_json_bytes(replacement))
    raw_payload = b'{"replacement":"raw"}'
    raw_dir = replacement_root / "raw"
    raw_dir.mkdir()
    (raw_dir / "0000.json").write_bytes(raw_payload)
    result = {
        "position": 0,
        "candidate_id": replacement.schedule[0].candidate_id,
        "status": "completed",
        "reserved_usd": "0.80",
        "raw_sha256": hashlib.sha256(raw_payload).hexdigest(),
        "outcome": {
            "kind": "success",
            "code": "correct_and_grounded",
            "owner": "model",
            "intention_to_treat": True,
        },
        "correct": True,
        "grade_details": {"reason": "test replacement"},
    }
    body = {
        "schema_version": "qualification-run-manifest/v1",
        "protocol_sha256": replacement.record_sha256,
        "authorization_id": "a" * 64,
        "positions": [result],
    }
    manifest = {**body, "manifest_sha256": sha256_digest(body)}
    (replacement_root / "manifest.json").write_bytes(canonical_json_bytes(manifest))

    closure = build_recovery_closure(
        REPO,
        replacement_root=replacement_root,
    )

    assert closure["recovered_position"] == 80
    assert closure["effective_positions"] == 162
    assert closure["effective_unknown_positions"] == []
    assert closure["effective_correct_positions"] == 50
    assert closure["certifying"] is True
    assert closure["replacement_result"]["candidate_id"] == result["candidate_id"]


def test_frozen_protocol_loader_rejects_recomputed_drift(tmp_path: Path) -> None:
    protocol = ScientificProtocol.model_validate_json(PROTOCOL_PATH.read_bytes())
    changed = protocol.model_copy(update={"analysis_sha256": "1" * 64})
    path = tmp_path / "protocol.json"
    path.write_bytes(canonical_json_bytes(changed))
    with pytest.raises(ValueError, match="scientific protocol identity differs"):
        load_frozen_protocol(REPO, path)
