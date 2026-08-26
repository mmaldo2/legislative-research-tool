from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from lab.qualification.canonical import canonical_json_bytes
from lab.qualification.store import atomic_write_new
from lab.qualification.u8b_gate2_active import (
    ACTIVE_TRANSMISSION_CATEGORIES,
    ActiveGate2Runner,
    ActiveOutcome,
    ActiveOutcomeKind,
    ActiveProviderAdapter,
    ActiveRunStore,
    ApparatusPauseError,
    AuthorizationRevocation,
    DispatchNotSentError,
    DispatchUncertainError,
    EvidenceMessage,
    ExecutionIdentity,
    GradeResult,
    ProviderBoundaryCounters,
    ProviderEvidence,
    ProviderNoSendProof,
    RunLockedError,
    ScientificProtocol,
    ScopedAuthorization,
    build_local_readiness_schedule,
    extract_provider_evidence,
    semantic_artifact_digest,
    semantic_source_digest,
    verify_execution_identity,
)
from lab.qualification.u8b_gate2_v6_execution import _assert_closed_v5_evidence

REPO = Path(__file__).resolve().parents[2]


def _protocol(*, positions: int = 2) -> ScientificProtocol:
    schedule = tuple(
        {
            "position": position,
            "candidate_id": f"candidate-{position}",
            "route": "claude" if position % 2 == 0 else "tinker",
            "model": "claude-sonnet-4-6" if position % 2 == 0 else "Qwen/Qwen3.5-4B",
            "adapter_id": None if position % 2 == 0 else "r4sft0-ep2",
            "maximum_debit_usd": "0.69" if position % 2 == 0 else "0.46018560",
        }
        for position in range(positions)
    )
    return ScientificProtocol.create(
        schedule=schedule,
        candidate_set_sha256="a" * 64,
        provider_policy_sha256="b" * 64,
        tool_surface_sha256="c" * 64,
        grader_sha256="d" * 64,
        analysis_sha256="e" * 64,
        exposure_sha256="f" * 64,
        required_transmission_categories=ACTIVE_TRANSMISSION_CATEGORIES,
    )


def _authorization(protocol: ScientificProtocol, *, cap: str = "2.00") -> ScopedAuthorization:
    return ScopedAuthorization.create(
        run_id="active-test-run",
        protocol_sha256=protocol.record_sha256,
        provider_routes=("claude", "tinker"),
        model_routes=("claude-sonnet-4-6", "Qwen/Qwen3.5-4B"),
        transmission_categories=ACTIVE_TRANSMISSION_CATEGORIES,
        spend_cap_usd=cap,
        cap_basis="incremental_new_run",
        expires_at=(datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        execution_scope="local_simulation",
    )


def _evidence(position: int, answer: object = "answer") -> ProviderEvidence:
    route = "claude" if position % 2 == 0 else "tinker"
    return ProviderEvidence(
        schedule_position=position,
        candidate_id=f"candidate-{position}",
        provider=route,
        model="claude-sonnet-4-6" if route == "claude" else "Qwen/Qwen3.5-4B",
        adapter_id=None if route == "claude" else "r4sft0-ep2",
        answer=answer,
        messages=(EvidenceMessage(role="assistant", content=json.dumps(answer)),),
        tool_calls=(),
        tool_observations=(),
        usage={"input_tokens": 1, "output_tokens": 1, "cost_usd": "0.01"},
        stop_reason="end_turn",
        started_at="2026-07-22T00:00:00+00:00",
        completed_at="2026-07-22T00:00:01+00:00",
    )


def _grade(_position, evidence: ProviderEvidence) -> GradeResult:
    correct = json.loads(evidence.messages[-1].content) == "answer"
    return GradeResult(
        outcome=ActiveOutcome(
            kind=ActiveOutcomeKind.SUCCESS if correct else ActiveOutcomeKind.MODEL_FAILURE,
            code="correct" if correct else "wrong_answer",
            owner="model",
        ),
        correct=correct,
    )


def test_structured_identity_is_newline_semantic() -> None:
    lf = b'{\n  "a": 1,\n  "b": [2, 3]\n}\n'
    crlf = lf.replace(b"\n", b"\r\n")
    assert semantic_artifact_digest(lf) == semantic_artifact_digest(crlf)


def test_source_identity_is_newline_semantic_and_content_sensitive(tmp_path: Path) -> None:
    source = tmp_path / "grader.py"
    source.write_bytes(b"def grade():\r\n    return True\r\n")
    crlf = semantic_source_digest(tmp_path, ("grader.py",))
    source.write_bytes(b"def grade():\n    return True\n")
    assert semantic_source_digest(tmp_path, ("grader.py",)) == crlf
    source.write_bytes(b"def grade():\n    return False\n")
    assert semantic_source_digest(tmp_path, ("grader.py",)) != crlf


def test_scientific_artifact_drift_changes_protocol_identity() -> None:
    protocol = _protocol(positions=1)
    changed = ScientificProtocol.create(
        schedule=protocol.schedule,
        candidate_set_sha256=protocol.candidate_set_sha256,
        provider_policy_sha256=protocol.provider_policy_sha256,
        tool_surface_sha256=protocol.tool_surface_sha256,
        grader_sha256="1" * 64,
        analysis_sha256=protocol.analysis_sha256,
        exposure_sha256=protocol.exposure_sha256,
        required_transmission_categories=protocol.required_transmission_categories,
    )
    assert changed.record_sha256 != protocol.record_sha256


def test_execution_identity_checks_only_bounded_runtime_paths(tmp_path: Path) -> None:
    identity = ExecutionIdentity(
        implementation_commit="1" * 40,
        active_runtime_paths=("lab/qualification/active.py",),
        python_version="3.12.0",
        required_packages={"pydantic": "2.11.0"},
        lockfile_sha256="2" * 64,
        container_image_id=None,
    )
    verify_execution_identity(
        tmp_path,
        identity,
        observed_commit="1" * 40,
        dirty_paths=("docs/notes.md",),
        python_version="3.12.0",
        package_versions={"pydantic": "2.11.0"},
    )
    with pytest.raises(RuntimeError, match="active runtime path"):
        verify_execution_identity(
            tmp_path,
            identity,
            observed_commit="1" * 40,
            dirty_paths=("lab/qualification/active.py",),
            python_version="3.12.0",
            package_versions={"pydantic": "2.11.0"},
        )


def test_preflight_failure_consumes_no_authorization(tmp_path: Path) -> None:
    protocol = _protocol(positions=1)
    authorization = _authorization(protocol)
    store = ActiveRunStore(tmp_path)
    calls = 0

    def preflight() -> None:
        raise RuntimeError("docker unavailable")

    def dispatch(_position, _call_id):
        nonlocal calls
        calls += 1
        return _evidence(0)

    runner = ActiveGate2Runner(protocol, authorization, store, dispatch, _grade)
    with pytest.raises(RuntimeError, match="docker unavailable"):
        runner.run(preflight=preflight)
    assert calls == 0
    assert store.position_states() == ()
    assert store.reserved_usd() == Decimal("0")


def test_external_dispatch_requires_bound_execution_identity(tmp_path: Path) -> None:
    protocol = _protocol(positions=1)
    authorization = ScopedAuthorization.create(
        run_id="external-test-run",
        protocol_sha256=protocol.record_sha256,
        provider_routes=("claude", "tinker"),
        model_routes=("claude-sonnet-4-6", "Qwen/Qwen3.5-4B"),
        transmission_categories=ACTIVE_TRANSMISSION_CATEGORIES,
        spend_cap_usd="2.00",
        cap_basis="incremental_new_run",
        expires_at=(datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        execution_scope="external",
    )
    counters = ProviderBoundaryCounters()
    adapter = ActiveProviderAdapter(
        {
            "claude": lambda _position, _call_id: {},
            "tinker": lambda _position, _call_id: {},
        },
        transmission_categories=ACTIVE_TRANSMISSION_CATEGORIES,
        counters=counters,
        external=True,
        runtime_paths=("lab/provider_transport.py",),
    )
    with pytest.raises(RuntimeError, match="execution identity"):
        ActiveGate2Runner(protocol, authorization, ActiveRunStore(tmp_path), adapter, _grade).run()
    assert counters.external_provider_calls == 0


def test_intent_is_durable_before_dispatch_and_uncertain_is_not_retried(tmp_path: Path) -> None:
    protocol = _protocol(positions=1)
    authorization = _authorization(protocol)
    store = ActiveRunStore(tmp_path)
    calls = 0

    def dispatch(position, call_id):
        nonlocal calls
        calls += 1
        state = store.position_state(position.position)
        assert state is not None
        assert state.status == "dispatch_intent"
        assert state.call_id == call_id
        raise DispatchUncertainError("connection state unknown")

    runner = ActiveGate2Runner(protocol, authorization, store, dispatch, _grade)
    with pytest.raises(DispatchUncertainError):
        runner.run()
    with pytest.raises(ApparatusPauseError, match="operator review"):
        runner.run()
    report = runner.run()
    assert calls == 1
    assert report.completed_positions == 1
    assert report.unknown_positions == (0,)


def test_new_apparatus_outcome_pauses_before_next_reservation(tmp_path: Path) -> None:
    protocol = _protocol(positions=2)
    authorization = _authorization(protocol)
    store = ActiveRunStore(tmp_path)
    calls: list[int] = []

    def dispatch(position, _call_id):
        calls.append(position.position)
        return _evidence(position.position)

    def apparatus_grade(_position, _evidence):
        return GradeResult(
            outcome=ActiveOutcome(
                kind=ActiveOutcomeKind.UNKNOWN_DISPATCH,
                code="provider_unavailable",
                owner="apparatus",
            ),
            correct=None,
        )

    runner = ActiveGate2Runner(protocol, authorization, store, dispatch, apparatus_grade)
    with pytest.raises(ApparatusPauseError, match="position 0"):
        runner.run()

    assert calls == [0]
    assert store.position_state(0).status == "completed"
    assert store.position_state(1) is None


def test_saved_raw_replays_after_grader_repair_without_second_dispatch(tmp_path: Path) -> None:
    protocol = _protocol(positions=1)
    authorization = _authorization(protocol)
    store = ActiveRunStore(tmp_path)
    calls = 0

    def dispatch(_position, _call_id):
        nonlocal calls
        calls += 1
        return _evidence(0)

    def broken_grade(_position, _evidence):
        raise RuntimeError("mapper bug")

    with pytest.raises(RuntimeError, match="mapper bug"):
        ActiveGate2Runner(protocol, authorization, store, dispatch, broken_grade).run()
    assert calls == 1
    assert store.position_state(0).status == "raw_saved"
    report = ActiveGate2Runner(protocol, authorization, store, dispatch, _grade).run()
    assert calls == 1
    assert report.correct_positions == 1


def test_closure_replay_rejects_a_tampered_cached_verdict(tmp_path: Path) -> None:
    protocol = _protocol(positions=1)
    authorization = _authorization(protocol)
    store = ActiveRunStore(tmp_path)
    runner = ActiveGate2Runner(
        protocol, authorization, store, lambda _position, _call_id: _evidence(0), _grade
    )
    with pytest.raises(RuntimeError, match="pause before closure"):
        runner.run(
            before_closure=lambda: (_ for _ in ()).throw(RuntimeError("pause before closure"))
        )
    state_path = tmp_path / "positions/0000.json"
    payload = json.loads(state_path.read_text(encoding="utf-8"))
    payload["outcome"] = {
        "kind": "model_failure",
        "code": "wrong_answer",
        "owner": "model",
        "intention_to_treat": True,
    }
    payload["correct"] = False
    state_path.write_bytes(canonical_json_bytes(payload))
    with pytest.raises(RuntimeError, match="cached result"):
        ActiveGate2Runner(
            protocol,
            authorization,
            store,
            lambda _position, _call_id: pytest.fail("closure replay must not redispatch"),
            _grade,
        ).run()


def test_provider_proof_of_no_send_releases_reservation_for_safe_retry(tmp_path: Path) -> None:
    protocol = _protocol(positions=1)
    authorization = _authorization(protocol, cap="0.69")
    store = ActiveRunStore(tmp_path)
    calls = 0

    def dispatch(position, call_id):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise DispatchNotSentError(
                ProviderNoSendProof(
                    schedule_position=position.position,
                    call_id=call_id,
                    provider=position.route,
                    checked_at=datetime.now(UTC).isoformat(),
                )
            )
        return _evidence(0)

    runner = ActiveGate2Runner(protocol, authorization, store, dispatch, _grade)
    with pytest.raises(DispatchNotSentError):
        runner.run()
    assert store.reserved_usd() == 0
    assert store.position_state(0).status == "not_sent"
    report = runner.run()
    assert report.completed_positions == 1
    assert calls == 2


def test_live_price_only_blocks_when_next_reservation_exceeds_cap(tmp_path: Path) -> None:
    protocol = _protocol(positions=1)
    authorization = _authorization(protocol, cap="0.70")
    store = ActiveRunStore(tmp_path)
    runner = ActiveGate2Runner(
        protocol, authorization, store, lambda _position, _call_id: _evidence(0), _grade
    )
    report = runner.run(reservation_price=lambda _position: Decimal("0.70"))
    assert report.reserved_usd == "0.70"

    second_store = ActiveRunStore(tmp_path / "over")
    blocked = ActiveGate2Runner(
        protocol,
        authorization,
        second_store,
        lambda _position, _call_id: _evidence(0),
        _grade,
    )
    with pytest.raises(RuntimeError, match="remaining cap"):
        blocked.run(reservation_price=lambda _position: Decimal("0.71"))
    assert second_store.position_states() == ()


def test_live_quote_cannot_underreserve_the_frozen_maximum(tmp_path: Path) -> None:
    protocol = _protocol(positions=1)
    report = ActiveGate2Runner(
        protocol,
        _authorization(protocol, cap="0.69"),
        ActiveRunStore(tmp_path),
        lambda _position, _call_id: _evidence(0),
        _grade,
    ).run(reservation_price=lambda _position: Decimal("0"))
    assert report.reserved_usd == "0.69"


def test_receipt_overrun_preserves_raw_and_blocks_closure(tmp_path: Path) -> None:
    protocol = _protocol(positions=1)
    store = ActiveRunStore(tmp_path)
    expensive = _evidence(0).model_copy(
        update={"usage": {"input_tokens": 1, "output_tokens": 1, "cost_usd": "0.70"}}
    )
    with pytest.raises(RuntimeError, match="receipt exceeds"):
        ActiveGate2Runner(
            protocol,
            _authorization(protocol, cap="0.69"),
            store,
            lambda _position, _call_id: expensive,
            _grade,
        ).run()
    assert store.position_state(0).status == "raw_saved"
    assert (tmp_path / "raw/0000.json").exists()


def test_grade_result_rejects_contradictory_outcome() -> None:
    with pytest.raises(ValueError, match="correctness verdict"):
        GradeResult(
            outcome=ActiveOutcome(
                kind=ActiveOutcomeKind.SUCCESS, code="contradiction", owner="model"
            ),
            correct=False,
        )


def test_combined_cap_reserves_historical_liability_without_spending_it_again(
    tmp_path: Path,
) -> None:
    protocol = _protocol(positions=1)
    authorization = ScopedAuthorization.create(
        run_id="combined-cap",
        protocol_sha256=protocol.record_sha256,
        provider_routes=("claude",),
        model_routes=("claude-sonnet-4-6",),
        transmission_categories=("prompts",),
        spend_cap_usd="1.69",
        historical_liability_usd="1.00",
        cap_basis="combined_with_historical_liability",
        expires_at=(datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        execution_scope="local_simulation",
    )
    report = ActiveGate2Runner(
        protocol,
        authorization,
        ActiveRunStore(tmp_path),
        lambda _position, _call_id: _evidence(0),
        _grade,
    ).run()
    assert report.reserved_usd == "0.69"


def test_run_authority_is_immutable_across_resumes(tmp_path: Path) -> None:
    protocol = _protocol(positions=1)
    authorization = _authorization(protocol)
    store = ActiveRunStore(tmp_path)
    ActiveGate2Runner(
        protocol, authorization, store, lambda _position, _call_id: _evidence(0), _grade
    ).run()
    changed = authorization.model_copy(
        update={"spend_cap_usd": "9.00", "authorization_id": "9" * 64}
    )
    with pytest.raises(ValueError, match="authorization identity differs"):
        ActiveGate2Runner(
            protocol, changed, store, lambda _position, _call_id: _evidence(0), _grade
        )


def test_runner_rejects_a_stale_protocol_digest(tmp_path: Path) -> None:
    protocol = _protocol(positions=1)
    changed = protocol.model_copy(update={"analysis_sha256": "1" * 64})
    with pytest.raises(ValueError, match="scientific protocol identity differs"):
        ActiveGate2Runner(
            changed,
            _authorization(protocol),
            ActiveRunStore(tmp_path),
            lambda _position, _call_id: _evidence(0),
            _grade,
        )


def test_orphaned_durable_raw_is_recovered_before_unknown_classification(
    tmp_path: Path,
) -> None:
    protocol = _protocol(positions=1)
    authorization = _authorization(protocol)
    store = ActiveRunStore(tmp_path)
    store.reserve_intent(protocol.schedule[0], authorization, now=datetime.now(UTC))
    atomic_write_new(store.raw_dir / "0000.json", canonical_json_bytes(_evidence(0)))
    calls = 0

    def dispatch(_position, _call_id):
        nonlocal calls
        calls += 1
        return _evidence(0)

    report = ActiveGate2Runner(protocol, authorization, store, dispatch, _grade).run()
    assert calls == 0
    assert report.correct_positions == 1


def test_orphaned_raw_with_wrong_arm_identity_is_rejected(tmp_path: Path) -> None:
    protocol = _protocol(positions=1)
    authorization = _authorization(protocol)
    store = ActiveRunStore(tmp_path)
    store.reserve_intent(protocol.schedule[0], authorization, now=datetime.now(UTC))
    wrong = _evidence(0).model_copy(update={"model": "wrong-model"})
    atomic_write_new(store.raw_dir / "0000.json", canonical_json_bytes(wrong))
    with pytest.raises(RuntimeError, match="another frozen position"):
        store.recover_raw(protocol.schedule[0])


def test_expiry_blocks_new_dispatch(tmp_path: Path) -> None:
    protocol = _protocol(positions=1)
    expired = ScopedAuthorization.create(
        run_id="expired-run",
        protocol_sha256=protocol.record_sha256,
        provider_routes=("claude",),
        model_routes=("claude-sonnet-4-6",),
        transmission_categories=("local_fixtures_only",),
        spend_cap_usd="1.00",
        cap_basis="incremental_new_run",
        expires_at="2026-07-21T00:00:00+00:00",
        execution_scope="local_simulation",
    )
    calls = 0

    def dispatch(_position, _call_id):
        nonlocal calls
        calls += 1
        return _evidence(0)

    with pytest.raises(RuntimeError, match="expired"):
        ActiveGate2Runner(
            protocol,
            expired,
            ActiveRunStore(tmp_path),
            dispatch,
            _grade,
            now=lambda: datetime(2026, 7, 22, tzinfo=UTC),
        ).run()
    assert calls == 0


def test_expiry_does_not_block_replay_of_saved_raw(tmp_path: Path) -> None:
    protocol = _protocol(positions=1)
    authorization = _authorization(protocol)
    store = ActiveRunStore(tmp_path)
    store.reserve_intent(protocol.schedule[0], authorization, now=datetime.now(UTC))
    store.persist_raw(0, _evidence(0))
    report = ActiveGate2Runner(
        protocol,
        authorization,
        store,
        lambda _position, _call_id: pytest.fail("saved raw must not redispatch"),
        _grade,
        now=lambda: datetime(2026, 7, 23, tzinfo=UTC),
    ).run()
    assert report.correct_positions == 1


def test_execution_window_starts_at_first_dispatch(tmp_path: Path) -> None:
    protocol = _protocol(positions=2)
    authorization = _authorization(protocol)
    start = datetime(2026, 7, 22, tzinfo=UTC)
    store = ActiveRunStore(tmp_path)
    authorization_values = authorization.model_dump(exclude={"authorization_id"})
    authorization_values["expires_at"] = "2026-08-01T00:00:00+00:00"
    long_authorization = ScopedAuthorization.create(**authorization_values)
    runner = ActiveGate2Runner(
        protocol,
        long_authorization,
        store,
        lambda _position, _call_id: (_ for _ in ()).throw(DispatchUncertainError("unknown")),
        _grade,
        now=lambda: start,
    )
    with pytest.raises(DispatchUncertainError):
        runner.run()
    late = ActiveGate2Runner(
        protocol,
        runner.authorization,
        store,
        lambda _position, _call_id: _evidence(0),
        _grade,
        now=lambda: start + timedelta(hours=73),
    )
    with pytest.raises(RuntimeError, match="window"):
        late.run()


def test_execution_window_blocks_late_raw_replay_closure(tmp_path: Path) -> None:
    protocol = _protocol(positions=1)
    authorization_values = _authorization(protocol).model_dump(exclude={"authorization_id"})
    authorization_values["expires_at"] = "2026-08-01T00:00:00+00:00"
    authorization = ScopedAuthorization.create(**authorization_values)
    start = datetime(2026, 7, 22, tzinfo=UTC)
    store = ActiveRunStore(tmp_path)
    store.reserve_intent(protocol.schedule[0], authorization, now=start)
    store.persist_raw(0, _evidence(0))
    with pytest.raises(RuntimeError, match="window"):
        ActiveGate2Runner(
            protocol,
            authorization,
            store,
            lambda _position, _call_id: pytest.fail("late replay must not dispatch"),
            _grade,
            now=lambda: start + timedelta(hours=73),
        ).run()


def test_revocation_is_separate_and_fails_before_dispatch(tmp_path: Path) -> None:
    protocol = _protocol(positions=1)
    authorization = _authorization(protocol)
    revocation = AuthorizationRevocation(
        authorization_id=authorization.authorization_id,
        revoked_at=datetime.now(UTC).isoformat(),
        reason="user_revoked",
    )
    calls = 0

    def dispatch(_position, _call_id):
        nonlocal calls
        calls += 1
        return _evidence(0)

    runner = ActiveGate2Runner(
        protocol,
        authorization,
        ActiveRunStore(tmp_path),
        dispatch,
        _grade,
        revocation=revocation,
    )
    with pytest.raises(RuntimeError, match="revoked"):
        runner.run()
    assert calls == 0


def test_mid_run_revocation_stops_before_the_next_dispatch(tmp_path: Path) -> None:
    protocol = _protocol(positions=2)
    authorization = _authorization(protocol)
    store = ActiveRunStore(tmp_path)
    calls = 0

    def dispatch(position, _call_id):
        nonlocal calls
        calls += 1
        if position.position == 0:
            store.publish_revocation(
                AuthorizationRevocation(
                    authorization_id=authorization.authorization_id,
                    revoked_at=datetime.now(UTC).isoformat(),
                    reason="stop_after_first",
                ),
                authorization,
            )
        return _evidence(position.position)

    with pytest.raises(RuntimeError, match="revoked"):
        ActiveGate2Runner(protocol, authorization, store, dispatch, _grade).run()
    assert calls == 1
    assert store.position_state(0).status == "completed"
    assert store.position_state(1) is None


def test_provider_payload_is_allowlisted_without_recursive_secret_scan() -> None:
    payload = {
        "answer": "answer",
        "messages": [{"role": "assistant", "content": "the word authorization is evidence"}],
        "tool_calls": [{"name": "lookup", "arguments": {"member": "A"}, "call_id": "c1"}],
        "tool_observations": [{"call_id": "c1", "content": {"votes": [1]}}],
        "usage": {"input_tokens": 5, "output_tokens": 2, "cost_usd": "0.01"},
        "stop_reason": "end_turn",
        "started_at": "2026-07-22T00:00:00+00:00",
        "completed_at": "2026-07-22T00:00:01+00:00",
        "headers": {"authorization": "Bearer secret"},
        "environment": {"TINKER_API_KEY": "secret"},
        "sdk_internal": {"exception": "secret"},
    }
    evidence, ignored = extract_provider_evidence(
        payload,
        schedule_position=0,
        candidate_id="candidate-0",
        provider="claude",
        model="claude-sonnet-4-6",
        adapter_id=None,
    )
    encoded = canonical_json_bytes(evidence)
    assert b"Bearer secret" not in encoded
    assert b"TINKER_API_KEY" not in encoded
    assert set(ignored) == {"environment:dict", "headers:dict", "sdk_internal:dict"}
    assert b"the word authorization is evidence" in encoded


def test_raw_evidence_is_never_overwritten(tmp_path: Path) -> None:
    protocol = _protocol(positions=1)
    authorization = _authorization(protocol)
    store = ActiveRunStore(tmp_path)
    state = store.reserve_intent(protocol.schedule[0], authorization, now=datetime.now(UTC))
    store.persist_raw(0, _evidence(0))
    with pytest.raises(RuntimeError, match="overwrite"):
        store.persist_raw(0, _evidence(0))
    assert store.position_state(0).call_id == state.call_id


def test_run_lock_rejects_a_second_owner(tmp_path: Path) -> None:
    store = ActiveRunStore(tmp_path)
    with store.lock():
        with pytest.raises(RunLockedError):
            with store.lock(blocking=False):
                pass


def test_local_readiness_schedule_is_exact_and_provider_free(tmp_path: Path) -> None:
    report = build_local_readiness_schedule(tmp_path)
    assert report.total_positions == 162
    assert report.route_counts == {"claude": 128, "tinker": 34}
    assert report.completed_positions == 162
    assert report.unknown_positions == (80,)
    assert report.duplicate_dispatches == 0
    assert report.correct_positions == 161
    assert report.outcome_counts == {"success": 161, "unknown_dispatch": 1}
    assert report.replay_result_sha256
    assert report.local_adapter_calls == 162
    assert report.external_provider_calls == 0
    assert report.network_calls == 0
    assert report.credential_resolutions == 0
    assert report.training_calls == 0
    assert report.final_manifest_sha256
    assert build_local_readiness_schedule(tmp_path / "repeat") == report


def test_retained_v5_evidence_is_replayable_and_noncertifying() -> None:
    journal = REPO / "lab/qualification/runs/u8b_gate2_v2_primary_v5/journal.jsonl"
    if not journal.exists():
        pytest.skip("retained local V5 evidence is distributed outside the Git checkout")
    _assert_closed_v5_evidence(REPO)
