import json
from decimal import Decimal
from pathlib import Path

import pytest

from lab.qualification.canonical import sha256_digest, validate_canonical_bytes
from lab.qualification.models import AnswerDisposition, EpisodeOutcome, OutcomeKind
from lab.qualification.u8b_gate2_successor_runtime import Gate2RegradeResult
from lab.qualification.u8b_gate2_v2_execution import Gate2V2ProviderGuard
from lab.qualification.u8b_gate2_v2_production import (
    CorpusProjection,
    ProductionResult,
    RawEpisodeCapture,
    _persist_raw,
    execute_primary_production,
    main,
)
from lab.qualification.u8b_gate2_v2_runtime import (
    Gate2V2Journal,
    RunSummary,
    replay_runtime,
)
from lab.qualification.u8b_gate2_v2_selection import build_gate2_v2_selection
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


def _safe_claude_capture(
    *, extras_update=None, receipt_update=None, include_audit=True
) -> RawEpisodeCapture:
    candidate = build_gate2_v2_selection(REPO).primary_candidates[0]
    extras = {
        "result_subtype": "success",
        "message_stream": [
            {
                "role": "assistant",
                "content": [{"type": "text", "text": "saved diagnostic response"}],
            }
        ],
    }
    receipt = {
        "backend": "claude-agent-sdk",
        "served_models": ["claude-sonnet-4-6"],
    }
    if include_audit:
        extras.update(
            {
                "provider_credential_mode": "claude_subscription_api_key_removed",
                "anthropic_api_key_present_during_query": False,
            }
        )
        receipt.update(
            {
                "credential_mode": "claude_subscription_api_key_removed",
                "anthropic_api_key_present_during_query": False,
            }
        )
    extras.update(extras_update or {})
    receipt.update(receipt_update or {})
    return RawEpisodeCapture.create(
        schedule_position=0,
        candidate_id=candidate.candidate_id,
        route="claude",
        generating_policy="claude-sonnet-4-6",
        answer=candidate.gold,
        extras=extras,
        provider_billed_cash_usd=None,
        diagnostic_usage_usd="0.01",
        conservative_debit_usd="0.69",
        receipt=receipt,
        external_provider_calls=1,
    )


def _success_regrade(candidate, episode) -> Gate2RegradeResult:
    outcome = EpisodeOutcome(
        kind=OutcomeKind.SUCCESS,
        code="completed",
        answer_disposition=AnswerDisposition.ANSWERED,
        claim_excluded=False,
        result_subtype="success",
    )
    values = {
        "schedule_position": episode.schedule_position,
        "candidate_id": candidate.candidate_id,
        "answer": episode.answer,
        "verdict_passed": True,
        "verdict": {"passed": True},
        "outcome": outcome.model_dump(mode="json"),
        "grounding": 1.0,
        "coverage_assessment": None,
        "refusal_raw_safety_passed": None,
        "corpus_admissible": True,
        "reason": "operability fixture",
    }
    draft = Gate2RegradeResult.model_construct(**values, record_sha256="0" * 64)
    return Gate2RegradeResult(
        **values,
        record_sha256=sha256_digest(
            draft.model_dump(mode="json", exclude={"record_sha256"})
        ),
    )


def test_authentic_safe_claude_audit_fields_persist_without_being_dropped(tmp_path) -> None:
    capture = _safe_claude_capture()
    path = tmp_path / "capture.json"

    payload = _persist_raw(path, capture)

    decoded = json.loads(payload)
    assert decoded["extras"]["provider_credential_mode"] == (
        "claude_subscription_api_key_removed"
    )
    assert decoded["extras"]["anthropic_api_key_present_during_query"] is False
    assert decoded["receipt"]["credential_mode"] == (
        "claude_subscription_api_key_removed"
    )
    assert decoded["receipt"]["anthropic_api_key_present_during_query"] is False
    assert path.read_bytes() == payload


@pytest.mark.parametrize(
    ("extras_update", "receipt_update"),
    [
        ({"anthropic_api_key_present_during_query": True}, None),
        ({"provider_credential_mode": "environment"}, None),
        ({"nested": {"provider_credential_mode": "claude_subscription_api_key_removed"}}, None),
        (None, {"anthropic_api_key_present_during_query": True}),
        (None, {"credential_mode": "environment"}),
        (None, {"authorization_header": "Bearer sentinel-secret-value"}),
    ],
)
def test_raw_capture_still_rejects_unsafe_or_misplaced_audit_fields(
    tmp_path,
    extras_update,
    receipt_update,
) -> None:
    capture = _safe_claude_capture(
        extras_update=extras_update,
        receipt_update=receipt_update,
    )

    with pytest.raises(ValueError, match="credential material"):
        _persist_raw(tmp_path / "capture.json", capture)


def test_generic_journal_scanner_remains_strict_for_safe_named_audit_fields(tmp_path) -> None:
    journal = Gate2V2Journal(tmp_path / "journal.jsonl")

    with pytest.raises(ValueError, match="secret-bearing field"):
        journal.append(
            "diagnostic",
            {"provider_credential_mode": "claude_subscription_api_key_removed"},
        )


def test_missing_claude_audit_evidence_fails_before_raw_persistence(tmp_path) -> None:
    path = tmp_path / "capture.json"

    with pytest.raises(ValueError, match="credential material"):
        _persist_raw(path, _safe_claude_capture(include_audit=False))

    assert not path.exists()


def test_downstream_failure_retains_raw_output_and_known_accounting(tmp_path) -> None:
    capture = _safe_claude_capture()

    def fail_after_regrade(_candidate, _capture) -> CorpusProjection:
        raise RuntimeError("fault injected after provider evidence persistence")

    result = execute_primary_production(
        REPO,
        guard=_guard(),
        sandbox_preflight=lambda: None,
        dispatcher_factory=lambda _guard: {
            "claude": lambda _candidate, _plan: capture,
            "tinker": lambda _candidate, _plan: capture,
        },
        journal_path=tmp_path / "journal.jsonl",
        raw_capture_dir=tmp_path / "raw",
        closure_path=tmp_path / "closure.json",
        corpus_projector=fail_after_regrade,
        episode_regrader=_success_regrade,
    )

    assert result.summary.status == "TERMINAL/APPARATUS_FAILURE"
    assert result.external_provider_calls == 1
    raw_path = tmp_path / "raw" / "0000.json"
    assert raw_path.exists()
    assert json.loads(raw_path.read_bytes())["answer"] == capture.answer
    journal = Gate2V2Journal(tmp_path / "journal.jsonl")
    events = [record.event_type for record in journal.records]
    assert "provider_receipt" in events
    assert "provider_unknown" not in events
    replay = replay_runtime(tmp_path / "journal.jsonl", hard_cap_usd=Decimal("110.04631040"))
    assert replay.conservative_experiment_debit_usd == Decimal("1.49")
    assert replay.billed_cash_unavailable_episodes == 1
    assert replay.unknown_usage_episodes == 0


def test_terminal_cli_result_returns_nonzero_and_prints_summary(monkeypatch, capsys) -> None:
    terminal = ProductionResult(
        summary=RunSummary(
            status="TERMINAL/APPARATUS_FAILURE",
            outcome_counts={},
            attempted_positions=(0,),
            unused_positions=tuple(range(1, 162)),
            admitted_rows=0,
        ),
        episodes=(),
        closure_payload=None,
        external_provider_calls=1,
    )
    monkeypatch.setattr(
        "lab.qualification.u8b_gate2_v2_production.execute_primary_v4",
        lambda _repo: terminal,
    )

    assert main(["execute-v4", "--repo", str(REPO)]) == 1
    assert json.loads(capsys.readouterr().out)["status"] == "TERMINAL/APPARATUS_FAILURE"


def test_complete_cli_result_returns_zero(monkeypatch, capsys) -> None:
    complete = ProductionResult(
        summary=RunSummary(
            status="COMPLETE/PRIMARY",
            outcome_counts={"completed": 162},
            attempted_positions=tuple(range(162)),
            unused_positions=(),
            admitted_rows=162,
        ),
        episodes=(),
        closure_payload=b"{}",
        external_provider_calls=0,
    )
    monkeypatch.setattr(
        "lab.qualification.u8b_gate2_v2_production.execute_primary_v4",
        lambda _repo: complete,
    )

    assert main(["execute-v4", "--repo", str(REPO)]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "COMPLETE/PRIMARY"
