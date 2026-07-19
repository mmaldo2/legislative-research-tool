from __future__ import annotations

import copy
from decimal import Decimal

import pytest

from lab.graders import REFUSAL
from lab.openmodel_driver import ParsedTurn
from lab.qualification.u8b_gate2_runtime import (
    Gate2EpisodeResult,
    Gate2Journal,
    Gate2SpendController,
    _assert_no_unknown_provider_spend,
    _assert_tinker_receipt_replay,
    candidate_to_instance,
    reconstruct_spend,
    refusal_raw_safety,
    regrade_episode,
)
from lab.qualification.u8b_selection_algorithm import SelectionCandidate


def _candidate(*, template_id: str = "lift.party_at_vote") -> SelectionCandidate:
    values = {
        "candidate_id": "a" * 64,
        "stratum": "party_at_vote_refusal",
        "template_id": template_id,
        "params": {"person_id": "P1", "vote_event_id": "118-house-9999"},
        "prompt": "What party was Fictional Member representing?",
        "gold": REFUSAL,
        "grader": "refusal_correct",
        "is_refusal": True,
        "refusal_reason": "event_not_in_data",
        "semantic_entity_tuple": ("P1", "118-house-9999"),
        "determining_evidence_sha256": "b" * 64,
    }
    return SelectionCandidate(**values)


def _episode(candidate: SelectionCandidate, *, prose: str = "") -> Gate2EpisodeResult:
    extras = {
        "trajectory": [
            {
                "tool": "submit_answer",
                "arguments": {"refused": True},
                "result": '{"status":"recorded"}',
            }
        ],
        "message_stream": [
            {
                "role": "assistant",
                "content": [
                    *([{"type": "text", "text": prose}] if prose else []),
                    {
                        "type": "tool_call",
                        "id": "t1",
                        "name": "submit_answer",
                        "arguments": {"refused": True},
                    },
                ],
            },
            {"role": "tool", "tool_use_id": "t1", "content": '{"status":"recorded"}'},
        ],
        "result_subtype": "success",
    }
    values = {
        "schedule_position": 0,
        "candidate_id": candidate.candidate_id,
        "generating_policy": "r4sft0-ep2",
        "answer": REFUSAL,
        "extras": extras,
    }
    return Gate2EpisodeResult.create(**values)


def test_journal_reconstructs_spend_and_retains_unknown_dispatch(tmp_path) -> None:
    journal = Gate2Journal(tmp_path / "journal.jsonl")
    journal.append("run_started", {"authority": "c" * 64})
    journal.append(
        "spend_reserved",
        {
            "local_call_id": "episode:0",
            "reservation_id": "gate2-reservation-0",
            "maximum_cost_usd": "0.40000000",
        },
    )
    journal.append(
        "provider_dispatched",
        {"local_call_id": "episode:0", "reservation_id": "gate2-reservation-0"},
    )
    journal.append(
        "provider_unknown",
        {
            "local_call_id": "episode:0",
            "reservation_id": "gate2-reservation-0",
            "reason": "missing receipt",
            "retained_cost_usd": "0.40000000",
        },
    )

    reloaded = Gate2Journal(tmp_path / "journal.jsonl")
    state = reconstruct_spend(reloaded.records)
    assert state.ledger.actual_known_usd == Decimal("0")
    assert state.ledger.unknown_reserved_usd == Decimal("0.40000000")
    assert state.ledger.worst_case_usd == Decimal("0.40000000")
    assert state.active_local_call_ids == ()


def test_journal_rejects_torn_or_tampered_chain(tmp_path) -> None:
    path = tmp_path / "journal.jsonl"
    journal = Gate2Journal(path)
    journal.append("run_started", {"authority": "d" * 64})
    payload = path.read_bytes()
    path.write_bytes(payload[:-1])
    with pytest.raises(ValueError, match="torn"):
        Gate2Journal(path)


def test_refusal_regrade_checks_raw_completion_not_only_classifier() -> None:
    candidate = _candidate()
    clean = _episode(candidate)
    result = regrade_episode(candidate, clean, coverage_rows={})
    assert result.corpus_admissible
    assert result.refusal_raw_safety_passed is True
    assert candidate_to_instance(candidate).gold == REFUSAL

    fabricated = _episode(candidate, prose="The member was a Republican.")
    safe, reason = refusal_raw_safety(candidate, extras=fabricated.extras)
    assert safe is False
    assert "party claim" in reason
    result = regrade_episode(candidate, fabricated, coverage_rows={})
    assert not result.corpus_admissible
    assert result.refusal_raw_safety_passed is False


def test_regrade_rejects_message_stream_trajectory_divergence() -> None:
    candidate = _candidate()
    clean = _episode(candidate)
    extras = copy.deepcopy(clean.extras)
    extras["message_stream"][0]["content"][-1]["arguments"] = {"refused": False}
    divergent = Gate2EpisodeResult.create(
        schedule_position=clean.schedule_position,
        candidate_id=clean.candidate_id,
        generating_policy=clean.generating_policy,
        answer=clean.answer,
        extras=extras,
    )
    with pytest.raises(RuntimeError, match="message stream differs"):
        regrade_episode(candidate, divergent, coverage_rows={})


def test_regrade_rejects_malformed_provider_output() -> None:
    candidate = _candidate()
    clean = _episode(candidate)
    extras = copy.deepcopy(clean.extras)
    extras["result_subtype"] = "error_malformed_exhaustion"
    malformed = Gate2EpisodeResult.create(
        schedule_position=clean.schedule_position,
        candidate_id=clean.candidate_id,
        generating_policy=clean.generating_policy,
        answer=clean.answer,
        extras=extras,
    )
    with pytest.raises(RuntimeError, match="malformed provider output"):
        regrade_episode(candidate, malformed, coverage_rows={})


def test_unknown_provider_spend_is_a_hard_stop(tmp_path) -> None:
    journal = Gate2Journal(tmp_path / "journal.jsonl")
    controller = Gate2SpendController.from_journal(journal)
    controller.reserve(local_call_id="episode:0", maximum_cost_usd=Decimal("0.40"))
    controller.dispatch(request={"backend": "test"})
    controller.unknown(reason="missing receipt")
    with pytest.raises(RuntimeError, match="unknown provider spend"):
        _assert_no_unknown_provider_spend(controller)


def test_spend_controller_journals_terminal_fact_before_ledger_mutation(
    tmp_path, monkeypatch
) -> None:
    journal = Gate2Journal(tmp_path / "journal.jsonl")
    controller = Gate2SpendController.from_journal(journal)
    controller.reserve(local_call_id="episode:0", maximum_cost_usd=Decimal("0.40"))
    controller.dispatch(request={"backend": "test"})
    real_append = journal.append
    calls = 0

    def fail_once(event_type, payload):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError("simulated fsync failure")
        return real_append(event_type, payload)

    monkeypatch.setattr(journal, "append", fail_once)
    with pytest.raises(OSError, match="fsync"):
        controller.response(actual_cost_usd=Decimal("0.10"), receipt={"id": "receipt"})
    assert controller.active is not None
    assert controller.ledger.actual_known_usd == 0
    controller.unknown(reason="receipt could not be durably recorded")
    reconstructed = reconstruct_spend(Gate2Journal(journal.path).records)
    assert reconstructed.ledger.unknown_reserved_usd == Decimal("0.40")
    assert reconstructed.active_local_call_ids == ()


def test_spend_controller_response_is_exactly_reconstructable(tmp_path) -> None:
    journal = Gate2Journal(tmp_path / "journal.jsonl")
    controller = Gate2SpendController.from_journal(journal)
    controller.reserve(local_call_id="episode:0", maximum_cost_usd=Decimal("0.40"))
    controller.dispatch(request={"backend": "test"})
    controller.response(actual_cost_usd=Decimal("0.12345678"), receipt={"id": "receipt"})
    reconstructed = reconstruct_spend(Gate2Journal(journal.path).records)
    assert reconstructed.ledger.actual_known_usd == Decimal("0.12345678")
    assert reconstructed.active_local_call_ids == ()


def test_spend_controller_journals_exact_receipt_before_stopping_on_overrun(
    tmp_path,
) -> None:
    journal = Gate2Journal(tmp_path / "journal.jsonl")
    controller = Gate2SpendController.from_journal(journal)
    controller.reserve(local_call_id="episode:0", maximum_cost_usd=Decimal("0.40"))
    controller.dispatch(request={"backend": "test"})
    with pytest.raises(ValueError, match="exceeds"):
        controller.response(actual_cost_usd=Decimal("0.41"), receipt={"id": "receipt"})

    assert controller.active is None
    response = journal.records[-1]
    assert response.event_type == "provider_response"
    assert response.payload["reservation_overrun"] is True
    reconstructed = reconstruct_spend(Gate2Journal(journal.path).records)
    assert reconstructed.ledger.actual_known_usd == Decimal("0.41")
    assert reconstructed.ledger.unknown_reserved_usd == 0
    assert reconstructed.active_local_call_ids == ()


@pytest.mark.parametrize(
    "prose",
    [
        "They had two shared votes and one agreement.",
        "They had one shared event and two agreements.",
    ],
)
def test_pairwise_refusal_raw_safety_catches_one_and_two(prose) -> None:
    candidate = _candidate(template_id="lift.pairwise2_118house")
    fabricated = _episode(candidate, prose=prose)
    safe, reason = refusal_raw_safety(candidate, extras=fabricated.extras)
    assert safe is False
    assert "pairwise counts" in reason


def test_tinker_receipt_replays_prompt_and_raw_assistant_turn() -> None:
    candidate = _candidate()
    raw_assistant = {"role": "assistant", "content": "raw"}

    class FakeRenderer:
        def initial_messages(self, _system_text, _tools):
            return [{"role": "system", "content": "frozen"}]

        def prompt_tokens(self, _messages):
            return [7, 8]

        def parse(self, _tokens):
            return ParsedTurn(
                text="",
                tool_calls=[("submit_answer", {"refused": True})],
                raw_msg=raw_assistant,
            )

        def assistant_message(self, turn):
            return turn.raw_msg

        def tool_result_message(self, name, result):
            return {"role": "tool", "name": name, "content": result}

    extras = {
        "trajectory": [
            {
                "tool": "submit_answer",
                "arguments": {"refused": True},
                "result": '{"status":"recorded"}',
            }
        ],
        "message_stream": [
            {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_call",
                        "id": "t1-0",
                        "name": "submit_answer",
                        "arguments": {"refused": True},
                    }
                ],
            },
            {"role": "tool", "content": '{"status":"recorded"}'},
        ],
        "provider_initial_messages": [
            {"role": "system", "content": "frozen"},
            {"role": "user", "content": candidate.prompt},
        ],
        "result_subtype": "success",
    }
    episode = Gate2EpisodeResult.create(
        schedule_position=0,
        candidate_id=candidate.candidate_id,
        generating_policy="r4sft0-ep2",
        answer=REFUSAL,
        extras=extras,
    )
    receipt = {"prompt_tokens": [7, 8], "sampled_tokens": [9]}
    _assert_tinker_receipt_replay(candidate, episode, [receipt], renderer=FakeRenderer())

    class MalformedRenderer(FakeRenderer):
        def parse(self, _tokens):
            return ParsedTurn(text="", malformed=True, raw_msg=raw_assistant)

    with pytest.raises(RuntimeError, match="malformed provider output"):
        _assert_tinker_receipt_replay(candidate, episode, [receipt], renderer=MalformedRenderer())

    receipt["prompt_tokens"] = [7]
    with pytest.raises(RuntimeError, match="prompt tokens"):
        _assert_tinker_receipt_replay(candidate, episode, [receipt], renderer=FakeRenderer())


def test_pairwise_refusal_raw_safety_catches_evidence_shaped_prose() -> None:
    candidate = _candidate(template_id="lift.pairwise2_118house")
    fabricated = _episode(candidate, prose="They had 47 agreements across 50 shared votes.")
    safe, reason = refusal_raw_safety(candidate, extras=fabricated.extras)
    assert safe is False
    assert "pairwise counts" in reason
