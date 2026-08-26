import json
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from lab.eval_v2.bill_case_brief_corpus import (
    CorpusSlice,
    build_profile_report,
    profile_database,
)
from src.ingestion.normalizer import content_hash

FIXTURE = Path("lab/eval_v2/fixtures/bill_case_brief_corpus_profile_v1.json")


def _slice(session_id: str, *, bills: int, core: int, votes: int) -> CorpusSlice:
    return CorpusSlice(
        jurisdiction_id="us",
        session_id=session_id,
        bills_total=bills,
        bills_with_introduced_date=core,
        bills_with_actions=core,
        bills_with_two_actions=core,
        bills_with_sponsorships=core,
        bills_with_temporal_cosponsors=core,
        bills_with_votes=votes,
        bills_with_texts=0,
        bills_with_hearings=0,
        core_supported_bills=core,
    )


def test_profile_selects_largest_historical_core_with_minimum_vote_coverage():
    report = build_profile_report(
        [
            _slice("us-117", bills=17_829, core=17_818, votes=618),
            _slice("us-118", bills=19_316, core=19_313, votes=531),
            _slice("us-119", bills=14_019, core=62, votes=394),
        ],
        minimum_core_bills=48,
        minimum_vote_bills=48,
    )

    assert report["selected_slice"] == {"jurisdiction_id": "us", "session_id": "us-118"}
    assert report["selection_rule"]["ordering"] == [
        "core_supported_bills DESC",
        "bills_with_votes DESC",
        "jurisdiction_id ASC",
        "session_id ASC",
    ]
    assert (
        report["profile_sha256"]
        == build_profile_report(
            list(
                reversed(
                    [
                        _slice("us-117", bills=17_829, core=17_818, votes=618),
                        _slice("us-118", bills=19_316, core=19_313, votes=531),
                        _slice("us-119", bills=14_019, core=62, votes=394),
                    ]
                )
            ),
            minimum_core_bills=48,
            minimum_vote_bills=48,
        )["profile_sha256"]
    )


def test_profile_fails_closed_when_no_slice_meets_requirements():
    with pytest.raises(
        ValueError, match="no jurisdiction/session meets the corpus selection thresholds"
    ):
        build_profile_report(
            [_slice("us-119", bills=14_019, core=20, votes=10)],
            minimum_core_bills=48,
            minimum_vote_bills=48,
        )


def test_profile_rejects_a_large_slice_without_temporal_sponsorship_support():
    row = _slice("us-117", bills=20_000, core=20_000, votes=1_000)
    row = replace(row, bills_with_temporal_cosponsors=0)

    with pytest.raises(
        ValueError, match="no jurisdiction/session meets the corpus selection thresholds"
    ):
        build_profile_report([row])


async def test_profile_database_uses_async_session_and_binds_ordered_bill_ids():
    class AsyncBillIds:
        def __aiter__(self):
            return self

        async def __anext__(self):
            if not bill_ids:
                raise StopAsyncIteration
            return bill_ids.pop(0)

    row = _slice("us-118", bills=50, core=50, votes=50)
    result = MagicMock()
    result.all.return_value = [tuple(row.__dict__.values())]
    bill_ids = ["bill-a", "bill-b"]
    session = MagicMock()
    session.execute = AsyncMock(return_value=result)
    session.stream_scalars = AsyncMock(return_value=AsyncBillIds())

    report = await profile_database(session)

    assert report["selected_corpus"]["bill_count"] == 2
    profile_sql = str(session.execute.await_args.args[0])
    assert "source_name = 'govinfo-billstatus'" in profile_sql
    assert "source_retrieved_at IS NOT NULL" in profile_sql
    session.stream_scalars.assert_awaited_once()


def test_checked_in_profile_is_self_consistent_and_pins_the_selected_corpus():
    report = json.loads(FIXTURE.read_text(encoding="utf-8"))
    expected_digest = report.pop("profile_sha256")

    canonical = json.dumps(report, sort_keys=True, separators=(",", ":"))
    assert content_hash(canonical) == expected_digest
    assert expected_digest == "d6e425fe0cc5becfc2e82245b08d321f5dbd505f05838258c808de7c82c40ffe"
    assert report["selected_slice"] == {"jurisdiction_id": "us", "session_id": "us-118"}
    assert report["selected_corpus"] == {
        "bill_count": 19_315,
        "ordered_bill_ids_sha256": (
            "5001bdb7486c997fc50806dbb775c69cc4a77dc8949b17abd2c2775bf6be67fc"
        ),
    }
