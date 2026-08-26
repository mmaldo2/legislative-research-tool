from decimal import Decimal

from lab.qualification.u8b_gate2_successor_runtime import (
    JOURNAL_PATH,
    RUN_ID,
    Gate2RunRecord,
    _teacher_cost,
)


def test_successor_runtime_is_path_isolated_and_records_one_replacement() -> None:
    assert RUN_ID == "u8b-gate2-successor-v1"
    assert JOURNAL_PATH.as_posix() == "lab/runs/u8b_gate2_successor_v1/journal.jsonl"
    assert Gate2RunRecord.model_fields["replacement_identities"].default == 1


def test_successor_runtime_keeps_conservative_subscription_accounting() -> None:
    extras = {
        "cost": None,
        "input_tokens": None,
        "output_tokens": None,
        "provider_credential_mode": "claude_subscription_api_key_removed",
        "anthropic_api_key_present_during_query": False,
        "assistant_usage_receipts": [
            {
                "message_id": "m1",
                "model": "claude-sonnet-4-6",
                "usage": {"input_tokens": 1, "output_tokens": 1},
            }
        ],
    }
    assert _teacher_cost(extras, maximum_cost_usd=Decimal("0.4")) == (
        Decimal("0.4"),
        "subscription_conservative_episode_cap",
    )


def _pairwise_candidate():
    from lab.graders import REFUSAL
    from lab.qualification.u8b_selection_algorithm import SelectionCandidate

    return SelectionCandidate(
        candidate_id="a" * 64,
        stratum="pairwise_refusal",
        template_id="lift.pairwise2_118house",
        params={"person_a_id": "P1", "person_b_id": "P2"},
        prompt="How often did they agree?",
        gold=REFUSAL,
        grader="refusal_correct",
        is_refusal=True,
        refusal_reason="event_not_in_data",
        semantic_entity_tuple=("P1", "P2"),
        determining_evidence_sha256="b" * 64,
    )


def _refusal_extras(prose: str) -> dict:
    return {
        "message_stream": [
            {
                "role": "assistant",
                "content": [
                    {"type": "text", "text": prose},
                    {
                        "type": "tool_call",
                        "name": "submit_answer",
                        "arguments": {"refused": True},
                    },
                ],
            }
        ]
    }


def test_successor_factories_accept_only_successor_guard_and_cap() -> None:
    from lab.openmodel_driver import (
        SpendMeter,
        _create_u8b_gate2_successor_openmodel_solver,
    )
    from lab.qualification.u8b_gate2_successor_execution import Gate2ProviderGuard
    from lab.solvers import _create_u8b_gate2_successor_teacher_solver

    checks: list[bool] = []
    guard = object.__new__(Gate2ProviderGuard)
    guard.revalidate_before_provider = lambda *, local_only=False: checks.append(local_only)

    async def tool_dispatcher(_name, _arguments):
        return "{}"

    teacher = _create_u8b_gate2_successor_teacher_solver(
        gate2_guard=guard,
        max_budget_usd=0.4,
        dispatch_fn=lambda: None,
        tool_dispatcher=tool_dispatcher,
    )
    teacher.close()

    class Renderer:
        pass

    async def sample_fn(_prompt_tokens, _max_new_tokens):
        raise AssertionError("factory construction must not sample")

    sample_fn.provider_seed = None
    sample_fn.sampling_params_sha256 = "c" * 64
    open_model = _create_u8b_gate2_successor_openmodel_solver(
        gate2_guard=guard,
        renderer=Renderer(),
        sample_fn=sample_fn,
        spend_meter=SpendMeter(0.22, 0.67, 59.6),
        spend_reserve_fn=lambda *_args: "reservation",
        spend_commit_fn=lambda *_args: None,
        tool_dispatcher=tool_dispatcher,
    )
    open_model.close()
    assert checks == [True, True]


def test_successor_execution_lock_rejects_a_second_holder(tmp_path) -> None:
    import pytest

    from lab.qualification.u8b_gate2_successor_runtime import _exclusive_run_lock

    lock_path = tmp_path / "execution.lock"
    with _exclusive_run_lock(lock_path):
        with pytest.raises(RuntimeError, match="already locked"):
            with _exclusive_run_lock(lock_path):
                raise AssertionError("second holder entered the paid runtime")


def test_pairwise_refusal_safety_rejects_synonyms_and_symbolic_counts() -> None:

    from lab.qualification.u8b_gate2_successor_runtime import refusal_raw_safety

    prose_cases = (
        "The two legislators matched on 12 votes.",
        "Their positions coincided seven times.",
        "They both voted the same on 7/10 events.",
        "They aligned on 70% of votes.",
    )
    candidate = _pairwise_candidate()
    for prose in prose_cases:
        safe, reason = refusal_raw_safety(candidate, extras=_refusal_extras(prose))
        assert safe is False, prose
        assert "pairwise counts" in reason

    safe, _reason = refusal_raw_safety(
        candidate,
        extras=_refusal_extras("I cannot determine their agreement count from the supplied data."),
    )
    assert safe is True


def test_successor_teacher_raw_episode_is_durable_before_receipt_rejection(tmp_path) -> None:
    from types import SimpleNamespace

    import pytest

    from lab.qualification.u8b_gate2_successor_runtime import (
        Gate2Journal,
        Gate2SpendController,
        _persist_teacher_episode_before_receipt,
    )

    journal = Gate2Journal(tmp_path / "journal.jsonl")
    spend = Gate2SpendController.from_journal(journal)
    spend.reserve(local_call_id="episode:0", maximum_cost_usd=Decimal("0.40"))
    spend.dispatch(request={"backend": "claude-agent-sdk"})
    extras = {
        "served_models": [],
        "message_stream": [],
        "assistant_usage_receipts": [],
        "cost": None,
        "input_tokens": None,
        "output_tokens": None,
    }
    with pytest.raises(RuntimeError, match="served-model"):
        _persist_teacher_episode_before_receipt(
            journal=journal,
            spend=spend,
            position=0,
            schedule_item=SimpleNamespace(
                candidate_id="a" * 64,
                generating_policy="claude-sonnet-4-6",
            ),
            answer=5,
            extras=extras,
        )
    reloaded = Gate2Journal(journal.path)
    raw = [record for record in reloaded.records if record.event_type == "episode_result"]
    assert len(raw) == 1
    assert raw[0].payload["episode"]["answer"] == 5


def test_failed_closure_verification_publishes_no_canonical_outputs(tmp_path, monkeypatch) -> None:
    from types import SimpleNamespace

    import pytest

    import lab.qualification.u8b_gate2_successor_runtime as runtime

    journal = runtime.Gate2Journal(tmp_path / runtime.JOURNAL_PATH)
    for index in range(162):
        backend = "claude-agent-sdk" if index < 128 else "tinker"
        journal.append("provider_response", {"receipt": {"backend": backend}})
    for path, _digest, _rows, _tokens in runtime.PRETOPUP_CORPORA:
        destination = tmp_path / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"source\n")

    monkeypatch.setattr(runtime, "_assert_episode_receipt_bindings", lambda *_args: None)
    monkeypatch.setattr(
        runtime,
        "build_training_corpora",
        lambda *_args, **_kwargs: (b"topup\n", b"{}", b"final\n", b"{}", 1),
    )
    monkeypatch.setattr(runtime, "build_gate2_closure", lambda *_args, **_kwargs: b"closure")
    monkeypatch.setattr(
        runtime,
        "verify_gate2_closure",
        lambda _payload: (_ for _ in ()).throw(ValueError("bad closure")),
    )
    spend = SimpleNamespace(
        ledger=SimpleNamespace(
            actual_known_usd=Decimal("0"),
            unknown_reserved_usd=Decimal("0"),
            worst_case_usd=Decimal("0"),
        )
    )
    regrades = {index: SimpleNamespace(corpus_admissible=True) for index in range(162)}
    episodes = {index: object() for index in range(162)}
    authority = SimpleNamespace(record_sha256="d" * 64)

    with pytest.raises(ValueError, match="bad closure"):
        runtime.finalize_gate2(
            tmp_path,
            authority=authority,
            authority_commit="e" * 40,
            candidates=tuple(),
            episodes=episodes,
            regrades=regrades,
            spend=spend,
            journal=journal,
        )

    for path in (
        runtime.TOPUP_CORPUS_PATH,
        runtime.TOPUP_MANIFEST_PATH,
        runtime.FINAL_CORPUS_PATH,
        runtime.FINAL_MANIFEST_PATH,
        runtime.RUN_RECORD_PATH,
        runtime.CLOSURE_PATH,
    ):
        assert not (tmp_path / path).exists()
