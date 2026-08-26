from decimal import Decimal

import pytest

from lab.qualification.models import AnswerDisposition, EpisodeOutcome, OutcomeKind
from lab.qualification.u8b_gate2_v2_runtime import (
    EpisodeExecution,
    EpisodePlan,
    Gate2V2Journal,
    Gate2V2Runner,
    PersistedProviderEvidence,
    PostProviderApparatusError,
    replay_runtime,
)


def _outcome(kind: OutcomeKind) -> EpisodeOutcome:
    apparatus = kind in {
        OutcomeKind.APPARATUS_FAILURE,
        OutcomeKind.EVALUATOR_VALIDATOR_FAILURE,
        OutcomeKind.TOOL_FAILURE,
    }
    return EpisodeOutcome(
        kind=kind,
        code=kind.value,
        answer_disposition=(
            AnswerDisposition.ANSWERED
            if kind == OutcomeKind.SUCCESS
            else AnswerDisposition.NO_ANSWER
        ),
        claim_excluded=apparatus,
    )


def _plan(position: int, maximum: str = "0.69") -> EpisodePlan:
    return EpisodePlan(
        schedule_position=position,
        candidate_id=f"{position + 1:064x}",
        family="covoting",
        maximum_debit_usd=maximum,
    )


def _execution(
    kind: OutcomeKind,
    *,
    cash: str | None = "0.10",
    usage: str | None = "0.08",
    debit: str = "0.10",
    admitted: bool = False,
) -> EpisodeExecution:
    return EpisodeExecution(
        outcome=_outcome(kind),
        raw_episode_sha256="a" * 64,
        provider_billed_cash_usd=cash,
        diagnostic_usage_usd=usage,
        conservative_debit_usd=debit,
        corpus_admissible=admitted,
        receipt={"provider": "local-fake"},
    )


def test_primary_continues_after_model_owned_failure_and_replays_three_ledgers(tmp_path) -> None:
    journal = Gate2V2Journal(tmp_path / "journal.jsonl")
    results = iter(
        [
            _execution(OutcomeKind.CONTROLLED_EXHAUSTION, cash=None, debit="0.69"),
            _execution(OutcomeKind.SUCCESS, cash="0.20", usage="0.15", debit="0.20"),
        ]
    )
    calls = []

    def driver(plan):
        calls.append(plan.schedule_position)
        return next(results)

    summary = Gate2V2Runner(
        journal=journal,
        hard_cap_usd=Decimal("2.18"),
        retained_liability_usd=Decimal("0.80"),
    ).run_primary((_plan(0), _plan(1)), driver)

    assert calls == [0, 1]
    assert summary.status == "COMPLETE/PRIMARY"
    assert summary.outcome_counts == {
        "controlled_exhaustion": 1,
        "success": 1,
    }
    replay = replay_runtime(journal.path, hard_cap_usd=Decimal("2.18"))
    assert replay.provider_billed_cash_usd == Decimal("0.20")
    assert replay.billed_cash_unavailable_episodes == 1
    assert replay.conservative_experiment_debit_usd == Decimal("1.69")
    assert replay.diagnostic_token_priced_usage_usd == Decimal("0.23")


def test_apparatus_outcome_stops_before_next_dispatch(tmp_path) -> None:
    journal = Gate2V2Journal(tmp_path / "journal.jsonl")
    calls = []

    def driver(plan):
        calls.append(plan.schedule_position)
        return _execution(OutcomeKind.TOOL_FAILURE, debit="0.69")

    summary = Gate2V2Runner(journal=journal, hard_cap_usd=Decimal("2.18")).run_primary(
        (_plan(0), _plan(1)), driver
    )

    assert calls == [0]
    assert summary.status == "TERMINAL/APPARATUS_FAILURE"
    assert sum(record.event_type == "provider_dispatched" for record in journal.records) == 1


def test_provider_exception_retains_reservation_and_redacts_secret(tmp_path) -> None:
    journal = Gate2V2Journal(tmp_path / "journal.jsonl")

    def driver(_plan):
        raise RuntimeError("Bearer sentinel-secret-value")

    summary = Gate2V2Runner(journal=journal, hard_cap_usd=Decimal("1.49")).run_primary(
        (_plan(0),), driver
    )

    assert summary.status == "TERMINAL/APPARATUS_FAILURE"
    payload = journal.path.read_bytes()
    assert b"sentinel-secret-value" not in payload
    assert b"<redacted>" in payload
    replay = replay_runtime(journal.path, hard_cap_usd=Decimal("1.49"))
    assert replay.conservative_experiment_debit_usd == Decimal("0.69")
    assert replay.unknown_usage_episodes == 1


def test_unknown_usage_is_terminal_even_with_a_model_outcome(tmp_path) -> None:
    journal = Gate2V2Journal(tmp_path / "journal.jsonl")
    execution = _execution(OutcomeKind.SUCCESS, usage=None, debit="0.69")

    summary = Gate2V2Runner(journal=journal, hard_cap_usd=Decimal("1.49")).run_primary(
        (_plan(0),), lambda _plan: execution
    )

    assert summary.status == "TERMINAL/APPARATUS_FAILURE"
    assert journal.records[-1].event_type == "incident"


def test_existing_journal_is_one_shot_and_never_resumes(tmp_path) -> None:
    path = tmp_path / "journal.jsonl"
    Gate2V2Runner(journal=Gate2V2Journal(path), hard_cap_usd=Decimal("1.49")).run_primary(
        (_plan(0),), lambda _plan: _execution(OutcomeKind.SUCCESS)
    )

    with pytest.raises(RuntimeError, match="one-shot"):
        Gate2V2Runner(journal=Gate2V2Journal(path), hard_cap_usd=Decimal("1.49")).run_primary(
            (_plan(0),), lambda _plan: _execution(OutcomeKind.SUCCESS)
        )


def test_reserve_stops_early_at_admission_target_and_keeps_unused_suffix(tmp_path) -> None:
    journal = Gate2V2Journal(tmp_path / "journal.jsonl")
    calls = []

    def driver(plan):
        calls.append(plan.schedule_position)
        return _execution(OutcomeKind.SUCCESS, admitted=True)

    summary = Gate2V2Runner(journal=journal, hard_cap_usd=Decimal("3.56")).run_reserve(
        (_plan(0), _plan(1), _plan(2), _plan(3)),
        driver,
        initial_admitted_rows=160,
        target_admitted_rows=162,
    )

    assert calls == [0, 1]
    assert summary.status == "COMPLETE/CORPUS"
    assert summary.unused_positions == (2, 3)


def test_journal_rejects_secret_fields_and_torn_or_tampered_bytes(tmp_path) -> None:
    path = tmp_path / "journal.jsonl"
    journal = Gate2V2Journal(path)
    with pytest.raises(ValueError, match="secret-bearing field"):
        journal.append("incident", {"authorization_header": "Bearer x"})

    journal.append("run_started", {"mode": "primary"})
    canonical = path.read_bytes()
    path.write_bytes(canonical[:-1])
    with pytest.raises(ValueError, match="torn"):
        Gate2V2Journal(path)

    path.write_bytes(canonical.replace(b"primary", b"reserve"))
    with pytest.raises(ValueError):
        Gate2V2Journal(path)


def test_secret_bearing_receipt_fails_closed_and_retains_reservation(tmp_path) -> None:
    journal = Gate2V2Journal(tmp_path / "journal.jsonl")
    execution = _execution(OutcomeKind.SUCCESS).model_copy(
        update={"receipt": {"authorization_header": "Bearer sentinel-receipt-secret"}}
    )

    summary = Gate2V2Runner(journal=journal, hard_cap_usd=Decimal("0.69")).run_primary(
        (_plan(0),), lambda _plan: execution
    )

    assert summary.status == "TERMINAL/APPARATUS_FAILURE"
    assert journal.records[-1].event_type == "incident"
    assert b"sentinel-receipt-secret" not in journal.path.read_bytes()
    replay = replay_runtime(journal.path, hard_cap_usd=Decimal("0.69"))
    assert replay.conservative_experiment_debit_usd == Decimal("0.69")
    assert replay.unknown_usage_episodes == 1


def test_invalid_driver_result_fails_closed_instead_of_escaping(tmp_path) -> None:
    journal = Gate2V2Journal(tmp_path / "journal.jsonl")

    summary = Gate2V2Runner(journal=journal, hard_cap_usd=Decimal("0.69")).run_primary(
        (_plan(0),),
        lambda _plan: {"not": "an execution"},  # type: ignore[return-value]
    )

    assert summary.status == "TERMINAL/APPARATUS_FAILURE"
    assert journal.records[-1].event_type == "incident"
    assert replay_runtime(
        journal.path, hard_cap_usd=Decimal("0.69")
    ).conservative_experiment_debit_usd == Decimal("0.69")


def test_incident_append_failure_does_not_double_count_persisted_receipt(tmp_path) -> None:
    journal = Gate2V2Journal(tmp_path / "journal.jsonl")
    append = journal.append
    incident_attempted = False

    def fail_first_incident(event_type, payload):
        nonlocal incident_attempted
        if event_type == "incident" and not incident_attempted:
            incident_attempted = True
            raise OSError("fault injected after receipt append")
        return append(event_type, payload)

    journal.append = fail_first_incident
    evidence = PersistedProviderEvidence(
        provider_billed_cash_usd=None,
        diagnostic_usage_usd="0.01",
        conservative_debit_usd="0.69",
        receipt={"provider": "saved-fixture"},
    )

    def driver(_plan):
        raise PostProviderApparatusError(evidence, RuntimeError("downstream failure"))

    with pytest.raises(OSError, match="after receipt append"):
        Gate2V2Runner(journal=journal, hard_cap_usd=Decimal("0.69")).run_primary(
            (_plan(0),), driver
        )

    events = [record.event_type for record in Gate2V2Journal(journal.path).records]
    assert events.count("provider_receipt") == 1
    assert "provider_unknown" not in events
    replay = replay_runtime(journal.path, hard_cap_usd=Decimal("0.69"))
    assert replay.conservative_experiment_debit_usd == Decimal("0.69")
    assert replay.unknown_usage_episodes == 0


def test_episode_result_append_failure_does_not_double_count_persisted_receipt(
    tmp_path,
) -> None:
    journal = Gate2V2Journal(tmp_path / "journal.jsonl")
    append = journal.append

    def fail_episode_result(event_type, payload):
        if event_type == "episode_result":
            raise OSError("fault injected after receipt append")
        return append(event_type, payload)

    journal.append = fail_episode_result

    summary = Gate2V2Runner(journal=journal, hard_cap_usd=Decimal("0.69")).run_primary(
        (_plan(0),), lambda _plan: _execution(OutcomeKind.SUCCESS)
    )

    assert summary.status == "TERMINAL/APPARATUS_FAILURE"

    events = [record.event_type for record in Gate2V2Journal(journal.path).records]
    assert events.count("provider_receipt") == 1
    assert "provider_unknown" not in events
    replay = replay_runtime(journal.path, hard_cap_usd=Decimal("0.69"))
    assert replay.conservative_experiment_debit_usd == Decimal("0.10")
    assert replay.unknown_usage_episodes == 0
