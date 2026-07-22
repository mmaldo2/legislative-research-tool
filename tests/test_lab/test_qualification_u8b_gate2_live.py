from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from lab.qualification.canonical import canonical_json_bytes, sha256_digest
from lab.qualification.u8b_gate2_active import (
    ACTIVE_TRANSMISSION_CATEGORIES,
    ActiveRunStore,
    ProviderBoundaryCounters,
    ScientificProtocol,
)
from lab.qualification.u8b_gate2_live import (
    LiveEpisode,
    build_external_authorization,
    build_live_runner,
    load_frozen_protocol,
    operational_smoke_protocol,
    preflight_live_run,
    provider_payload_from_episode,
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
                answer=candidate.gold,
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
    assert evidence.answer is not None
    assert evidence.tool_calls[0].name == "submit_answer"
    assert b"must never persist" not in canonical_json_bytes(evidence)


def test_preflight_is_repeatable_and_never_constructs_provider_executor(tmp_path: Path) -> None:
    protocol = load_frozen_protocol(REPO, PROTOCOL_PATH)
    authorization = build_external_authorization(
        protocol,
        run_id="repeatable-preflight",
        spend_cap_usd="109.24631040",
        cap_basis="incremental_new_run",
        historical_liability_usd="0",
        expires_at=_expires(),
    )
    factory_calls = 0

    def forbidden_factory():
        nonlocal factory_calls
        factory_calls += 1
        pytest.fail("preflight must not construct a provider executor")

    for _ in range(2):
        result = preflight_live_run(
            REPO,
            protocol,
            authorization,
            tmp_path,
            executor_factory=forbidden_factory,
            verify_runtime=False,
            sandbox_preflight=lambda: None,
        )
        assert result["provider_calls"] == 0

    assert factory_calls == 0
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


def test_frozen_protocol_loader_rejects_recomputed_drift(tmp_path: Path) -> None:
    protocol = ScientificProtocol.model_validate_json(PROTOCOL_PATH.read_bytes())
    changed = protocol.model_copy(update={"analysis_sha256": "1" * 64})
    path = tmp_path / "protocol.json"
    path.write_bytes(canonical_json_bytes(changed))
    with pytest.raises(ValueError, match="scientific protocol identity differs"):
        load_frozen_protocol(REPO, path)
