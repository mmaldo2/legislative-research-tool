import json
from decimal import Decimal

import pytest

from lab.qualification.canonical import canonical_json_bytes, sha256_bytes
from lab.qualification.models import AnswerDisposition, EpisodeOutcome, OutcomeKind
from lab.qualification.u8b_gate2_v2_closure import (
    EpisodeArtifact,
    build_corpus_closure,
    build_episode_artifact,
    build_primary_closure,
    build_reserve_closure,
    open_training_corpus,
    verify_primary_closure,
)
from lab.qualification.u8b_gate2_v2_runtime import (
    EpisodeExecution,
    EpisodePlan,
    Gate2V2Journal,
    Gate2V2Runner,
)


def _outcome(kind: OutcomeKind = OutcomeKind.SUCCESS) -> EpisodeOutcome:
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
            else (
                AnswerDisposition.REFUSED
                if kind == OutcomeKind.MODEL_REFUSAL
                else AnswerDisposition.NO_ANSWER
            )
        ),
        claim_excluded=apparatus,
    )


def _artifact(
    position: int,
    *,
    source: str = "primary",
    kind: OutcomeKind = OutcomeKind.SUCCESS,
    admitted: bool = True,
    content: str | None = None,
    gold_needles: tuple[str, ...] = (),
    n_tokens: int = 100,
) -> EpisodeArtifact:
    return build_episode_artifact(
        source=source,
        schedule_position=position,
        candidate_id=f"{position + (1 if source == 'primary' else 10_000):064x}",
        outcome=_outcome(kind),
        corpus_admissible=admitted,
        messages=(
            {"role": "user", "content": f"question {position}"},
            {"role": "assistant", "content": content or f"answer {position}"},
        ),
        n_tokens=n_tokens,
        gold_needles=gold_needles,
    )


def _journal(tmp_path, artifacts, *, mode="primary", terminal=False):
    journal = Gate2V2Journal(tmp_path / f"{mode}-{len(artifacts)}-{terminal}.jsonl")
    plans = tuple(
        EpisodePlan(
            schedule_position=row.schedule_position,
            candidate_id=row.candidate_id,
            family="covoting",
            maximum_debit_usd="0.01",
        )
        for row in artifacts
    )
    results = iter(
        EpisodeExecution(
            outcome=(
                _outcome(OutcomeKind.TOOL_FAILURE) if terminal and index == 0 else row.outcome
            ),
            raw_episode_sha256=row.artifact_sha256,
            provider_billed_cash_usd="0.01",
            diagnostic_usage_usd="0.01",
            conservative_debit_usd="0.01",
            corpus_admissible=False if terminal and index == 0 else row.corpus_admissible,
            receipt={"provider": "local-fake"},
        )
        for index, row in enumerate(artifacts)
    )
    runner = Gate2V2Runner(journal=journal, hard_cap_usd=Decimal(len(plans)) / 100)
    if mode == "primary":
        runner.run_primary(plans, lambda _plan: next(results))
    else:
        runner.run_reserve(
            plans,
            lambda _plan: next(results),
            initial_admitted_rows=0,
            target_admitted_rows=len(plans) + 1,
        )
    return journal.path.read_bytes()


def _primary(tmp_path, artifacts):
    journal = _journal(tmp_path, artifacts)
    return build_primary_closure(
        journal_payload=journal,
        schedule_sha256="b" * 64,
        episodes=tuple(artifacts),
    )


def test_primary_closure_requires_all_positions_and_reports_all_outcomes(tmp_path) -> None:
    artifacts = [_artifact(position) for position in range(162)]
    artifacts[17] = _artifact(17, kind=OutcomeKind.CONTROLLED_EXHAUSTION, admitted=False)

    payload = _primary(tmp_path, artifacts)
    closure = verify_primary_closure(payload)

    assert closure.positions == 162
    assert closure.outcome_counts == {"controlled_exhaustion": 1, "success": 161}
    assert closure.admitted_rows == 161
    assert closure.shortfall_rows == 1


def test_apparatus_incident_prevents_primary_closure(tmp_path) -> None:
    artifacts = [_artifact(position) for position in range(162)]
    journal = _journal(tmp_path, artifacts, terminal=True)

    with pytest.raises(ValueError, match="complete primary"):
        build_primary_closure(
            journal_payload=journal,
            schedule_sha256="b" * 64,
            episodes=tuple(artifacts),
        )


def test_partial_corpus_is_diagnostic_and_cannot_open_for_training(tmp_path) -> None:
    artifacts = [_artifact(position) for position in range(162)]
    artifacts[9] = _artifact(9, kind=OutcomeKind.MODEL_REFUSAL, admitted=False)
    primary = _primary(tmp_path, artifacts)

    corpus = build_corpus_closure(primary_payload=primary)

    assert corpus.record.training_eligible is False
    assert corpus.record.admitted_rows == 161
    assert corpus.record.shortfall_rows == 1
    assert corpus.corpus_payload is None
    with pytest.raises(ValueError, match="training-ineligible"):
        open_training_corpus(corpus)


def test_reserve_fills_shortfall_in_primary_then_reserve_order(tmp_path) -> None:
    artifacts = [_artifact(position) for position in range(162)]
    artifacts[9] = _artifact(9, kind=OutcomeKind.MODEL_REFUSAL, admitted=False)
    primary = _primary(tmp_path, artifacts)
    reserve_artifact = _artifact(0, source="reserve")
    reserve_journal = _journal(tmp_path, (reserve_artifact,), mode="reserve")
    reserve = build_reserve_closure(
        journal_payload=reserve_journal,
        reserve_order_sha256="c" * 64,
        primary_closure_sha256=sha256_bytes(primary),
        episodes=(reserve_artifact,),
    )

    corpus = build_corpus_closure(primary_payload=primary, reserve_payload=reserve)
    rows = [json.loads(line) for line in open_training_corpus(corpus).splitlines()]

    assert corpus.record.training_eligible is True
    assert len(rows) == 162
    assert [row["source"] for row in rows] == ["primary"] * 161 + ["reserve"]
    assert rows[-1]["candidate_id"] == reserve_artifact.candidate_id


def test_duplicate_admission_and_reserve_on_full_primary_are_rejected(tmp_path) -> None:
    artifacts = [_artifact(position) for position in range(162)]
    primary = _primary(tmp_path, artifacts)
    duplicate = build_episode_artifact(
        source="reserve",
        schedule_position=0,
        candidate_id=artifacts[0].candidate_id,
        outcome=_outcome(),
        corpus_admissible=True,
        messages=({"role": "assistant", "content": "duplicate"},),
        n_tokens=10,
    )
    reserve = build_reserve_closure(
        journal_payload=_journal(tmp_path, (duplicate,), mode="reserve"),
        reserve_order_sha256="c" * 64,
        primary_closure_sha256=sha256_bytes(primary),
        episodes=(duplicate,),
    )

    with pytest.raises(ValueError, match="already complete|duplicate"):
        build_corpus_closure(primary_payload=primary, reserve_payload=reserve)


@pytest.mark.parametrize(
    ("row", "message"),
    [
        (
            _artifact(
                0,
                content="the hidden value is unique-gold-needle-987654321",
                gold_needles=("unique-gold-needle-987654321",),
            ),
            "gold leak",
        ),
        (_artifact(0, n_tokens=63_489), "token headroom"),
    ],
)
def test_corpus_admission_rejects_gold_leaks_and_token_overflow(tmp_path, row, message) -> None:
    artifacts = [row, *(_artifact(position) for position in range(1, 162))]
    primary = _primary(tmp_path, artifacts)

    with pytest.raises(ValueError, match=message):
        build_corpus_closure(primary_payload=primary)


def test_primary_closure_rejects_tampering(tmp_path) -> None:
    payload = _primary(tmp_path, [_artifact(position) for position in range(162)])
    decoded = json.loads(payload)
    decoded["shortfall_rows"] = 1

    with pytest.raises(ValueError):
        verify_primary_closure(canonical_json_bytes(decoded))
