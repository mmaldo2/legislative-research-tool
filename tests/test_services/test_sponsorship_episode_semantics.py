from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from src.models.sponsorship import latest_sponsorship_episodes
from src.services.bill_service import list_bills
from src.services.person_service import get_person_stats


def test_latest_sponsorship_episodes_selects_one_row_per_person_and_classification():
    rows = [
        SimpleNamespace(
            person_id="p1", classification="cosponsor", episode=0, sponsorship_date=date(2023, 1, 1)
        ),
        SimpleNamespace(
            person_id="p1", classification="cosponsor", episode=1, sponsorship_date=date(2023, 3, 1)
        ),
        SimpleNamespace(person_id="p1", classification="primary", episode=0, sponsorship_date=None),
    ]

    selected = latest_sponsorship_episodes(rows)

    assert [(row.classification, row.episode) for row in selected] == [
        ("cosponsor", 1),
        ("primary", 0),
    ]


async def test_bill_sponsor_filter_uses_exists_so_episode_rows_do_not_duplicate_bills():
    count_result = MagicMock()
    count_result.scalar_one.return_value = 1
    list_result = MagicMock()
    list_result.scalars.return_value.all.return_value = []
    session = MagicMock()
    session.execute = AsyncMock(side_effect=[count_result, list_result])

    await list_bills(session, sponsor="p1")

    count_sql = str(session.execute.await_args_list[0].args[0])
    list_sql = str(session.execute.await_args_list[1].args[0])
    assert "EXISTS" in count_sql
    assert "EXISTS" in list_sql
    assert "JOIN sponsorships" not in list_sql


async def test_person_sponsorship_stats_count_distinct_bills_not_episodes():
    results = []
    for value in (2, 3, 0):
        result = MagicMock()
        result.scalar_one.return_value = value
        results.append(result)
    person_result = MagicMock()
    person_result.scalar_one_or_none.return_value = None
    results.append(person_result)
    session = MagicMock()
    session.execute = AsyncMock(side_effect=results)

    stats = await get_person_stats(session, "p1")

    assert stats["bills_sponsored"] == 2
    assert stats["bills_cosponsored"] == 3
    assert (
        "count(distinct(sponsorships.bill_id))"
        in str(session.execute.await_args_list[0].args[0]).lower()
    )
    assert (
        "count(distinct(sponsorships.bill_id))"
        in str(session.execute.await_args_list[1].args[0]).lower()
    )
